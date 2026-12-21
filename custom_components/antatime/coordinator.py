"""Verbindet den Datenstand mit Home Assistant."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_URL
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later, async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import CONF_CODE, CONF_SERVER_KEY, DOMAIN, LOGGER
from .crypto import SyncCrypto, decode_server_key
from .model import Project, Today, Vault
from .sync import Problem, SyncClient, ws_url

STORAGE_VERSION = 1
SAVE_DELAY_S = 5

type AntatimeConfigEntry = ConfigEntry[AntatimeCoordinator]


def _store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}", private=True)


async def async_remove_store(hass: HomeAssistant, entry_id: str) -> None:
    """Gespeicherten Stand löschen."""
    await _store(hass, entry_id).async_remove()


@dataclass(frozen=True, slots=True)
class State:
    """Stand für die Entitäten."""

    today: Today
    projects: list[Project]
    running_project: Project | None
    connected: bool
    problem: Problem | None


class AntatimeCoordinator(DataUpdateCoordinator[State]):
    """Hält den Datenstand und meldet Änderungen an die Entitäten.

    Es gibt keine regelmäßige Abfrage: Änderungen kommen vom Server, und solange
    die Zeit läuft, wird genau zum Wechsel jeder Minute neu gerechnet.
    """

    config_entry: AntatimeConfigEntry

    def __init__(self, hass: HomeAssistant, entry: AntatimeConfigEntry) -> None:
        """Mit den Zugangsdaten des Eintrags einrichten."""
        super().__init__(hass, LOGGER, config_entry=entry, name=DOMAIN)
        self._crypto = SyncCrypto(entry.data[CONF_CODE])
        self._vault = Vault(dt_util.get_default_time_zone())
        key = entry.data.get(CONF_SERVER_KEY)
        self._client = SyncClient(
            async_get_clientsession(hass),
            ws_url(entry.data[CONF_URL]),
            self._crypto,
            self._vault,
            decode_server_key(key) if key else None,
            self._changed,
        )
        self._store = _store(hass, entry.entry_id)
        self._cancel_tick: CALLBACK_TYPE | None = None

    async def async_start(self) -> None:
        """Gespeicherten Stand laden und verbinden."""
        saved = await self._store.async_load()
        # Nach dem Wechsel des Sync-Codes gehört der Stand zu anderen Daten.
        if saved and saved["vault"] == self._crypto.fingerprint:
            self._vault.load(saved)
        self._refresh()
        entry = self.config_entry
        entry.async_on_unload(self._stop_tick)
        entry.async_on_unload(
            async_track_time_change(
                self.hass, self._refresh, hour=0, minute=0, second=0
            )
        )
        entry.async_create_background_task(
            self.hass, self._client.run(), f"{DOMAIN} sync"
        )

    async def async_save(self) -> None:
        """Stand sofort speichern."""
        await self._store.async_save(self._to_save())

    async def async_start_tracking(self) -> None:
        """Zeiterfassung starten (ändert nichts, wenn sie läuft)."""
        await self._change(self._vault.start)

    async def async_pause_tracking(self) -> None:
        """Zeiterfassung pausieren."""
        await self._change(self._vault.pause)

    async def async_start_project(self, project_id: str | None) -> None:
        """Im Projekt starten bzw. ohne Pause dorthin wechseln."""
        await self._change(lambda now: self._vault.start_project(project_id, now))

    async def _change(self, action: Callable[[int], bool]) -> None:
        if self._client.problem is Problem.DELETED:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="sync_ended"
            )
        if action(_now_ms()):
            self._changed()
            await self._client.push()

    def _to_save(self) -> dict[str, Any]:
        return {"vault": self._crypto.fingerprint, **self._vault.as_dict()}

    @callback
    def _changed(self) -> None:
        self._store.async_delay_save(self._to_save, SAVE_DELAY_S)
        self._refresh()
        problem = self._client.problem
        if problem and problem.needs_user:
            self.config_entry.async_start_reauth(self.hass)

    @callback
    def _refresh(self, _now: datetime | None = None) -> None:
        now = _now_ms()
        today = self._vault.today(now)
        self.async_set_updated_data(
            State(
                today=today,
                projects=self._vault.projects(),
                running_project=self._vault.running_project(),
                connected=self._client.connected,
                problem=self._client.problem,
            )
        )
        self._stop_tick()
        if today.running:
            rest_ms = 60_000 - today.worked_ms % 60_000
            self._cancel_tick = async_call_later(
                self.hass, timedelta(milliseconds=rest_ms), self._tick
            )

    @callback
    def _tick(self, now: datetime) -> None:
        self._cancel_tick = None
        self._refresh()

    @callback
    def _stop_tick(self) -> None:
        if self._cancel_tick:
            self._cancel_tick()
            self._cancel_tick = None


def _now_ms() -> int:
    return int(dt_util.utcnow().timestamp() * 1000)
