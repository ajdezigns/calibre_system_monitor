"""Calibre Intelligent Living - System Monitor: one place for unavailable entities, stale devices,
low batteries and broken config references."""

from __future__ import annotations

import logging
from pathlib import Path

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN, LEGACY_OPTIONS, SERVICE_REPORT, SERVICE_SCAN, SERVICE_SEND_REPORT
from .coordinator import SystemMonitorCoordinator, build_report, report_text

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.NUMBER, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type SystemMonitorConfigEntry = ConfigEntry[SystemMonitorCoordinator]

ATTR_CREATE_FILE = "create_file"
ATTR_FILE_NAME = "file_name"
ATTR_NOTIFY_ACTION = "notify_action"
ATTR_TITLE = "title"
ATTR_CHUNK_SIZE = "chunk_size"

REPORT_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CREATE_FILE, default=False): cv.boolean,
        vol.Optional(ATTR_FILE_NAME, default="calibre_system_monitor_report.txt"): cv.string,
        vol.Optional(ATTR_NOTIFY_ACTION): cv.string,
        vol.Optional(ATTR_TITLE, default="Calibre Intelligent Living - System Monitor"): cv.string,
        vol.Optional(ATTR_CHUNK_SIZE, default=3500): vol.All(
            vol.Coerce(int), vol.Range(min=200)
        ),
    }
)


def _coordinator(hass: HomeAssistant) -> SystemMonitorCoordinator:
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        return entry.runtime_data
    raise HomeAssistantError("Calibre Intelligent Living - System Monitor is not loaded")


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register actions."""

    async def _scan(call: ServiceCall) -> None:
        await _coordinator(hass).async_request_scan()

    async def _report(call: ServiceCall) -> ServiceResponse:
        coordinator = _coordinator(hass)
        await coordinator.async_request_scan()
        report = build_report(coordinator.data)
        text = report_text(report)

        if call.data[ATTR_CREATE_FILE]:
            name = Path(call.data[ATTR_FILE_NAME]).name  # stay inside /config
            path = Path(hass.config.path(name))
            await hass.async_add_executor_job(path.write_text, text, "utf-8")
            report["file"] = str(path)

        if action := call.data.get(ATTR_NOTIFY_ACTION):
            domain, _, service = action.partition(".")
            if not hass.services.has_service(domain, service):
                raise HomeAssistantError(f"Action {action} not found")
            size = call.data[ATTR_CHUNK_SIZE]
            chunks, current = [], ""
            for line in text.splitlines(keepends=True):
                if current and len(current) + len(line) > size:
                    chunks.append(current)
                    current = ""
                current += line
            chunks.append(current)
            for idx, chunk in enumerate(chunks, start=1):
                title = call.data[ATTR_TITLE]
                if len(chunks) > 1:
                    title = f"{title} ({idx}/{len(chunks)})"
                await hass.services.async_call(
                    domain, service, {"title": title, "message": chunk}, blocking=True
                )

        if call.return_response:
            return report
        return None

    async def _send_report(call: ServiceCall) -> ServiceResponse:
        """Upload the full report to Pulse now (same as the Send report now button)."""
        result = await _coordinator(hass).async_send_report()
        return result if call.return_response else None

    hass.services.async_register(DOMAIN, SERVICE_SCAN, _scan)
    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_REPORT,
        _send_report,
        # notify_action is accepted (and ignored) so automations from before 1.16 keep working.
        schema=vol.Schema({vol.Optional(ATTR_NOTIFY_ACTION): cv.string}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_REPORT,
        _report,
        schema=REPORT_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SystemMonitorConfigEntry) -> bool:
    """Set up Calibre Intelligent Living - System Monitor from a config entry."""
    # Reports go to Pulse since 1.16: drop the old e-mail settings (including the SMTP key).
    if any(key in entry.options for key in LEGACY_OPTIONS):
        hass.config_entries.async_update_entry(
            entry, options={k: v for k, v in entry.options.items() if k not in LEGACY_OPTIONS}
        )
    coordinator = SystemMonitorCoordinator(hass, entry)
    await coordinator.async_load()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SystemMonitorConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
