"""Integration in Home Assistant, mit einem zweiten Gerät am selben Server."""

from datetime import timedelta

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.antatime.const import CONF_CODE, CONF_SERVER_KEY, DOMAIN
from custom_components.antatime.crypto import _ALPHABET, SyncCrypto

from .conftest import CODE, wait_for
from .server import FakeServer

SWITCH = "switch.antatime_time_tracking"
SELECT = "select.antatime_project"
CONNECTED = "binary_sensor.antatime_connectivity"
WORKED = "sensor.antatime_worked_today"


async def setup_entry(hass: HomeAssistant, url: str) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="AnTaTime",
        data={CONF_URL: url, CONF_CODE: CODE},
        unique_id=SyncCrypto(CODE).fingerprint,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def state(hass: HomeAssistant, entity_id: str) -> str:
    found = hass.states.get(entity_id)
    assert found, hass.states.async_entity_ids()
    return found.state


async def call(hass: HomeAssistant, action: str, **data: str) -> None:
    domain, service = action.split(".")
    await hass.services.async_call(domain, service, data, blocking=True)


async def test_tracking(hass: HomeAssistant, server_url: str, new_phone) -> None:
    phone = await new_phone(server_url)
    await phone.put("c:projectBooking", True)
    await phone.put("p:a", {"id": "a", "name": "Webshop"})

    entry = await setup_entry(hass, server_url)
    await wait_for(lambda: state(hass, CONNECTED) == "on")
    assert state(hass, SWITCH) == "off"
    assert state(hass, SELECT) == "unknown"
    assert hass.states.get(SELECT).attributes["options"] == ["Allgemein", "Webshop"]

    # Von Home Assistant zum anderen Gerät …
    await call(hass, "select.select_option", entity_id=SELECT, option="Webshop")
    assert state(hass, SWITCH) == "on"
    await wait_for(phone.vault.sessions)
    assert phone.vault.running_project().name == "Webshop"
    await call(hass, "switch.turn_off", entity_id=SWITCH)
    await wait_for(lambda: phone.vault.running_project() is None)

    # … und umgekehrt.
    now = int(dt_util.utcnow().timestamp() * 1000)
    start = dt_util.utcnow() - timedelta(minutes=1)
    await phone.put("s:x", {"id": "x", "startUtc": start.isoformat()}, now + 1000)
    await wait_for(lambda: state(hass, SWITCH) == "on")
    assert state(hass, SELECT) == "Allgemein"

    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_offline_changes_are_sent_later(
    hass: HomeAssistant, fake_server: FakeServer, new_phone, monkeypatch
) -> None:
    monkeypatch.setattr("custom_components.antatime.sync.RETRY_S", (0.3,))
    phone = await new_phone(fake_server.url)
    entry = await setup_entry(hass, fake_server.url)
    await wait_for(lambda: state(hass, CONNECTED) == "on")
    await fake_server.disconnect()
    await wait_for(lambda: state(hass, CONNECTED) == "off")
    await call(hass, "switch.turn_on", entity_id=SWITCH)
    assert state(hass, SWITCH) == "on"
    await wait_for(phone.vault.sessions)

    # Der Stand übersteht einen Neustart auch ohne Server.
    await wait_for(lambda: state(hass, CONNECTED) == "on")
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_URL: "http://127.0.0.1:1"}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert state(hass, SWITCH) == "on"
    assert state(hass, CONNECTED) == "off"


async def test_recreated_vault_is_uploaded_again(
    hass: HomeAssistant, fake_server: FakeServer, monkeypatch
) -> None:
    monkeypatch.setattr("custom_components.antatime.sync.RETRY_S", (0.1,))
    await setup_entry(hass, fake_server.url)
    await wait_for(lambda: state(hass, CONNECTED) == "on")
    fake_server.epoch = 8
    await fake_server.disconnect()
    await wait_for(lambda: state(hass, CONNECTED) == "off")
    await call(hass, "switch.turn_on", entity_id=SWITCH)
    await wait_for(lambda: any(fake_server.vaults.values()))
    assert state(hass, SWITCH) == "on"


