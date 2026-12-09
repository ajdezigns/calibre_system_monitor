"""Diagnostics about the machine sending the report (bottom of each report).

Everything is best effort: a value that cannot be read is left out, and
nothing here may stop a report from being sent.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
import os
from pathlib import Path
import shutil
from typing import Any

from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .const import SYSTEM_THRESHOLDS

_LOGGER = logging.getLogger(__name__)

WAN_URLS = ("https://api.ipify.org", "https://ifconfig.me/ip")
GIB = 1024**3


def _size(n: float) -> str:
    for unit, div in (("TB", 1024**4), ("GB", GIB), ("MB", 1024**2)):
        if n >= div:
            return f"{n / div:.1f} {unit}"
    return f"{n / 1024:.0f} kB"


def _duration(seconds: float) -> str:
    seconds = int(seconds)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days} d {hours} h"
    if hours:
        return f"{hours} h {minutes} min"
    return f"{minutes} min"


def _read_machine(config_dir: str) -> dict[str, Any]:
    """Blocking reads from /proc, /sys and the file system."""
    out: dict[str, Any] = {}
    try:
        mem: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, rest = line.partition(":")
            mem[key] = int(rest.split()[0]) * 1024
        total, avail = mem["MemTotal"], mem.get("MemAvailable", mem.get("MemFree", 0))
        out["ram"] = (total - avail, total)
        if mem.get("SwapTotal"):
            out["swap"] = (mem["SwapTotal"] - mem.get("SwapFree", 0), mem["SwapTotal"])
    except (OSError, KeyError, ValueError, IndexError):
        pass
    try:
        du = shutil.disk_usage(config_dir)
        out["disk"] = (du.used, du.total, du.free)
    except OSError:
        pass
    try:
        out["load"] = os.getloadavg()
        out["cpus"] = os.cpu_count()
    except (OSError, AttributeError):
        pass
    try:
        out["uptime"] = float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        pass
    temps = []
    for zone in sorted(Path("/sys/class/thermal").glob("thermal_zone*/temp")):
        try:
            value = int(zone.read_text().strip()) / 1000
        except (OSError, ValueError):
            continue
        if 0 < value < 130:
            temps.append(value)
    if temps:
        out["cpu_temp"] = max(temps)
    db = Path(config_dir) / "home-assistant_v2.db"
    try:
        out["db_size"] = db.stat().st_size
    except OSError:
        pass
    return out


async def _wan_ip(hass: HomeAssistant) -> str | None:
    session = async_get_clientsession(hass)
    for url in WAN_URLS:
        try:
            async with asyncio.timeout(5):
                resp = await session.get(url)
                text = (await resp.text()).strip()
            if resp.status == 200 and 6 <= len(text) <= 45 and " " not in text:
                return text
        except Exception:  # noqa: BLE001 - offline or blocked: just leave it out
            continue
    return None


async def _local_ip(hass: HomeAssistant) -> str | None:
    try:
        from homeassistant.components.network import async_get_source_ip

        return await async_get_source_ip(hass)
    except Exception:  # noqa: BLE001
        return None


def _supervisor(hass: HomeAssistant) -> dict[str, Any]:
    try:
        from homeassistant.helpers.hassio import is_hassio

        if not is_hassio(hass):
            return {}
        from homeassistant.components.hassio import get_host_info, get_os_info, get_supervisor_info

        return {
            "host": get_host_info(hass) or {},
            "os": get_os_info(hass) or {},
            "supervisor": get_supervisor_info(hass) or {},
        }
    except Exception:  # noqa: BLE001
        return {}


def _pct(used: float, total: float) -> str:
    return f"{used / total * 100:.0f}%" if total else "-"


# Warning levels: "ok" (plain), "warn" (amber), "bad" (red). Thresholds come
# from the options (Configure -> System diagnostics); see const.SYSTEM_THRESHOLDS.
DB_SHARE_OF_FREE = 0.5


def _level(value: float, warn: float, bad: float | None = None) -> str:
    if bad is not None and value >= bad:
        return "bad"
    return "warn" if value >= warn else "ok"


def _log_errors(hass: HomeAssistant) -> tuple[int, int] | None:
    """(errors, warnings) in Home Assistant's system log since it started (deduplicated, counted)."""
    handler = hass.data.get("system_log")
    if handler is None:
        return None
    errors = warnings = 0
    for entry in handler.records.to_list():
        level, count = entry.get("level"), int(entry.get("count", 1))
        if level in ("ERROR", "CRITICAL"):
            errors += count
        elif level == "WARNING":
            warnings += count
    return errors, warnings


