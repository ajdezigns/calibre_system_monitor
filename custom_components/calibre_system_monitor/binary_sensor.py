"""Problem binary sensor: on when anything needs attention."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SystemMonitorConfigEntry
from .entity import SystemMonitorEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SystemMonitorConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([HealthProblem(entry.runtime_data, "problem")])


class HealthProblem(SystemMonitorEntity, BinarySensorEntity):
    platform_domain = "binary_sensor"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data
        if data is None or not data.ready:
            return None
        return data.total > 0
