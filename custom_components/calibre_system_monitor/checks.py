"""Health checks: unavailable entities, stale devices and low batteries."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from fnmatch import fnmatch
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_UNIT_OF_MEASUREMENT,
    PERCENTAGE,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    EntityCategory,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import (
    area_registry as ar,
)
from homeassistant.helpers import (
    device_registry as dr,
)
from homeassistant.helpers import (
    entity_registry as er,
)
from homeassistant.util import dt as dt_util

from .const import (
    CONF_BATTERY_EXCLUDE_DEVICES,
    CONF_BATTERY_EXCLUDE_ENTITIES,
    CONF_BATTERY_INCLUDE_ATTRIBUTE,
    CONF_BATTERY_INCLUDE_BINARY,
    CONF_BATTERY_THRESHOLD,
    CONF_EXCLUDE_AREAS,
    CONF_EXCLUDE_DEVICES,
    CONF_EXCLUDE_ENTITIES,
    CONF_EXCLUDE_INTEGRATIONS,
    CONF_EXCLUDE_PATTERNS,
    CONF_IGNORE_DOMAINS,
    CONF_IGNORE_LABELS,
    CONF_IGNORE_NETWORK_CLIENTS,
    CONF_INCLUDE_DIAGNOSTIC,
    CONF_INCLUDE_UNKNOWN,
    CONF_OPTIN_DEVICES,
    CONF_OPTIN_ENTITIES,
    CONF_OPTIN_INTEGRATIONS,
    CONF_STALE_BATTERY_HOURS,
    CONF_STALE_EXCLUDE_DEVICES,
    CONF_STARTUP_GRACE,
    CONF_TIER_HOURS,
    CONF_TIER_LABELS,
    CONF_UNAVAILABLE_DEBOUNCE,
    CONF_UNAVAILABLE_EXCLUDE_ENTITIES,
    CONF_UNAVAILABLE_EXCLUDE_INTEGRATIONS,
    CONF_UNKNOWN_IGNORE_DOMAINS,
    CONF_UNKNOWN_IGNORE_INTEGRATIONS,
    DOMAIN,
    MAX_FOLDED_ENTITIES,
    NETWORK_CLIENT_MODELS,
    NETWORK_CLIENT_SUFFIXES,
    NETWORK_INTEGRATIONS,
    STATELESS_DOMAINS,
    TIER_COUNT,
)

ATTR_BATTERY_LEVEL = "battery_level"
_MISSING = object()


def device_entry_id(device: dr.DeviceEntry) -> str | None:
    """The device's config entry, without touching deprecated attributes.

    Home Assistant 2026.12 replaced `primary_config_entry` with
    `config_entry_id`; reading the old one runs a costly deprecation check.
    """
    value = getattr(device, "config_entry_id", _MISSING)
    if value is _MISSING:
        return device.primary_config_entry
    return value


def all_devices(dev_reg: dr.DeviceRegistry) -> list[dr.DeviceEntry]:
    """All devices; works with old (mapping) and new (iterable) registries."""
    items = list(dev_reg.devices)
    if items and isinstance(items[0], str):  # older HA: iterating gives ids
        return [d for i in items if (d := dev_reg.async_get(i))]
    return items


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


@dataclass
class Context:
    """Registries and options shared by all checks during one run."""

    hass: HomeAssistant
    options: dict[str, Any]
    now: datetime
    started: datetime | None = None  # when Home Assistant finished starting
    dashboard_entities: frozenset[str] = frozenset()  # entity ids shown on dashboards

    def __post_init__(self) -> None:
        self.ent_reg = er.async_get(self.hass)
        self.dev_reg = dr.async_get(self.hass)
        self.area_reg = ar.async_get(self.hass)
        o = self.options
        self.ignore_labels = set(o.get(CONF_IGNORE_LABELS, []))
        self.exclude_entities = set(o.get(CONF_EXCLUDE_ENTITIES, []))
        self.exclude_patterns = [p.strip() for p in o.get(CONF_EXCLUDE_PATTERNS, []) if p.strip()]
        self.exclude_devices = set(o.get(CONF_EXCLUDE_DEVICES, []))
        self.exclude_areas = set(o.get(CONF_EXCLUDE_AREAS, []))
        self.exclude_integrations = set(o.get(CONF_EXCLUDE_INTEGRATIONS, []))
        self.optin_integrations = set(o.get(CONF_OPTIN_INTEGRATIONS, []))
        self.optin_entities = set(o.get(CONF_OPTIN_ENTITIES, [])) | set(self.dashboard_entities)
        self.optin_devices = set(o.get(CONF_OPTIN_DEVICES, []))
        for entity_id in self.optin_entities:
            if (reg := self.ent_reg.async_get(entity_id)) and reg.device_id:
                self.optin_devices.add(reg.device_id)
        self._device_domain: dict[str, str | None] = {}

    def device_domain(self, device: dr.DeviceEntry) -> str | None:
        """Integration domain of the device's own config entry (cached)."""
        if device.id not in self._device_domain:
            domain = None
            if entry_id := device_entry_id(device):
                if ce := self.hass.config_entries.async_get_entry(entry_id):
                    domain = ce.domain
            self._device_domain[device.id] = domain
        return self._device_domain[device.id]

    def optin_skipped(
        self, entity_id: str | None, entry: er.RegistryEntry | None, device: dr.DeviceEntry | None
    ) -> bool:
        """True if this belongs to an opt-in integration and was not opted in."""
        if not self.optin_integrations:
            return False
        is_optin = (entry is not None and entry.platform in self.optin_integrations) or (
            device is not None and self.device_domain(device) in self.optin_integrations
        )
        if not is_optin:
            return False
        if entity_id and entity_id in self.optin_entities:
            return False
        return not (device is not None and device.id in self.optin_devices)

    # ---- lookups -------------------------------------------------------
    def entry(self, entity_id: str) -> er.RegistryEntry | None:
        return self.ent_reg.async_get(entity_id)

    def device(self, device_id: str | None) -> dr.DeviceEntry | None:
        return self.dev_reg.async_get(device_id) if device_id else None

    def area_id(self, entry: er.RegistryEntry | None, device: dr.DeviceEntry | None) -> str | None:
        if entry and entry.area_id:
            return entry.area_id
        return device.area_id if device else None

    def area_name(self, area_id: str | None) -> str | None:
        if not area_id:
            return None
        area = self.area_reg.async_get_area(area_id)
        return area.name if area else None

    def device_name(self, device: dr.DeviceEntry | None) -> str | None:
        return (device.name_by_user or device.name) if device else None

    # ---- exclusions ----------------------------------------------------
    def device_excluded(self, device: dr.DeviceEntry | None, extra: set[str] = frozenset()) -> bool:
        if device is None:
            return False
        if device.id in self.exclude_devices or device.id in extra:
            return True
        if device.labels & self.ignore_labels:
            return True
        if device.area_id and device.area_id in self.exclude_areas:
            return True
        if self.device_domain(device) in self.exclude_integrations:
            return True
        return self.optin_skipped(None, None, device)

    def entity_excluded(
        self,
        entity_id: str,
        entry: er.RegistryEntry | None,
        device: dr.DeviceEntry | None,
        extra_entities: set[str] = frozenset(),
        extra_devices: set[str] = frozenset(),
    ) -> bool:
        if entity_id in self.exclude_entities or entity_id in extra_entities:
            return True
        if any(fnmatch(entity_id, pat) for pat in self.exclude_patterns):
            return True
        if entry:
            if entry.platform == DOMAIN:
                return True
            if entry.platform in self.exclude_integrations:
                return True
            if entry.labels & self.ignore_labels:
                return True
            if entry.area_id and entry.area_id in self.exclude_areas:
                return True
        if self.optin_skipped(entity_id, entry, device):
            return True
        return self.device_excluded(device, extra_devices)

    def describe(self, state: State, entry: er.RegistryEntry | None, device: dr.DeviceEntry | None) -> dict[str, Any]:
        return {
            "entity_id": state.entity_id,
            "name": state.name,
            "device": self.device_name(device),
            "device_id": device.id if device else None,
            "area": self.area_name(self.area_id(entry, device)),
            "integration": entry.platform if entry else state.domain,
        }