async def async_collect(
    hass: HomeAssistant,
    ha_started: datetime | None,
    lookup_wan: bool = True,
    thresholds: dict[str, float] | None = None,
) -> list[dict[str, str]]:
    """Rows of {label, value, level} describing this Home Assistant and its machine."""
    t = {**SYSTEM_THRESHOLDS, **(thresholds or {})}
    rows: list[dict[str, str]] = []

    def add(label: str, value: str, level: str = "ok") -> None:
        rows.append({"label": label, "value": value, "level": level})

    try:
        machine, local_ip, wan_ip = await asyncio.gather(
            hass.async_add_executor_job(_read_machine, hass.config.config_dir),
            _local_ip(hass),
            _wan_ip(hass) if lookup_wan else asyncio.sleep(0, None),
        )
    except Exception:  # noqa: BLE001
        _LOGGER.debug("Could not collect system diagnostics", exc_info=True)
        return rows
    sup = _supervisor(hass)
    host, os_info, sup_info = sup.get("host", {}), sup.get("os", {}), sup.get("supervisor", {})

    try:
        from homeassistant.helpers.system_info import async_get_system_info

        info = await async_get_system_info(hass)
    except Exception:  # noqa: BLE001
        info = {}

    version = f"Core {HA_VERSION}"
    if os_info.get("version"):
        version += f" · OS {os_info['version']}"
    elif info.get("os_name"):
        version += f" · {info['os_name']} {info.get('os_version', '')}".rstrip()
    if info.get("installation_type"):
        version += f" ({info['installation_type']})"
    add("Home Assistant", version)
    if host.get("hostname") or os_info.get("board") or info.get("arch"):
        parts = [p for p in (host.get("hostname"), os_info.get("board"), info.get("arch")) if p]
        add("Machine", " · ".join(parts))
    if sup_info:
        problems = []
        if sup_info.get("healthy") is False:
            problems.append("unhealthy")
        if sup_info.get("supported") is False:
            problems.append("unsupported")
        add("Supervisor", ", ".join(problems) if problems else "healthy", "bad" if problems else "ok")

    if local_ip:
        add("Local IP", local_ip)
    if lookup_wan:
        if wan_ip:
            add("WAN IP", wan_ip)
        else:
            add("WAN IP", "could not be looked up (no internet?)", "warn")

    if "ram" in machine:
        used, total = machine["ram"]
        add("RAM", f"{_size(used)} of {_size(total)} used ({_pct(used, total)})",
            _level(used / total * 100, t["sys_ram_warn"], t["sys_ram_bad"]))
    if "swap" in machine:
        used, total = machine["swap"]
        add("Swap", f"{_size(used)} of {_size(total)} used ({_pct(used, total)})",
            _level(used / total * 100, t["sys_swap_warn"]))

    free_bytes: float | None = None
    disk: tuple[float, float, float] | None = None
    if host.get("disk_total"):
        total, used = float(host["disk_total"]) * GIB, float(host.get("disk_used", 0)) * GIB
        disk = (used, total, float(host.get("disk_free", 0)) * GIB)
    elif "disk" in machine:
        disk = machine["disk"]
    if disk:
        used, total, free_bytes = disk
        pct = used / total * 100 if total else 0
        level = "bad" if free_bytes < t["sys_disk_free_min_gb"] * GIB else _level(pct, t["sys_disk_warn"], t["sys_disk_bad"])
        add("Disk", f"{_size(free_bytes)} free of {_size(total)} ({_pct(used, total)} used)", level)
    if "db_size" in machine:
        size = machine["db_size"]
        level = "ok"
        note = ""
        if free_bytes is not None and size > free_bytes * DB_SHARE_OF_FREE:
            level, note = "bad", " (more than half the free disk space)"
        elif size >= t["sys_db_warn_gb"] * GIB:
            level, note = "warn", " (large: consider a shorter recorder history)"
        add("Database", _size(size) + note, level)

    if "load" in machine:
        load = machine["load"]
        cpus = machine.get("cpus") or 1
        text = f"{load[0]:.2f} / {load[1]:.2f} / {load[2]:.2f} (1/5/15 min) · {cpus} CPU" + ("s" if cpus > 1 else "")
        add("CPU load", text, _level(load[2] / cpus, t["sys_load_warn"], t["sys_load_bad"]))
    if "cpu_temp" in machine:
        add("CPU temperature", f"{machine['cpu_temp']:.0f} °C", _level(machine["cpu_temp"], t["sys_temp_warn"], t["sys_temp_bad"]))

    if "uptime" in machine:
        add("Machine uptime", _duration(machine["uptime"]))
    if ha_started is not None:
        add("Home Assistant uptime",
            f"{_duration((dt_util.utcnow() - ha_started).total_seconds())} "
            f"(started {dt_util.as_local(ha_started).strftime('%Y-%m-%d %H:%M')})")

    try:
        errs = _log_errors(hass)
        if errs is not None:
            errors, warnings = errs
            add("Log since start", f"{errors} error(s), {warnings} warning(s)", "warn" if errors else "ok")
    except Exception:  # noqa: BLE001
        pass
    try:
        updates = [
            s.attributes.get("friendly_name") or s.entity_id
            for s in hass.states.async_all("update")
            if s.state == "on"
        ]
        add("Updates waiting", f"{len(updates)}" + (
            f" ({', '.join(updates[:5])}{', …' if len(updates) > 5 else ''})" if updates else ""))
    except Exception:  # noqa: BLE001
        pass
    try:
        backup = _last_backup(hass)
        if backup is None:
            add("Last backup", "none found", "warn")
        else:
            text, age_days = backup
            add("Last backup", text, _level(age_days, t["sys_backup_warn_days"], t["sys_backup_bad_days"]))
    except Exception:  # noqa: BLE001
        pass
    add("Entities / integrations", f"{len(hass.states.async_all())} / {len(hass.config_entries.async_entries())}")
    return rows


