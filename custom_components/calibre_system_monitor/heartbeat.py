"""Heartbeat: call the Pulse address every few minutes so Pulse knows this site is alive.

Made for Pulse (``https://pulse.calibreliving.ca/ping/<token>``): ``status`` (up/down) and
``msg`` (a short summary of the issues) are added, and Pulse shows them on the customer's card.
Reports are uploaded to the same address (see report_upload.py). Uptime Kuma push URLs
(``/api/push/<token>``) get the same values; any other URL is called as it is.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
import logging
import time
from typing import TYPE_CHECKING, Any

from yarl import URL

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import (
    CONF_HEARTBEAT_DOWN_CATEGORIES,
    CONF_HEARTBEAT_ENABLED,
    CONF_HEARTBEAT_INTERVAL,
    CONF_HEARTBEAT_URL,
)

if TYPE_CHECKING:
    from .coordinator import SystemMonitorCoordinator

_LOGGER = logging.getLogger(__name__)

TIMEOUT = 15
CATEGORY_NAMES = {
    "offline_device": "offline",
    "unavailable": "unavailable",
    "stale": "stale",
    "battery": "low battery",
    "missing_entity": "missing entities",
    "missing_action": "missing actions",
}


def build_url(url: str, status: str, msg: str, ping_ms: int | None, version: str | None = None) -> str:
    """Fill in status/msg/ping for a Pulse or Kuma-style push URL; leave other URLs alone.

    Pulse addresses also get ``v``, this integration's version, so Pulse can show which
    customers are behind.
    """
    parsed = URL(url)
    if "/ping/" not in parsed.path and "/api/push/" not in parsed.path and "status" not in parsed.query:
        return url
    query = dict(parsed.query)
    query["status"] = status
    query["msg"] = msg[:250]
    if ping_ms is not None:
        query["ping"] = str(ping_ms)
    if version and "/ping/" in parsed.path:
        query["v"] = version
    return str(parsed.with_query(query))


class Heartbeat:
    """Pushes on a timer; keeps the last result for the sensor."""

    def __init__(self, hass: HomeAssistant, coordinator: SystemMonitorCoordinator) -> None:
        self.hass = hass
        self.coordinator = coordinator
        self.last_push: datetime | None = None
        self.last_ok: datetime | None = None
        self.last_status: str | None = None
        self.last_message: str | None = None
        self.last_error: str | None = None
        self._last_ping_ms: int | None = None
        self._failing = False
        self._unsub: Callable[[], None] | None = None

    @property
    def options(self) -> dict[str, Any]:
        return self.coordinator.options

    @property
    def enabled(self) -> bool:
        return bool(self.options.get(CONF_HEARTBEAT_ENABLED) and self.options.get(CONF_HEARTBEAT_URL))

    @callback
    def async_start(self) -> Callable[[], None]:
        """Start pushing; returns the function that stops it."""
        if not self.enabled:
            return lambda: None
        interval = timedelta(minutes=float(self.options[CONF_HEARTBEAT_INTERVAL]))

        async def _tick(_now: datetime | None = None) -> None:
            await self.async_push()

        self._unsub = async_track_time_interval(self.hass, _tick, interval, name="calibre heartbeat")
        self.hass.async_create_background_task(_tick(), "calibre heartbeat first push")
        return self.async_stop

    @callback
    def async_stop(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None

    def status(self) -> tuple[str, str]:
        """("up"|"down", message) from the current checks."""
        data = self.coordinator.data
        if data is None or not data.ready:
            return "up", "OK (starting)"
        from .coordinator import issue_items

        counts: dict[str, int] = {}
        for cat, _id in issue_items(data):
            counts[cat] = counts.get(cat, 0) + 1
        down_cats = set(self.options.get(CONF_HEARTBEAT_DOWN_CATEGORIES) or [])
        bad = {c: n for c, n in counts.items() if c in down_cats and n}
        total = sum(counts.values())
        if bad:
            parts = ", ".join(f"{n} {CATEGORY_NAMES.get(c, c)}" for c, n in sorted(bad.items()))
            return "down", f"{parts} ({total} issues in all)"
        if total:
            return "up", f"OK, {total} issue(s)"
        return "up", "OK"

    async def async_push(self) -> bool:
        """Call the URL once. Returns True when the monitor answered 2xx."""
        if not self.enabled:
            return False
        status, msg = self.status()
        url = build_url(self.options[CONF_HEARTBEAT_URL], status, msg, self._last_ping_ms, self.coordinator.version)
        session = async_get_clientsession(self.hass)
        started = time.monotonic()
        self.last_push = dt_util.utcnow()
        self.last_status, self.last_message = status, msg
        try:
            async with asyncio.timeout(TIMEOUT):
                resp = await session.get(url)
                body = (await resp.text())[:200]
            if resp.status >= 300:
                raise ValueError(f"HTTP {resp.status}: {body.strip()}")
            if '"ok":false' in body.replace(" ", ""):
                raise ValueError(body.strip())  # Kuma answers 200 with ok:false for a wrong token
        except Exception as err:  # noqa: BLE001 - offline, DNS, timeout, wrong token
            self.last_error = str(err) or type(err).__name__
            if not self._failing:
                _LOGGER.warning("Heartbeat to %s failed: %s", URL(url).host, self.last_error)
            self._failing = True
            self.coordinator.async_update_listeners()
            return False
        self._last_ping_ms = round((time.monotonic() - started) * 1000)
        self.last_ok, self.last_error = self.last_push, None
        if self._failing:
            _LOGGER.info("Heartbeat to %s works again", URL(url).host)
        self._failing = False
        self.coordinator.async_update_listeners()
        return True
