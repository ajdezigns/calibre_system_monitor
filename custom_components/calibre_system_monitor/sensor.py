"""Count sensors for each Calibre Intelligent Living - System Monitor check."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SystemMonitorConfigEntry
from .const import (
    CONF_BATTERY_ENABLED,
    CONF_BATTERY_THRESHOLD,
    CONF_HEARTBEAT_INTERVAL,
    CONF_SCAN_ENABLED,
    CONF_STALE_ENABLED,
    CONF_UNAVAILABLE_ENABLED,
    MAX_ATTR_ITEMS,
)
from .coordinator import HealthData
from .entity import SystemMonitorEntity


def _capped(name: str, items: list[dict]) -> dict[str, Any]:
    attrs: dict[str, Any] = {name: items[:MAX_ATTR_ITEMS]}
    if len(items) > MAX_ATTR_ITEMS:
        attrs[f"{name}_truncated"] = len(items) - MAX_ATTR_ITEMS
    return attrs


@dataclass(frozen=True, kw_only=True)
class HealthSensorDescription(SensorEntityDescription):
    value_fn: Callable[[HealthData], int]
    attrs_fn: Callable[[HealthData, dict], dict[str, Any]]
    option: str | None = None
    list_attrs: frozenset[str] = frozenset()


SENSORS: tuple[HealthSensorDescription, ...] = (
    HealthSensorDescription(
        key="unavailable_entities",
        option=CONF_UNAVAILABLE_ENABLED,
        value_fn=lambda d: len(d.unavailable),
        attrs_fn=lambda d, o: {
            **_capped("entities", d.unavailable),
            "offline_device_count": len(d.offline_devices),
        },
        list_attrs=frozenset({"entities"}),
    ),
    HealthSensorDescription(
        key="offline_devices",
        option=CONF_UNAVAILABLE_ENABLED,
        value_fn=lambda d: len(d.offline_devices),
        attrs_fn=lambda d, o: _capped("devices", d.offline_devices),
        list_attrs=frozenset({"devices"}),
    ),
    HealthSensorDescription(
        key="stale_devices",
        option=CONF_STALE_ENABLED,
        value_fn=lambda d: len(d.stale),
        attrs_fn=lambda d, o: _capped("devices", d.stale),
        list_attrs=frozenset({"devices"}),
    ),
    HealthSensorDescription(
        key="low_batteries",
        option=CONF_BATTERY_ENABLED,
        value_fn=lambda d: len(d.batteries),
        attrs_fn=lambda d, o: {
            **_capped("batteries", d.batteries),
            "threshold": o[CONF_BATTERY_THRESHOLD],
            "lowest": d.batteries[0]["entity_id"] if d.batteries else None,
        },
        list_attrs=frozenset({"batteries"}),
    ),
    HealthSensorDescription(
        key="missing_references",
        option=CONF_SCAN_ENABLED,
        value_fn=lambda d: len(d.missing_entities) + len(d.missing_actions),
        attrs_fn=lambda d, o: {
            **_capped("entities", d.missing_entities),
            **_capped("actions", d.missing_actions),
            "last_scan": d.last_scan.isoformat() if d.last_scan else None,
            "files_scanned": d.scan_files,
            "scan_duration": d.scan_duration,
            "scan_errors": d.scan_errors[:20],
        },
        list_attrs=frozenset({"entities", "actions", "scan_errors"}),
    ),
    HealthSensorDescription(
        key="total_issues",
        value_fn=lambda d: d.total,
        attrs_fn=lambda d, o: {
            "unavailable": len(d.unavailable),
            "offline_devices": len(d.offline_devices),
            "stale_devices": len(d.stale),
            "low_batteries": len(d.batteries),
            "missing_entities": len(d.missing_entities),
            "missing_actions": len(d.missing_actions),
            "last_update": d.updated.isoformat() if d.updated else None,
        },
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SystemMonitorConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        HealthSensor(coordinator, desc)
        for desc in SENSORS
        if desc.option is None or coordinator.options[desc.option]
    ]
    if coordinator.heartbeat.enabled:
        entities.append(HeartbeatSensor(coordinator, "last_heartbeat"))
    async_add_entities(entities)


class HealthSensor(SystemMonitorEntity, SensorEntity):
    """A count of issues, with the details as attributes."""

    platform_domain = "sensor"
    entity_description: HealthSensorDescription
    _attr_state_class = SensorStateClass.MEASUREMENT
    # Long lists stay out of the recorder database.
    _unrecorded_attributes = frozenset(
        {"entities", "offline_devices", "devices", "batteries", "actions", "scan_errors", "last_scan", "last_update"}
    )

    def __init__(self, coordinator, description: HealthSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> int | None:
        data = self.coordinator.data
        if data is None or not data.ready:
            return None
        return self.entity_description.value_fn(data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.coordinator.data
        if data is None or not data.ready:
            return None
        return self.entity_description.attrs_fn(data, self.coordinator.options)


class HeartbeatSensor(SystemMonitorEntity, SensorEntity):
    """When Pulse last answered the heartbeat; attributes say what was sent, any error, and the last report upload."""

    platform_domain = "sensor"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self):
        return self.coordinator.heartbeat.last_ok

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        hb = self.coordinator.heartbeat
        return {
            "last_attempt": hb.last_push.isoformat() if hb.last_push else None,
            "status_sent": hb.last_status,
            "message_sent": hb.last_message,
            "error": hb.last_error,
            "interval_minutes": self.coordinator.options[CONF_HEARTBEAT_INTERVAL],
            "last_report_upload": self.coordinator.last_upload_at.isoformat() if self.coordinator.last_upload_at else None,
            "last_report_uploaded": (self.coordinator.last_upload or {}).get("uploaded"),
            "last_report_error": (self.coordinator.last_upload or {}).get("error"),
        }