def _last_backup(hass: HomeAssistant) -> tuple[str, float] | None:
    """Newest successful backup, from the backup integration's sensor if present."""
    newest: datetime | None = None
    for state in hass.states.async_all("sensor"):
        if not state.entity_id.startswith("sensor.backup_last_successful"):
            continue
        when = dt_util.parse_datetime(state.state)
        if when and (newest is None or when > newest):
            newest = when
    if newest is None:
        return None
    age = dt_util.utcnow() - newest
    stamp = dt_util.as_local(newest).strftime("%Y-%m-%d %H:%M")
    return f"{stamp} ({_duration(age.total_seconds())} ago)", age / timedelta(days=1)


def warnings(rows: list[dict[str, str]]) -> list[str]:
    """Short text for each row that needs attention, worst first."""
    bad = [f"{r['label']}: {r['value']}" for r in rows if r.get("level") == "bad"]
    warn = [f"{r['label']}: {r['value']}" for r in rows if r.get("level") == "warn"]
    return bad + warn


SEVERITY_ORDER = {"critical": 0, "error": 1, "warning": 2}


async def async_repairs(hass: HomeAssistant) -> list[dict[str, str]]:
    """Open (not ignored) items from Settings -> Repairs, worst first."""
    try:
        from homeassistant.helpers import issue_registry as ir
        from homeassistant.helpers.translation import async_get_translations

        issues = [i for i in ir.async_get(hass).issues.values() if i.active and not i.dismissed_version]
        if not issues:
            return []
        domains = {i.domain for i in issues}
        try:
            texts = await async_get_translations(hass, hass.config.language, "issues", domains)
        except Exception:  # noqa: BLE001
            texts = {}
    except Exception:  # noqa: BLE001
        _LOGGER.debug("Could not read repairs", exc_info=True)
        return []

    out: list[dict[str, str]] = []
    for issue in issues:
        title = None
        if issue.translation_key:
            title = texts.get(f"component.{issue.domain}.issues.{issue.translation_key}.title")
        if title:
            try:
                title = title.format(**(issue.translation_placeholders or {}))
            except (KeyError, IndexError, ValueError):
                pass
        title = title or (issue.translation_key or issue.issue_id).replace("_", " ")
        severity = str(getattr(issue.severity, "value", issue.severity) or "warning")
        created = dt_util.as_local(issue.created).strftime("%Y-%m-%d") if issue.created else "-"
        out.append({
            "title": title,
            "integration": issue.domain,
            "severity": severity,
            "since": created,
            "fixable": "yes" if issue.is_fixable else "no",
        })
    out.sort(key=lambda r: (SEVERITY_ORDER.get(r["severity"], 3), r["integration"], r["title"]))
    return out