async def test_worked_time_advances(
    hass: HomeAssistant, fake_server: FakeServer, freezer
) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2026-11-25T08:00:00+01:00")
    await setup_entry(hass, fake_server.url)
    assert state(hass, "sensor.antatime_target_today") == "8.0"
    await call(hass, "switch.turn_on", entity_id=SWITCH)
    freezer.tick(90 * 60)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state(hass, WORKED) == "1.5"
    assert state(hass, "sensor.antatime_remaining_today") == "6.5"
    assert state(hass, "sensor.antatime_finish_time") == "2026-11-25T15:00:00+00:00"
    assert state(hass, "sensor.antatime_day") == "workday"
    # Mitternacht: Der neue Tag beginnt bei null.
    await call(hass, "switch.turn_off", entity_id=SWITCH)
    assert state(hass, "sensor.antatime_paused_since") == "2026-11-25T08:30:00+00:00"
    freezer.move_to("2026-11-26T00:00:01+01:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state(hass, WORKED) == "0.0"
    assert state(hass, "sensor.antatime_paused_since") == "unknown"
    reset = hass.states.get(WORKED).attributes["last_reset"]
    assert reset == "2026-11-25T23:00:00+00:00"


async def test_sync_ended_elsewhere(
    hass: HomeAssistant, fake_server: FakeServer
) -> None:
    entry = await setup_entry(hass, fake_server.url)
    await wait_for(lambda: state(hass, CONNECTED) == "on")
    await fake_server.delete()
    await wait_for(lambda: state(hass, SWITCH) == "unavailable")
    assert hass.states.get(CONNECTED).attributes["problem"] == "deleted"
    [flow] = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == SOURCE_REAUTH
    with pytest.raises(HomeAssistantError):
        await entry.runtime_data.async_start_tracking()


async def submit(hass: HomeAssistant, **data: str) -> dict:
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert flow["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(flow["flow_id"], data)


async def test_config_flow(hass: HomeAssistant, server_url: str, new_phone) -> None:
    result = await submit(hass, url="ftp://x", code="kurz", server_key="kurz")
    assert result["errors"] == {
        "url": "invalid_url",
        "code": "invalid_code",
        "server_key": "invalid_server_key",
    }
    result = await submit(hass, url="http://127.0.0.1:1", code=CODE)
    assert result["errors"] == {"base": "cannot_connect"}
    result = await submit(hass, url=server_url, code=CODE)
    assert result["errors"] == {"code": "no_data"}
    result = await submit(hass, url=server_url, code=CODE, server_key="0" * 52)
    assert result["errors"] == {"base": "key_unused"}

    phone = await new_phone(server_url)
    await phone.put("c:dailyHours", 8.0)
    typed = "o123456789-abcde-fghjk-mnpqr"
    result = await submit(hass, url=server_url, code=typed)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_URL: server_url, CONF_CODE: CODE}
    result = await submit(hass, url=server_url, code=CODE)
    assert result["reason"] == "already_configured"


def encode_key(key: bytes) -> str:
    number = int.from_bytes(key) << 4
    return "".join(_ALPHABET[number >> i & 31] for i in range(255, -1, -5))


async def test_server_key(hass: HomeAssistant, start_server) -> None:
    private = X25519PrivateKey.generate()
    server = FakeServer(private)
    server.vaults[SyncCrypto(CODE).vault_id] = {bytes(16): (1, b"")}
    url = await start_server(server)
    wrong = encode_key(X25519PrivateKey.generate().public_key().public_bytes_raw())
    right = encode_key(private.public_key().public_bytes_raw())

    result = await submit(hass, url=url, code=CODE)
    assert result["errors"] == {"base": "key_required"}
    result = await submit(hass, url=url, code=CODE, server_key=wrong)
    assert result["errors"] == {"base": "key_wrong"}

    # Verlangt der Server später einen Schlüssel, fragt Home Assistant danach.
    entry = await setup_entry(hass, url)
    await wait_for(lambda: any(entry.async_get_active_flows(hass, {SOURCE_REAUTH})))
    [flow] = entry.async_get_active_flows(hass, {SOURCE_REAUTH})
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_URL: url, CONF_CODE: CODE, CONF_SERVER_KEY: right}
    )
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    await wait_for(lambda: state(hass, CONNECTED) == "on")


async def test_remove_deletes_local_copy(
    hass: HomeAssistant, fake_server: FakeServer, hass_storage
) -> None:
    entry = await setup_entry(hass, fake_server.url)
    await entry.runtime_data.async_save()
    assert f"{DOMAIN}.{entry.entry_id}" in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    assert f"{DOMAIN}.{entry.entry_id}" not in hass_storage
