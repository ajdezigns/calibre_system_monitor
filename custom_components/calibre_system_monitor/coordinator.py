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
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_call_later,
    async_track_point_in_utc_time,
    async_track_time_change,
)
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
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
    CONF_INSTANCE_NAME,
    CONF_OPTIN_DASHBOARDS,
    CONF_OPTIN_INTEGRATIONS,
    CONF_REPORT_ACTION,
    CONF_REPORT_DAILY,
    CONF_REPORT_HTML,
    CONF_REPORT_INCLUDE_UNAVAILABLE,
    CONF_REPORT_SYSTEM_INFO,
    CONF_REPORT_WAN_IP,
    SYSTEM_THRESHOLDS,
    CONF_REPORT_MIN_GAP,
    CONF_REPORT_NEW_CATEGORIES,
    CONF_REPORT_ON_NEW,
    CONF_REPORT_SKIP_CLEAN,
    CONF_REPORT_TIME,
    CONF_REPORT_TITLE,
    CONF_SCAN_DASHBOARDS,
    CONF_SCAN_ENABLED,
    CONF_SCAN_IGNORED_FILES,
    CONF_SCAN_INTERVAL_HOURS,
    CONF_SCAN_SKIP_DISABLED_AUTOMATIONS,
    CONF_STALE_ENABLED,
    CONF_STARTUP_DELAY,
    CONF_STARTUP_GRACE,
    CONF_UNAVAILABLE_ENABLED,
    CONF_UPDATE_INTERVAL,
    DEFAULT_OPTIONS,
    DOMAIN,
    EVENT_NEW_ISSUE,
    REPORT_ACTION_EMAIL,
)
from .report_mail import EmailNotConfigured, async_send, async_send_email, summary_text

