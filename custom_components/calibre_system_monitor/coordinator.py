"""Coordinator that runs all Calibre Intelligent Living - System Monitor checks."""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .checks import Context, check_battery, check_stale, check_unavailable
from .config_scan import ScanResult, scan_config
from .const import (
    CAT_BATTERY,
    CAT_MISSING_ACTION,
    CAT_MISSING_ENTITY,
    CAT_OFFLINE_DEVICE,
    CAT_STALE,
    CAT_UNAVAILABLE,
    CONF_BATTERY_ENABLED,
    CONF_OPTIN_DASHBOARDS,
    CONF_OPTIN_INTEGRATIONS,
    CONF_SCAN_DASHBOARDS,
    CONF_SCAN_ENABLED,
    CONF_SCAN_IGNORED_FILES,
    CONF_SCAN_INTERVAL_HOURS,
    CONF_SCAN_SKIP_DISABLED_AUTOMATIONS,
    CONF_STALE_ENABLED,
    CONF_STARTUP_DELAY,
    CONF_UNAVAILABLE_ENABLED,
    CONF_UPDATE_INTERVAL,
    DEFAULT_OPTIONS,
    DOMAIN,
    EVENT_NEW_ISSUE,
)

_LOGGER = logging.getLogger(__name__)

# Domains always recognised by the config scan, even with no entities loaded.
_BASE_DOMAINS = {p.value for p in Platform} | {
    "automation", "script", "scene", "group", "zone", "person", "sun",
    "input_boolean", "input_number", "input_select", "input_text",
    "input_datetime", "input_button", "timer", "counter", "schedule",
    "homeassistant", "notify", "persistent_notification", "system_log",
    "logbook", "recorder", "shell_command", "rest_command", "tts",
    "media_player", "device_tracker", "alarm_control_panel", "todo",
}


@dataclass
class HealthData:
    """Result of one run."""

    ready: bool = False
    unavailable: list[dict] = field(default_factory=list)
    offline_devices: list[dict] = field(default_factory=list)
    stale: list[dict] = field(default_factory=list)
    batteries: list[dict] = field(default_factory=list)
    missing_entities: list[dict] = field(default_factory=list)
    missing_actions: list[dict] = field(default_factory=list)
    last_scan: datetime | None = None
    scan_files: int = 0
    scan_duration: float | None = None
    scan_errors: list[str] = field(default_factory=list)
    updated: datetime | None = None

    @property
    def total(self) -> int:
        return (
            len(self.unavailable)
            + len(self.offline_devices)
            + len(self.stale)
            + len(self.batteries)
            + len(self.missing_entities)
            + len(self.missing_actions)
        )


def _merge(options: dict[str, Any]) -> dict[str, Any]:
    return {**DEFAULT_OPTIONS, **options}


