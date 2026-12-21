"""Einrichtung über die Oberfläche."""

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import CONF_URL
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .const import CONF_CODE, CONF_SERVER_KEY, DOMAIN, LOGGER
from .crypto import SyncCrypto, decode_server_key, normalize_code
from .sync import CONNECTION_ERRORS, SyncProblem, async_check, ws_url

_SECRET = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

SCHEMA = vol.Schema(
    {
        vol.Required(CONF_URL): TextSelector(),
        vol.Required(CONF_CODE): _SECRET,
        vol.Optional(CONF_SERVER_KEY): _SECRET,
    }
)


class AntatimeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Fragt nach Server, Sync-Code und Server-Schlüssel."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Neu einrichten."""
        return await self._async_form("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Zugangsdaten ändern."""
        return await self._async_form("reconfigure", user_input)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Der Server lässt die Integration nicht mehr herein."""
        return await self._async_form("reauth_confirm", None)

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Neue Zugangsdaten entgegennehmen."""
        return await self._async_form("reauth_confirm", user_input)

    def _existing_entry(self) -> ConfigEntry | None:
        if self.source == SOURCE_REAUTH:
            return self._get_reauth_entry()
        if self.source == SOURCE_RECONFIGURE:
            return self._get_reconfigure_entry()
        return None

    async def _async_form(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        entry = self._existing_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data, errors = await self._async_validate(user_input)
            if not errors:
                await self.async_set_unique_id(SyncCrypto(data[CONF_CODE]).fingerprint)
                if entry is None:
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(title="AnTaTime", data=data)
                other = self.hass.config_entries.async_entry_for_domain_unique_id(
                    DOMAIN, self.unique_id
                )
                if other and other.entry_id != entry.entry_id:
                    return self.async_abort(reason="already_configured")
                return self.async_update_reload_and_abort(
                    entry, unique_id=self.unique_id, data=data
                )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                SCHEMA, user_input or (entry.data if entry else {})
            ),
            errors=errors,
        )

    async def _async_validate(
        self, user_input: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, str]]:
        """Angaben normalisieren und am Server ausprobieren."""
        errors: dict[str, str] = {}
        data = {CONF_URL: user_input[CONF_URL].strip()}
        try:
            url = ws_url(data[CONF_URL])
        except ValueError:
            errors[CONF_URL] = "invalid_url"
        if code := normalize_code(user_input[CONF_CODE]):
            data[CONF_CODE] = code
        else:
            errors[CONF_CODE] = "invalid_code"
        server_key: bytes | None = None
        if key := user_input.get(CONF_SERVER_KEY, "").strip():
            data[CONF_SERVER_KEY] = key
            if (server_key := decode_server_key(key)) is None:
                errors[CONF_SERVER_KEY] = "invalid_server_key"
        if errors:
            return data, errors

        session = async_get_clientsession(self.hass)
        try:
            has_data = await async_check(
                session, url, SyncCrypto(data[CONF_CODE]), server_key
            )
        except SyncProblem as err:
            errors["base"] = err.problem.value
        except CONNECTION_ERRORS as err:
            LOGGER.debug("Prüfung der Zugangsdaten fehlgeschlagen: %r", err)
            errors["base"] = "cannot_connect"
        else:
            # Ein vertippter Sync-Code ist gültig, führt aber zu einem leeren
            # Speicherplatz.
            if not has_data:
                errors[CONF_CODE] = "no_data"
        return data, errors
