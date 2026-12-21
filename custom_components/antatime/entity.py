"""Gemeinsame Basis der Entitäten."""

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import AntatimeCoordinator
from .sync import Problem


class AntatimeEntity(CoordinatorEntity[AntatimeCoordinator]):
    """Entität eines Sync-Codes."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: AntatimeCoordinator, description: EntityDescription
    ) -> None:
        """Entität dem Gerät des Eintrags zuordnen."""
        super().__init__(coordinator)
        self.entity_description = description
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="AnTaTime",
            manufacturer="AnTaTime",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def available(self) -> bool:
        """Ohne Verbindung gilt der letzte Stand weiter."""
        return self.coordinator.data.problem is not Problem.DELETED
