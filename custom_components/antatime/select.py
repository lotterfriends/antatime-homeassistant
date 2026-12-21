"""Auswahl: das laufende Projekt."""

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import AntatimeConfigEntry
from .entity import AntatimeEntity

PARALLEL_UPDATES = 1

PROJECT = SelectEntityDescription(key="project", translation_key="project")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AntatimeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Auswahl anlegen."""
    async_add_entities([ProjectSelect(entry.runtime_data, PROJECT)])


class ProjectSelect(AntatimeEntity, SelectEntity):
    """Projekt der laufenden Arbeitszeit.

    Eine Auswahl startet die Zeiterfassung in diesem Projekt bzw. wechselt ohne
    Pause dorthin – wie die Projektliste der Widgets.
    """

    @property
    def available(self) -> bool:
        """Nur, wenn in der App auf Projekte gebucht wird."""
        return super().available and bool(self.coordinator.data.projects)

    @property
    def options(self) -> list[str]:
        """Namen der Projekte."""
        return [p.name for p in self.coordinator.data.projects]

    @property
    def current_option(self) -> str | None:
        """Laufendes Projekt; `None` (unbekannt), solange nichts läuft."""
        if (running := self.coordinator.data.running_project) is None:
            return None
        projects = self.coordinator.data.projects
        return next((p.name for p in projects if p.id == running.id), None)

    async def async_select_option(self, option: str) -> None:
        """Im Projekt starten bzw. dorthin wechseln."""
        projects = self.coordinator.data.projects
        project = next(p for p in projects if p.name == option)
        await self.coordinator.async_start_project(project.id)
