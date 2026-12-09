"""Low battery threshold, adjustable at any time from the device page or a dashboard."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SystemMonitorConfigEntry
from .const import CONF_BATTERY_THRESHOLD
from .entity import SystemMonitorEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SystemMonitorConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([BatteryThresholdNumber(entry.runtime_data, CONF_BATTERY_THRESHOLD)])


class BatteryThresholdNumber(SystemMonitorEntity, NumberEntity):
    """Changing it saves the option and re-checks batteries right away, without a reload."""

    platform_domain = "number"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 1
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.BOX

    @property
    def native_value(self) -> float:
        return self.coordinator.options[CONF_BATTERY_THRESHOLD]

    async def async_set_native_value(self, value: float) -> None:
        value = int(value)
        coordinator = self.coordinator
        coordinator.options[CONF_BATTERY_THRESHOLD] = value
        coordinator.hass.config_entries.async_update_entry(
            coordinator.config_entry,
            options={**coordinator.config_entry.options, CONF_BATTERY_THRESHOLD: value},
        )
        self.async_write_ha_state()
        await coordinator.async_request_refresh()
