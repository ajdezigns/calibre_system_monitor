"""Button to run all checks (including the config scan) now."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SystemMonitorConfigEntry
from .entity import SystemMonitorEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SystemMonitorConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([ScanButton(entry.runtime_data, "scan_now")])


class ScanButton(SystemMonitorEntity, ButtonEntity):
    platform_domain = "button"
    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        await self.coordinator.async_request_scan()
