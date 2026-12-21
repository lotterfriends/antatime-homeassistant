"""Binärsensor: Verbindung zum Sync-Server."""

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import AntatimeConfigEntry
from .entity import AntatimeEntity

PARALLEL_UPDATES = 0

CONNECTED = BinarySensorEntityDescription(
    key="connected",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
    entity_category=EntityCategory.DIAGNOSTIC,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AntatimeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Binärsensor anlegen."""
    async_add_entities([ConnectedSensor(entry.runtime_data, CONNECTED)])


class ConnectedSensor(AntatimeEntity, BinarySensorEntity):
    """An, solange der Stand mit dem Server abgeglichen ist."""

    @property
    def available(self) -> bool:
        """Zeigt gerade auch, dass keine Verbindung besteht."""
        return True

    @property
    def is_on(self) -> bool:
        """Steht die Verbindung?"""
        return self.coordinator.data.connected

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Grund, falls der Server die Integration nicht hereinlässt."""
        return {"problem": self.coordinator.data.problem}
