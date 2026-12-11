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
    async_add_entities([
        ScanButton(entry.runtime_data, "scan_now"),
        SendReportButton(entry.runtime_data, "send_report_now"),
    ])


class ScanButton(SystemMonitorEntity, ButtonEntity):
    platform_domain = "button"
    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        await self.coordinator.async_request_scan()


class SendReportButton(SystemMonitorEntity, ButtonEntity):
    """Upload the full report to Pulse now, the same way as the daily one."""

    platform_domain = "button"
    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        # An upload that fails is dropped quietly (see report_upload.py).
        await self.coordinator.async_send_report()