from .heartbeat import Heartbeat
from .sysinfo import async_collect as async_collect_system, async_repairs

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
        self.heartbeat = Heartbeat(hass, self)
        self._follow_up = None  # cancels the pending after-restart report
        self._follow_up_action: str | None = None
        self._ha_started: datetime | None = None
        self._scan: ScanResult | None = None
        self._last_scan: datetime | None = None
        self._force_scan = False
        self._dashboard_entities: frozenset[str] = frozenset()
        self._last_dashboard_scan: datetime | None = None
        self._previous_keys: set[tuple[str, str]] | None = None
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.notified")
        self._notified: set[str] | None = None  # issue keys already reported
        self._last_sent: datetime | None = None  # last "as needed" report
        self._sending = False

    async def async_load(self) -> None:
        """Restore which issues were already reported."""
        stored = await self._store.async_load()
        if stored:
            self._notified = set(stored.get("notified", []))
            self._last_sent = dt_util.parse_datetime(stored["last_sent"]) if stored.get("last_sent") else None

    def _save(self) -> None:
        self._store.async_delay_save(
            lambda: {
                "notified": sorted(self._notified or []),
                "last_sent": self._last_sent.isoformat() if self._last_sent else None,
            },
            5,
        )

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
        self.config_entry.async_on_unload(self.heartbeat.async_start())

        if self.options[CONF_REPORT_DAILY]:
            hour, minute, second = (int(x) for x in (str(self.options[CONF_REPORT_TIME]) + ":0:0").split(":")[:3])

            async def _daily(_now: datetime) -> None:
                await self.async_send_report(scheduled=True)

            self.config_entry.async_on_unload(
                async_track_time_change(self.hass, _daily, hour=hour, minute=minute, second=second)
            )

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
        self._check_new_for_report(data, now)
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

    # ---- scheduled / as-needed report --------------------------------------
    @property
    def instance_name(self) -> str:
        """Name of this Home Assistant in reports (option, else the home name)."""
        return (
            str(self.options.get(CONF_INSTANCE_NAME) or "").strip()
            or self.hass.config.location_name
            or "Home Assistant"
        )

    def _instance_url(self) -> str | None:
        try:
            return get_url(self.hass, prefer_external=True, allow_cloud=True)
        except NoURLAvailableError:
            return None

    def startup_note(self, now: datetime | None = None) -> str | None:
        """Say so when a report is made while unavailable checks are paused after a restart."""
        resume = self._grace_ends(now)
        if resume is None:
            return None
        fmt = "%H:%M"
        note = (
            f"Home Assistant restarted at {dt_util.as_local(self._ha_started).strftime(fmt)}. "
            f"Offline devices and unavailable entities are not counted until "
            f"{dt_util.as_local(resume).strftime(fmt)}, while integrations reconnect, "
            "so this report may show fewer issues than there are."
        )
        if self._follow_up is not None:
            note += f" A full report follows automatically at {dt_util.as_local(resume + timedelta(minutes=1)).strftime(fmt)}."
        return note

    def _past_grace(self, now: datetime) -> bool:
        if self._ha_started is None:
            return False
        return now >= self._ha_started + timedelta(minutes=self.options[CONF_STARTUP_GRACE])

    @callback
    def _check_new_for_report(self, data: HealthData, now: datetime) -> None:
        """Send a report when new issues appear ("as needed")."""
        o = self.options
        if not o[CONF_REPORT_ON_NEW] or not self._past_grace(now):
            return
        cats = set(o[CONF_REPORT_NEW_CATEGORIES])
        items = {f"{c}:{i}": (c, v) for (c, i), v in issue_items(data).items() if c in cats}
        current = set(items)
        if self._notified is None:  # first run ever: remember what exists, send nothing
            self._notified = current
            self._save()
            return
        resolved = self._notified - current
        if resolved:
            self._notified -= resolved  # if it comes back, it is new again
            self._save()
        new = sorted(current - self._notified)
        if not new or self._sending:
            return
        gap = timedelta(hours=o[CONF_REPORT_MIN_GAP])
        if self._last_sent is not None and now - self._last_sent < gap:
            return  # stays pending until the gap has passed
        labels = [issue_label(*items[k]) for k in new]
        self.hass.async_create_task(self._send(data, labels, mark=set(new), as_needed=True))

    async def async_send_report(
        self, scheduled: bool = False, action: str | None = None, follow_up: bool = False
    ) -> dict[str, Any] | None:
        """Run the checks and send the full report now. Returns False if skipped."""
        if not follow_up:
            self._schedule_follow_up(action)
        self._sending = True  # no "as needed" mail while this one is prepared
        try:
            await self.async_request_scan()
        finally:
            self._sending = False
        data = self.data
        if scheduled and self.options[CONF_REPORT_SKIP_CLEAN] and data.total == 0:
            return None
        cats = set(self.options[CONF_REPORT_NEW_CATEGORIES])
        keys = {f"{c}:{i}" for (c, i) in issue_items(data) if c in cats}
        new = sorted(keys - (self._notified or set())) if self._notified is not None else []
        items = issue_items(data)
        labels = [issue_label(c, items[(c, i)]) for c, i in (k.split(":", 1) for k in new) if (c, i) in items]
        return await self._send(
            data, labels, mark=keys, as_needed=False, action=action,
            raise_errors=not scheduled and not follow_up, follow_up=follow_up,
        )

    @callback
    def _schedule_follow_up(self, action: str | None) -> None:
        """A report made while unavailable checks are paused gets a full one when they resume."""
        resume = self._grace_ends()
        if resume is None:
            return
        self._follow_up_action = action
        if self._follow_up is not None:
            return  # one follow-up covers every report sent during this restart

        async def _go(_now: datetime) -> None:
            self._follow_up = None
            try:
                await self.async_send_report(action=self._follow_up_action, follow_up=True)
            except Exception:  # noqa: BLE001 - never let a background send crash
                _LOGGER.exception("The full report after the restart could not be sent")

        self._follow_up = async_track_point_in_utc_time(self.hass, _go, resume + timedelta(minutes=1))
        self.config_entry.async_on_unload(self._cancel_follow_up)

    @callback
    def _cancel_follow_up(self) -> None:
        if self._follow_up is not None:
            self._follow_up()
            self._follow_up = None

    def _grace_ends(self, now: datetime | None = None) -> datetime | None:
        """When unavailable checks resume after the restart, or None if they are not paused."""
        grace = self.options[CONF_STARTUP_GRACE]
        if not grace or self._ha_started is None:
            return None
        resume = self._ha_started + timedelta(minutes=grace)
        return resume if (now or dt_util.utcnow()) < resume else None

    async def _send(
        self,
        data: HealthData,
        new_labels: list[str],
        mark: set[str],
        as_needed: bool,
        action: str | None = None,
        raise_errors: bool = False,
        follow_up: bool = False,
    ) -> dict[str, Any] | None:
        o = self.options
        self._sending = True
        try:
            report = build_report(data)
            report["instance"] = self.instance_name
            report["url"] = self._instance_url()
            report["startup_note"] = self.startup_note()
            report["repairs"] = await async_repairs(self.hass)
            if o[CONF_REPORT_SYSTEM_INFO]:
                report["system"] = await async_collect_system(
                    self.hass, self._ha_started, lookup_wan=o[CONF_REPORT_WAN_IP],
                    thresholds={k: o[k] for k in SYSTEM_THRESHOLDS},
                )
            title = f"[{report['instance']}] {o[CONF_REPORT_TITLE]}"
            if as_needed:
                title = f"{title}: {len(new_labels)} new issue(s)"
            elif follow_up:
                title = f"{title} (full, after restart)"
            kwargs = {
                "full_text": report_text(report),
                "html": o[CONF_REPORT_HTML],
                "include_unavailable": o[CONF_REPORT_INCLUDE_UNAVAILABLE],
                "new_items": new_labels,
            }
            target = action or o[CONF_REPORT_ACTION]
            result: dict[str, Any] = {"sent_with": target}
            if target == REPORT_ACTION_EMAIL:
                try:
                    result["email"] = await async_send_email(self.hass, o, title, report, **kwargs)
                except EmailNotConfigured as err:
                    result["email"] = {"error": str(err), "fallback": "persistent_notification"}
                    # Not set up yet: put the report in HA's notifications instead.
                    await self.hass.services.async_call(
                        "persistent_notification", "create",
                        {
                            "title": title,
                            "message": f"E-mail not sent: {err}. Configure → Report e-mail.\n\n"
                            + summary_text(report, new_labels),
                        },
                        blocking=True,
                    )
            else:
                await async_send(self.hass, target, title, report, **kwargs)
        except HomeAssistantError as err:
            if raise_errors:
                raise
            _LOGGER.error("Could not send the System Monitor report: %s", err)
            return None
        except Exception:  # noqa: BLE001
            if raise_errors:
                raise
            _LOGGER.exception("Could not send the System Monitor report")
            return None
        finally:
            self._sending = False
        # Before the first post-startup baseline, a report sent during the grace
        # period sees only part of the problems: don't let it become the baseline.
        if self._notified is not None:
            self._notified |= mark
        elif self._past_grace(dt_util.utcnow()):
            self._notified = set(mark)
        if as_needed:
            self._last_sent = dt_util.utcnow()
        self._save()
        return result

    # ---- events ----------------------------------------------------------
    def _fire_new_issue_events(self, data: HealthData) -> None:
        items = issue_items(data)
        keys = set(items)
        if self._previous_keys is not None:  # no flood on the first run
            for key in keys - self._previous_keys:
                self.hass.bus.async_fire(
                    EVENT_NEW_ISSUE, {"category": key[0], "id": key[1], **items[key]}
                )
        self._previous_keys = keys