# ---------------------------------------------------------------------------
# Unavailable / unknown entities
# ---------------------------------------------------------------------------
def _network_client(state: State, entry: er.RegistryEntry | None, device: dr.DeviceEntry | None) -> bool:
    """A client of the network (phone, laptop, WLAN), not the network gear itself."""
    if entry is None or entry.platform not in NETWORK_INTEGRATIONS:
        return False
    if state.domain == "device_tracker" or device is None:
        return True
    # Per-client controls (UniFi Insights puts them on the access point or switch).
    if state.entity_id.endswith(NETWORK_CLIENT_SUFFIXES) and state.domain in ("button", "switch"):
        return True
    if device.model in NETWORK_CLIENT_MODELS:
        return True
    return not (device.manufacturer or "").lower().startswith("ubiquiti")


def check_unavailable(ctx: Context) -> tuple[list[dict], list[dict]]:
    """Return (entities, offline_devices).

    Entities of a device that is entirely offline are folded into that device's
    entry, so each offline device is counted once.
    """
    o = ctx.options
    include_unknown = o.get(CONF_INCLUDE_UNKNOWN, True)
    include_diag = o.get(CONF_INCLUDE_DIAGNOSTIC, True)
    debounce = timedelta(minutes=o.get(CONF_UNAVAILABLE_DEBOUNCE, 0))
    ignore_domains = set(o.get(CONF_IGNORE_DOMAINS, []))
    extra_excl = set(o.get(CONF_UNAVAILABLE_EXCLUDE_ENTITIES, []))
    excl_integrations = set(o.get(CONF_UNAVAILABLE_EXCLUDE_INTEGRATIONS, []))
    ignore_clients = o.get(CONF_IGNORE_NETWORK_CLIENTS, True)
    unknown_skip_domains = set(o.get(CONF_UNKNOWN_IGNORE_DOMAINS, []))
    unknown_skip_integrations = set(o.get(CONF_UNKNOWN_IGNORE_INTEGRATIONS, []))
    # Right after a restart many integrations are still connecting: until the
    # grace period ends, ignore entities that went down after startup began.
    grace_from: datetime | None = None
    if ctx.started is not None:
        grace = timedelta(minutes=o.get(CONF_STARTUP_GRACE, 0))
        if ctx.now < ctx.started + grace:
            grace_from = ctx.started - timedelta(minutes=5)

    results: list[dict] = []
    for state in ctx.hass.states.async_all():
        if state.domain in ignore_domains:
            continue
        if state.state == STATE_UNAVAILABLE:
            pass
        elif (
            state.state == STATE_UNKNOWN
            and include_unknown
            and state.domain not in STATELESS_DOMAINS
            and state.domain not in unknown_skip_domains
        ):
            pass
        else:
            continue
        if ctx.now - state.last_changed < debounce:
            continue
        if grace_from is not None and state.last_changed >= grace_from:
            continue
        entry = ctx.entry(state.entity_id)
        if entry and not include_diag and entry.entity_category == EntityCategory.DIAGNOSTIC:
            continue
        if (
            state.state == STATE_UNKNOWN
            and entry is not None
            and entry.platform in unknown_skip_integrations
        ):
            continue
        device = ctx.device(entry.device_id if entry else None)
        if excl_integrations and (
            (entry is not None and entry.platform in excl_integrations)
            or (device is not None and ctx.device_domain(device) in excl_integrations)
        ):
            continue
        if ignore_clients and _network_client(state, entry, device):
            continue
        if ctx.entity_excluded(state.entity_id, entry, device, extra_excl):
            continue

        item = ctx.describe(state, entry, device)
        item["state"] = state.state
        item["since"] = _iso(state.last_changed)
        item["minutes"] = int((ctx.now - state.last_changed).total_seconds() // 60)
        if state.attributes.get("restored"):
            item["reason"] = "orphaned: its integration no longer provides it"
        results.append(item)

    results.sort(key=lambda i: i["since"] or "")
    offline = _offline_devices(ctx, results)
    folded = {e for d in offline for e in d.pop("_entity_ids")}
    return [i for i in results if i["entity_id"] not in folded], offline


def _offline_devices(ctx: Context, unavailable: list[dict]) -> list[dict]:
    """Devices whose own entities are all unavailable."""
    by_device: dict[str, list[dict]] = defaultdict(list)
    for item in unavailable:
        if item["device_id"]:
            by_device[item["device_id"]].append(item)

    offline: list[dict] = []
    for device_id, items in by_device.items():
        if not any(i["state"] == STATE_UNAVAILABLE for i in items):
            continue
        device = ctx.device(device_id)
        if device is None:
            continue
        own = _own_entity_ids(ctx, device)
        if not own:
            continue
        # Every own entity must be down (some may be excluded from the report).
        if any(
            (st := ctx.hass.states.get(e)) is not None and st.state != STATE_UNAVAILABLE for e in own
        ):
            continue
        ids = [i["entity_id"] for i in items]
        offline.append(
            {
                "device": ctx.device_name(device),
                "device_id": device_id,
                "area": ctx.area_name(device.area_id),
                "integration": ctx.device_domain(device) or items[0]["integration"],
                "since": min(i["since"] for i in items),
                "entities": len(ids),
                "entity_ids": ids[:MAX_FOLDED_ENTITIES],
                "used_in_config": False,
                "_entity_ids": ids,
            }
        )
    offline.sort(key=lambda i: i["since"])
    return offline


def _own_entity_ids(ctx: Context, device: dr.DeviceEntry) -> set[str]:
    """Enabled entities that belong to the device's own integration."""
    entry_id = device_entry_id(device)
    ce = ctx.hass.config_entries.async_get_entry(entry_id) if entry_id else None
    result = set()
    for entry in er.async_entries_for_device(ctx.ent_reg, device.id):
        if entry.disabled_by:
            continue
        if ce and entry.config_entry_id != ce.entry_id:
            continue
        result.add(entry.entity_id)
    return result


# ---------------------------------------------------------------------------
# Stale (frozen) devices
# ---------------------------------------------------------------------------
def _is_battery_entity(state: State | None) -> bool:
    return bool(state) and state.attributes.get(ATTR_DEVICE_CLASS) == SensorDeviceClass.BATTERY


def _parse_timestamp(value: str) -> datetime | None:
    parsed = dt_util.parse_datetime(value)
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else dt_util.as_utc(parsed)


def check_stale(ctx: Context) -> list[dict]:
    """Devices that have not reported within their threshold."""
    o = ctx.options
    battery_hours = o.get(CONF_STALE_BATTERY_HOURS, 0)
    extra_excl = set(o.get(CONF_STALE_EXCLUDE_DEVICES, []))
    tiers = [
        (i + 1, set(o.get(CONF_TIER_LABELS.format(i + 1), [])), o.get(CONF_TIER_HOURS.format(i + 1), 0))
        for i in range(TIER_COUNT)
    ]
    tiers = [t for t in tiers if t[1] and t[2]]

    results: list[dict] = []
    for device in all_devices(ctx.dev_reg):
        entry_id = device_entry_id(device)
        if device.disabled_by or not entry_id:
            continue
        ce = ctx.hass.config_entries.async_get_entry(entry_id)
        if ce is None or ce.state is not ConfigEntryState.LOADED:
            continue
        if ctx.device_excluded(device, extra_excl):
            continue

        entries = [
            e
            for e in er.async_entries_for_device(ctx.ent_reg, device.id)
            if not e.disabled_by and e.config_entry_id == ce.entry_id
        ]
        if not entries:
            continue
        labels = set(device.labels)
        for e in entries:
            labels |= e.labels
        states = {e.entity_id: ctx.hass.states.get(e.entity_id) for e in entries}

        tier_name: str | int | None = None
        hours = 0
        for num, tier_labels, tier_hours in tiers:
            if labels & tier_labels:
                tier_name, hours = num, tier_hours
                break
        if not hours and battery_hours and any(_is_battery_entity(s) for s in states.values()):
            tier_name, hours = "battery", battery_hours
        if not hours:
            continue

        live = [s for s in states.values() if s and s.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)]
        if not live:
            continue  # all down: reported by the unavailable check instead

        last_seen, source = None, "last_reported"
        for e in entries:
            name = (e.original_name or "").lower()
            if e.entity_id.endswith("_last_seen") or e.translation_key == "last_seen" or name == "last seen":
                s = states.get(e.entity_id)
                if s and s.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                    last_seen = _parse_timestamp(s.state)
                    if last_seen:
                        source = "last_seen"
                        break
        if last_seen is None:
            last_seen = max(s.last_reported for s in live)

        age = ctx.now - last_seen
        if age <= timedelta(hours=hours):
            continue
        results.append(
            {
                "device": ctx.device_name(device),
                "device_id": device.id,
                "area": ctx.area_name(device.area_id),
                "integration": ce.domain,
                "tier": tier_name,
                "threshold_hours": hours,
                "last_seen": _iso(last_seen),
                "hours": round(age.total_seconds() / 3600, 1),
                "source": source,
            }
        )
    results.sort(key=lambda i: -i["hours"])
    return results