class SystemMonitorCoordinator(DataUpdateCoordinator[HealthData]):
    """Runs the checks periodically."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.options = _merge(dict(entry.options))
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=self.options[CONF_UPDATE_INTERVAL]),
        )
        self._ready = False
        self._ha_started: datetime | None = None
        self._scan: ScanResult | None = None
        self._last_scan: datetime | None = None
        self._force_scan = False
        self._dashboard_entities: frozenset[str] = frozenset()
        self._last_dashboard_scan: datetime | None = None
        self._previous_keys: set[tuple[str, str]] | None = None

    # ---- startup ---------------------------------------------------------
    @callback
    def async_start(self) -> None:
        """Start checking once HA has started and the grace period passed."""

        @callback
        def _go(_now: Any = None) -> None:
            self._ready = True
            self._force_scan = True
            self.hass.async_create_task(self.async_refresh())

        @callback
        def _started(_hass: HomeAssistant) -> None:
            self._ha_started = dt_util.utcnow()
            delay = self.options[CONF_STARTUP_DELAY]
            if delay:
                self.config_entry.async_on_unload(async_call_later(self.hass, delay, _go))
            else:
                _go()

        self.config_entry.async_on_unload(async_at_started(self.hass, _started))

    async def async_request_scan(self) -> None:
        """Run everything now, including the config scan."""
        self._ready = True
        self._force_scan = True
        await self.async_refresh()

    # ---- update ----------------------------------------------------------
    async def _async_update_data(self) -> HealthData:
        if not self._ready:
            return HealthData(ready=False)

        o = self.options
        now = dt_util.utcnow()
        data = HealthData(ready=True, updated=now)

        if o[CONF_SCAN_ENABLED]:
            due = self._last_scan is None or now - self._last_scan >= timedelta(
                hours=o[CONF_SCAN_INTERVAL_HOURS]
            )
            if due or self._force_scan:
                await self._run_scan(now)

        if o[CONF_OPTIN_INTEGRATIONS] and o[CONF_OPTIN_DASHBOARDS]:
            due = self._last_dashboard_scan is None or now - self._last_dashboard_scan >= timedelta(
                hours=o[CONF_SCAN_INTERVAL_HOURS]
            )
            if due or self._force_scan:
                await self._run_dashboard_scan(now)
        self._force_scan = False

        started = time.monotonic()
        ctx = Context(self.hass, o, now, self._ha_started, self._dashboard_entities)
        if o[CONF_UNAVAILABLE_ENABLED]:
            data.unavailable, data.offline_devices = check_unavailable(ctx)
        if o[CONF_STALE_ENABLED]:
            data.stale = check_stale(ctx)
        if o[CONF_BATTERY_ENABLED]:
            data.batteries = check_battery(ctx)
        if o[CONF_SCAN_ENABLED] and self._scan is not None:
            self._evaluate_scan(ctx, data)

        self._fire_new_issue_events(data)
        elapsed = time.monotonic() - started
        if elapsed > 1:
            _LOGGER.warning(
                "Checks took %.1f s; consider a longer check interval or more exclusions",
                elapsed,
            )
        return data

    def _known_domains(self) -> set[str]:
        domains = set(_BASE_DOMAINS)
        domains |= {s.domain for s in self.hass.states.async_all()}
        domains |= {e.domain for e in er.async_get(self.hass).entities.values()}
        domains |= set(self.hass.services.async_services())
        domains |= {c.split(".")[0] for c in self.hass.config.components}
        return domains

    async def _run_dashboard_scan(self, now: datetime) -> None:
        """Collect entity ids shown on dashboards (for opt-in integrations)."""
        try:
            result = await self.hass.async_add_executor_job(
                scan_config, self.hass.config.config_dir, self._known_domains(), ["*"], True
            )
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Dashboard scan failed")
            return
        self._dashboard_entities = frozenset(
            r.ref_id for r in result.references if r.kind == "entity"
        )
        self._last_dashboard_scan = now

    async def _run_scan(self, now: datetime) -> None:
        o = self.options
        domains = self._known_domains()
        try:
            self._scan = await self.hass.async_add_executor_job(
                scan_config,
                self.hass.config.config_dir,
                domains,
                list(o[CONF_SCAN_IGNORED_FILES]),
                o[CONF_SCAN_DASHBOARDS],
            )
        except Exception:  # noqa: BLE001 - never let a scan break the checks
            _LOGGER.exception("Config scan failed")
            return
        self._last_scan = now

    def _evaluate_scan(self, ctx: Context, data: HealthData) -> None:
        scan = self._scan
        assert scan is not None
        hass = self.hass
        ent_reg = ctx.ent_reg
        skip_disabled = self.options[CONF_SCAN_SKIP_DISABLED_AUTOMATIONS]

        disabled_automations: set[str] = set()
        if skip_disabled:
            for entry in ent_reg.entities.values():
                if entry.domain == "automation" and entry.platform == "automation":
                    state = hass.states.get(entry.entity_id)
                    if entry.disabled_by or (state and state.state == "off"):
                        disabled_automations.add(entry.unique_id)

        missing_entities: dict[str, dict] = {}
        missing_actions: dict[str, dict] = {}
        referenced: set[str] = set()

        for ref in scan.references:
            if ref.automation_id and ref.automation_id in disabled_automations:
                continue
            where = f"{ref.file}:{ref.line}"
            domain, _, name = ref.ref_id.partition(".")

            exists = hass.states.get(ref.ref_id) is not None
            is_service = hass.services.has_service(domain, name)

            if ref.kind == "action":
                # `action: script.foo` is valid when script.foo exists.
                if is_service or exists or ctx.entity_excluded(ref.ref_id, None, None):
                    continue
                used = missing_actions.setdefault(
                    ref.ref_id, {"action": ref.ref_id, "used_in": []}
                )["used_in"]
                if len(used) < 20:
                    used.append(where)
                continue

            if not exists and is_service:
                continue  # an existing action mentioned outside an action key
            referenced.add(ref.ref_id)
            if exists:
                continue
            reg = ent_reg.async_get(ref.ref_id)
            if reg is not None and reg.platform == DOMAIN:
                continue
            if ctx.entity_excluded(ref.ref_id, reg, ctx.device(reg.device_id if reg else None)):
                continue
            status = "disabled" if reg is not None and reg.disabled_by else "missing"
            item = missing_entities.setdefault(
                ref.ref_id, {"entity_id": ref.ref_id, "status": status, "used_in": []}
            )
            if len(item["used_in"]) < 20:
                item["used_in"].append(where)

        data.missing_entities = sorted(missing_entities.values(), key=lambda i: i["entity_id"])
        data.missing_actions = sorted(missing_actions.values(), key=lambda i: i["action"])
        data.last_scan = self._last_scan
        data.scan_files = len(scan.files_scanned)
        data.scan_duration = scan.duration
        data.scan_errors = scan.errors
        for item in data.unavailable:
            item["used_in_config"] = item["entity_id"] in referenced
        for item in data.offline_devices:
            item["used_in_config"] = any(e in referenced for e in item["entity_ids"])

    # ---- events ----------------------------------------------------------
    def _fire_new_issue_events(self, data: HealthData) -> None:
        items: dict[tuple[str, str], dict] = {}
        for i in data.unavailable:
            items[(CAT_UNAVAILABLE, i["entity_id"])] = i
        for i in data.offline_devices:
            items[(CAT_OFFLINE_DEVICE, i["device_id"])] = i
        for i in data.stale:
            items[(CAT_STALE, i["device_id"])] = i
        for i in data.batteries:
            items[(CAT_BATTERY, i["entity_id"])] = i
        for i in data.missing_entities:
            items[(CAT_MISSING_ENTITY, i["entity_id"])] = i
        for i in data.missing_actions:
            items[(CAT_MISSING_ACTION, i["action"])] = i

        keys = set(items)
        if self._previous_keys is not None:  # no flood on the first run
            for key in keys - self._previous_keys:
                self.hass.bus.async_fire(
                    EVENT_NEW_ISSUE, {"category": key[0], "id": key[1], **items[key]}
                )
        self._previous_keys = keys


def build_report(data: HealthData) -> dict[str, Any]:
    """Full, untruncated report (returned by the report action)."""
    by_cat: dict[str, int] = defaultdict(int)
    by_cat["unavailable"] = len(data.unavailable)
    by_cat["offline_devices"] = len(data.offline_devices)
    by_cat["stale_devices"] = len(data.stale)
    by_cat["low_batteries"] = len(data.batteries)
    by_cat["missing_entities"] = len(data.missing_entities)
    by_cat["missing_actions"] = len(data.missing_actions)
    return {
        "updated": data.updated.isoformat() if data.updated else None,
        "total_issues": data.total,
        "counts": dict(by_cat),
        "unavailable": data.unavailable,
        "offline_devices": data.offline_devices,
        "stale_devices": data.stale,
        "low_batteries": data.batteries,
        "missing_entities": data.missing_entities,
        "missing_actions": data.missing_actions,
        "last_scan": data.last_scan.isoformat() if data.last_scan else None,
        "files_scanned": data.scan_files,
        "scan_errors": data.scan_errors,
    }


def report_text(report: dict[str, Any]) -> str:
    """Plain-text rendering of a report (for files and notifications)."""
    lines: list[str] = [f"Calibre Intelligent Living - System Monitor report — {report['total_issues']} issue(s)", ""]

    def section(title: str, rows: list[str]) -> None:
        lines.append(f"== {title} ({len(rows)}) ==")
        lines.extend(rows or ["(none)"])
        lines.append("")

    section(
        "Low batteries",
        [
            f"{b['level'] if b['level'] is not None else 'LOW'}{'%' if b['level'] is not None else ''}"
            f"  {b['name']}  [{b.get('area') or '-'}]"
            + (f"  ({b['battery_type']})" if b.get("battery_type") else "")
            for b in report["low_batteries"]
        ],
    )
    section(
        "Offline devices",
        [
            f"{d['device']}  [{d.get('area') or '-'}]  {d['integration']}, {d['entities']} entities, since {d['since']}"
            for d in report["offline_devices"]
        ],
    )
    section(
        "Unavailable / unknown entities",
        [f"{u['entity_id']}  {u['state']}  since {u['since']}" for u in report["unavailable"]],
    )
    section(
        "Stale devices",
        [
            f"{s['device']}  {s['hours']}h (limit {s['threshold_hours']}h, {s['source']})"
            for s in report["stale_devices"]
        ],
    )
    section(
        "Missing entities in config",
        [f"{m['entity_id']} ({m['status']})  {', '.join(m['used_in'][:5])}" for m in report["missing_entities"]],
    )
    section(
        "Missing actions in config",
        [f"{m['action']}  {', '.join(m['used_in'][:5])}" for m in report["missing_actions"]],
    )
    return "\n".join(lines).rstrip() + "\n"
