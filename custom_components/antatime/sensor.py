"""Sensoren: Arbeitszeit, Soll und Feierabend von heute."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import AntatimeConfigEntry
from .entity import AntatimeEntity
from .model import DayType, Today

PARALLEL_UPDATES = 0


def _time(ms: int | None) -> datetime | None:
    return None if ms is None else dt_util.utc_from_timestamp(ms / 1000)


@dataclass(frozen=True, kw_only=True)
class AntatimeSensorDescription(SensorEntityDescription):
    """Sensor mit der Berechnung seines Werts."""

    value: Callable[[Today], float | str | datetime | None]


SENSORS = (
    AntatimeSensorDescription(
        key="worked_today",
        translation_key="worked_today",
        device_class=SensorDeviceClass.DURATION,
        # Mit `last_reset` um Mitternacht: Die Langzeitstatistik summiert so die
        # Arbeitszeit je Tag, auch wenn sie in der App nachträglich kürzer wird.
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        value=lambda today: today.worked_ms // 60_000,
    ),
    AntatimeSensorDescription(
        key="target_today",
        translation_key="target_today",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        value=lambda today: today.target_ms // 60_000,
    ),
    AntatimeSensorDescription(
        key="remaining_today",
        translation_key="remaining_today",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        value=lambda today: max(
            0, today.target_ms // 60_000 - today.worked_ms // 60_000
        ),
    ),
    AntatimeSensorDescription(
        key="finish",
        translation_key="finish",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda today: _time(today.finish),
    ),
    AntatimeSensorDescription(
        key="running_since",
        translation_key="running_since",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda today: _time(today.since),
    ),
    AntatimeSensorDescription(
        key="paused_since",
        translation_key="paused_since",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda today: None if today.running else _time(today.last_end),
    ),
    AntatimeSensorDescription(
        key="day_type",
        translation_key="day_type",
        device_class=SensorDeviceClass.ENUM,
        options=list(DayType),
        value=lambda today: today.day_type,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AntatimeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Sensoren anlegen."""
    async_add_entities(AntatimeSensor(entry.runtime_data, d) for d in SENSORS)


class AntatimeSensor(AntatimeEntity, SensorEntity):
    """Ein Wert von heute."""

    entity_description: AntatimeSensorDescription

    @property
    def native_value(self) -> float | str | datetime | None:
        """Aktueller Wert."""
        return self.entity_description.value(self.coordinator.data.today)

    @property
    def last_reset(self) -> datetime | None:
        """Beginn des Tages, ab dem summiert wird."""
        if self.entity_description.state_class is not SensorStateClass.TOTAL:
            return None
        return _time(self.coordinator.data.today.day_start)

    @property
    def extra_state_attributes(self) -> dict[str, str] | None:
        """Beim Tag der Name des Feiertags."""
        holiday = self.coordinator.data.today.holiday
        if self.entity_description.key != "day_type" or not holiday:
            return None
        return {"holiday": holiday}