def issue_items(data: HealthData) -> dict[tuple[str, str], dict]:
    """Every current issue, keyed by (category, id)."""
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
    return items


def battery_kind(item: dict[str, Any]) -> str:
    """e.g. "2× AAA"; says which part is unknown when Battery Notes does not have it."""
    btype, qty = item.get("battery_type"), item.get("battery_quantity")
    if btype and qty:
        return f"{qty}× {btype}"
    if btype:
        return f"{btype}, quantity unknown"
    if qty:
        return f"{qty}× battery type unknown"
    return "battery type and quantity unknown"


def issue_label(cat: str, item: dict) -> str:
    """One readable line for an issue."""
    if cat == CAT_OFFLINE_DEVICE:
        return f"Offline: {item.get('device')} ({item.get('integration')}, {item.get('area') or 'no area'})"
    if cat == CAT_BATTERY:
        level = item.get("level")
        lvl = f"{level:.0f}%" if isinstance(level, (int, float)) else "LOW"
        return f"Low battery: {item.get('device') or item.get('name')} {lvl} ({battery_kind(item)})"
    if cat == CAT_STALE:
        return f"Stale: {item.get('device')} (silent {item.get('hours')} h)"
    if cat == CAT_MISSING_ENTITY:
        return f"Missing entity: {item['entity_id']} ({', '.join(item.get('used_in', [])[:2])})"
    if cat == CAT_MISSING_ACTION:
        return f"Missing action: {item['action']}"
    return f"Unavailable: {item.get('entity_id')}"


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
    if report.get("startup_note"):
        lines += [f"NOTE: {report['startup_note']}", ""]
    system = report.get("system") or []

    def section(title: str, rows: list[str]) -> None:
        lines.append(f"== {title} ({len(rows)}) ==")
        lines.extend(rows or ["(none)"])
        lines.append("")

    section(
        "Low batteries",
        [
            f"{b['level'] if b['level'] is not None else 'LOW'}{'%' if b['level'] is not None else ''}"
            f"  {b['name']}  [{b.get('area') or '-'}]"
            + f"  ({battery_kind(b)})"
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
    repairs = report.get("repairs") or []
    if repairs:
        section(
            "Repairs",
            [f"[{r['severity']}] {r['title']}  ({r['integration']}, since {r['since']})" for r in repairs],
        )
    if system:
        lines.append("== System ==")
        marks = {"bad": "!! ", "warn": "! "}
        lines.extend(f"{marks.get(r.get('level'), '')}{r['label']}: {r['value']}" for r in system)
    return "\n".join(lines).rstrip() + "\n"
