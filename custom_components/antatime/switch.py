"""Schalter: Zeiterfassung starten und pausieren."""

from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import AntatimeConfigEntry
from .entity import AntatimeEntity

PARALLEL_UPDATES = 1

TRACKING = SwitchEntityDescription(key="tracking", translation_key="tracking")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AntatimeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Schalter anlegen."""
    async_add_entities([TrackingSwitch(entry.runtime_data, TRACKING)])


class TrackingSwitch(AntatimeEntity, SwitchEntity):
    """An, solange die Arbeitszeit läuft."""

    @property
    def is_on(self) -> bool:
        """Läuft die Arbeitszeit?"""
        return self.coordinator.data.today.running

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Starten."""
        await self.coordinator.async_start_tracking()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Pausieren."""
        await self.coordinator.async_pause_tracking()