# ---------------------------------------------------------------------------
# Low batteries
# ---------------------------------------------------------------------------
def _battery_type(ctx: Context, device: dr.DeviceEntry | None) -> tuple[str | None, int | None]:
    """(battery type, quantity) from the Battery Notes integration; None where it is not known.

    Battery Notes puts battery_type and battery_quantity on several of a device's
    entities; take each from whichever entity has it, and never guess a quantity.
    """
    btype: str | None = None
    qty: int | None = None
    if device is None:
        return None, None
    for e in er.async_entries_for_device(ctx.ent_reg, device.id):
        if e.platform != "battery_notes":
            continue
        s = ctx.hass.states.get(e.entity_id)
        if s is None:
            continue
        if btype is None and (bt := s.attributes.get("battery_type")) and str(bt).strip().lower() not in ("unknown", "none"):
            btype = str(bt).strip()
        if qty is None and s.attributes.get("battery_quantity") not in (None, ""):
            try:
                value = int(float(s.attributes["battery_quantity"]))
            except (TypeError, ValueError):
                value = 0
            if value > 0:
                qty = value
        if btype is not None and qty is not None:
            break
    return btype, qty
    for e in er.async_entries_for_device(ctx.ent_reg, device.id):
        if e.platform == "battery_notes":
            s = ctx.hass.states.get(e.entity_id)
            if s and (bt := s.attributes.get("battery_type")):
                try:
                    qty = int(s.attributes.get("battery_quantity") or 1)
                except (TypeError, ValueError):
                    qty = None
                return str(bt), qty
    return None


