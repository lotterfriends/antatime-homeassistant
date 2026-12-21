"""AnTaTime: Arbeitszeiterfassung in Home Assistant."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import AntatimeConfigEntry, AntatimeCoordinator, async_remove_store

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: AntatimeConfigEntry) -> bool:
    """Eintrag einrichten.

    Der zuletzt gespeicherte Stand genügt dafür; die Verbindung zum Server
    entsteht im Hintergrund.
    """
    coordinator = AntatimeCoordinator(hass, entry)
    await coordinator.async_start()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AntatimeConfigEntry) -> bool:
    """Eintrag entladen."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_save()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: AntatimeConfigEntry) -> None:
    """Mit dem Eintrag auch die lokale Kopie der Daten löschen."""
    await async_remove_store(hass, entry.entry_id)
