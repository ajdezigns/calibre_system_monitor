"""Base entity for Calibre Intelligent Living - System Monitor."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, NAME
from .coordinator import SystemMonitorCoordinator


class SystemMonitorEntity(CoordinatorEntity[SystemMonitorCoordinator]):
    """Common device info and naming."""

    platform_domain: str

    _attr_has_entity_name = True

    def __init__(self, coordinator: SystemMonitorCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{key}"
        # Short entity IDs, e.g. sensor.calibre_monitor_low_batteries
        self.entity_id = f"{self.platform_domain}.calibre_monitor_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.config_entry.entry_id)},
            name=NAME,
            entry_type=DeviceEntryType.SERVICE,
        )