def _battery_candidate(state: State, include_binary: bool, include_attr: bool) -> tuple[int, float | None] | None:
    """Return (rank, level) if this state is a battery reading, else None.

    Rank orders the sources for one device (lower wins):
      0 Battery Notes percentage   1 Battery Notes "low" flag
      2 device's own percentage    3 device's own "low" flag   4 battery_level attribute
    """
    dc = state.attributes.get(ATTR_DEVICE_CLASS)
    if state.domain == "sensor" and dc == SensorDeviceClass.BATTERY:
        if state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) != PERCENTAGE:
            return None
        try:
            return 2, float(state.state)
        except ValueError:
            return None
    if state.domain == "binary_sensor" and dc == "battery" and include_binary:
        if state.state not in (STATE_ON, "off"):
            return None
        return 3, None
    if include_attr and ATTR_BATTERY_LEVEL in state.attributes:
        try:
            return 4, float(state.attributes[ATTR_BATTERY_LEVEL])
        except (TypeError, ValueError):
            return None
    return None


def check_battery(ctx: Context) -> list[dict]:
    """One battery per device: Battery Notes first, else the device's own."""
    o = ctx.options
    threshold = float(o.get(CONF_BATTERY_THRESHOLD, 10))
    include_binary = o.get(CONF_BATTERY_INCLUDE_BINARY, True)
    include_attr = o.get(CONF_BATTERY_INCLUDE_ATTRIBUTE, True)
    extra_entities = set(o.get(CONF_BATTERY_EXCLUDE_ENTITIES, []))
    extra_devices = set(o.get(CONF_BATTERY_EXCLUDE_DEVICES, []))

    # key (device id, or entity id without a device) -> (rank, level, state, entry)
    best: dict[str, tuple[int, float | None, State, er.RegistryEntry | None]] = {}
    for state in ctx.hass.states.async_all():
        cand = _battery_candidate(state, include_binary, include_attr)
        if cand is None:
            continue
        rank, level = cand
        entry = ctx.entry(state.entity_id)
        if entry is not None and entry.platform == "battery_notes" and rank in (2, 3):
            rank -= 2  # Battery Notes wins over the device's own entity
        key = entry.device_id if entry and entry.device_id else state.entity_id
        current = best.get(key)
        if current is None or rank < current[0]:
            best[key] = (rank, level, state, entry)

    results: list[dict] = []
    for rank, level, state, entry in best.values():
        is_low = state.state == STATE_ON if rank in (1, 3) else (level is not None and 0 <= level < threshold)
        if not is_low:
            continue
        device = ctx.device(entry.device_id if entry else None)
        if ctx.entity_excluded(state.entity_id, entry, device, extra_entities, extra_devices):
            continue
        item = ctx.describe(state, entry, device)
        item["level"] = level
        item["source"] = "battery_notes" if rank in (0, 1) else "device"
        item["since"] = _iso(state.last_changed)
        item["battery_type"], item["battery_quantity"] = _battery_type(ctx, device)
        results.append(item)

    results.sort(key=lambda i: (i["level"] is None, i["level"] if i["level"] is not None else 0))
    return results
