"""Upload the health report to Pulse (pulse.calibreliving.ca).

The report goes to the same address the heartbeat calls (``https://pulse.../ping/<token>``),
as gzip-compressed JSON in a POST, sent as ``Content-Type: application/gzip``. (The web host's
firewall refuses compressed bodies labelled ``application/json``;
Pulse recognises the gzip bytes itself.) Pulse stores it on the customer's page; a report also counts
as a check-in. If Pulse can't be reached the upload is retried a couple of times and then
dropped quietly: no notification, only a debug log line and the heartbeat sensor's attributes.

Body (format version 1, see Pulse's src/reports.php)::

    {"pulse_report": 1, "kind": "daily" | "as_needed" | "follow_up" | "manual",
     "title": "...", "integration_version": "1.16.0", "new_items": ["..."],
     "report": {...build_report() plus instance, url, startup_note, repairs, system}}
"""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
from typing import Any

from yarl import URL

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

_LOGGER = logging.getLogger(__name__)

FORMAT_VERSION = 1
TIMEOUT = 30
RETRY_DELAYS = (0, 15, 60)  # seconds before each attempt


def upload_url(url: str) -> str:
    """The Pulse address without the heartbeat's query (status, msg, ping)."""
    return str(URL(url.strip()).with_query(None).with_fragment(None))


def build_envelope(
    report: dict[str, Any], kind: str, title: str, new_items: list[str], version: str | None
) -> dict[str, Any]:
    return {
        "pulse_report": FORMAT_VERSION,
        "kind": kind,
        "title": title,
        "integration_version": version,
        "new_items": new_items,
        "report": report,
    }


def _encode(envelope: dict[str, Any]) -> bytes:
    """Blocking (runs in the executor): JSON, then gzip."""
    return gzip.compress(json.dumps(envelope, default=str, ensure_ascii=False).encode("utf-8"), compresslevel=6)


async def async_upload(hass: HomeAssistant, url: str, envelope: dict[str, Any]) -> dict[str, Any]:
    """POST the report to Pulse. Never raises; returns {"uploaded": bool, ...}."""
    if not url or not url.lower().startswith(("http://", "https://")):
        return {"uploaded": False, "error": "No Pulse address set"}
    target = upload_url(url)
    body = await hass.async_add_executor_job(_encode, envelope)
    headers = {"Content-Type": "application/gzip"}
    session = async_get_clientsession(hass)
    error = "not sent"
    for delay in RETRY_DELAYS:
        if delay:
            await asyncio.sleep(delay)
        try:
            async with asyncio.timeout(TIMEOUT):
                resp = await session.post(target, data=body, headers=headers)
                text = (await resp.text())[:200].strip()
        except Exception as err:  # noqa: BLE001 - offline, DNS, timeout: try again
            error = str(err) or type(err).__name__
            continue
        if resp.status < 300:
            return {"uploaded": True, "status": resp.status, "bytes": len(body), "reply": text}
        error = f"HTTP {resp.status}: {text}"
        if 400 <= resp.status < 500 and resp.status not in (408, 429):
            break  # wrong address or refused report: retrying won't help
    _LOGGER.debug("Report upload to %s failed: %s", URL(target).host, error)
    return {"uploaded": False, "error": error}
