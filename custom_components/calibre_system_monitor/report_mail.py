"""Render the health report as an e-mail (HTML plus plain text) and send it."""

from __future__ import annotations

import logging
import smtplib
import ssl
from collections import defaultdict
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from html import escape
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

_LOGGER = logging.getLogger(__name__)

MAX_ROWS = 300  # per section, keeps the mail a sensible size

# Calibre Intelligent Living brand (same palette and type as the branding integration).
NAVY = "#0B1526"
NAVY_RAISED = "#13213A"
GOLD = "#C5A059"
GOLD_DEEP = "#9A7B3C"
CREAM = "#EAE4D9"
PAPER = "#F6F3EE"
LINE = "#DDD5C7"
SLATE = "#5B6577"
BRICK = "#B23A2E"
LOGO_CID = "calibre-logo"
LOGO_FILE = Path(__file__).parent / "brand" / "dark_logo@2x.png"  # gold + cream, for navy
FONTS_URL = (
    "https://fonts.googleapis.com/css2?family=Cinzel:wght@700"
    "&family=Montserrat:wght@400;500;600&display=swap"
)
_SERIF = "Cinzel,'Trajan Pro',Georgia,'Times New Roman',serif"
_SANS = "Montserrat,'Helvetica Neue',Helvetica,Arial,sans-serif"

_CSS = (
    f"body{{font-family:{_SANS};color:{NAVY};background:{PAPER};margin:0;padding:24px 12px;-webkit-text-size-adjust:100%;text-size-adjust:100%}}"
    ".wrap{max-width:860px;margin:0 auto}"
    f".brand{{background:{NAVY};border-radius:14px 14px 0 0;padding:22px 28px;border-bottom:3px solid {GOLD}}}"
    f".brand .w1{{font-family:{_SERIF};font-weight:700;font-size:24px;letter-spacing:4px;color:{GOLD}}}"
    f".brand .w2{{font-family:{_SANS};font-weight:500;font-size:11px;letter-spacing:2.5px;color:{CREAM}}}"
    f".card{{background:#fff;border:1px solid {LINE};border-radius:12px;padding:20px 24px;margin:0 0 16px}}"
    ".card.head{border-radius:0 0 14px 14px;border-top:0}"
    f"h1{{font-family:{_SERIF};font-weight:700;font-size:20px;letter-spacing:1px;margin:0 0 6px;color:{NAVY}}}"
    f"h2{{font-family:{_SERIF};font-weight:700;font-size:15px;letter-spacing:1px;margin:0 0 12px;color:{NAVY};"
    f"border-left:3px solid {GOLD};padding-left:10px}}"
    f".muted{{color:{SLATE};font-size:13px}}"
    f".note{{background:#FBF4E4;border-left:3px solid {GOLD};color:{NAVY};font-size:13px;padding:10px 12px;margin:10px 0 4px}}"
    f".where{{font-size:14px;margin:0 0 4px;color:{NAVY}}}.where a{{color:{GOLD_DEEP};font-weight:600;text-decoration:none}}"
    "table{border-collapse:collapse;width:100%;font-size:13px}"
    f"th,td{{text-align:left;padding:7px 8px;border-bottom:1px solid {LINE};vertical-align:top;"
    "overflow-wrap:break-word}"
    f".lv-warn{{color:#9A6B00;font-weight:600}}.lv-bad{{color:{BRICK};font-weight:700}}"
    f".alert{{background:#FBF4E4;border-left:3px solid #C98A00;color:{NAVY};font-size:13px;padding:10px 12px;margin:10px 0 4px}}"
    f".alert-bad{{background:#F8E7E4;border-left-color:{BRICK}}}"
    ".sys th{width:38%;font-size:10px;padding-right:10px;white-space:normal}.sys td{font-size:13px}"
    "th,.tiles td{overflow-wrap:normal}.path{word-break:break-all}"
    f"th{{color:{SLATE};font-weight:600;font-size:11px;letter-spacing:1px;text-transform:uppercase}}"
    ".tiles{table-layout:fixed;margin-top:6px}"
    ".tiles td{border:0;text-align:center;vertical-align:top;padding:10px 2px;width:20%}"
    f".n{{font-family:{_SERIF};font-size:28px;font-weight:700}}.bad{{color:{BRICK}}}.ok{{color:{GOLD}}}"
    f".tiles .muted{{font-size:10px;line-height:1.35;letter-spacing:.6px;text-transform:uppercase}}"
    "@media (max-width:480px){.n{font-size:22px}.tiles .muted{font-size:8px;letter-spacing:0}}"
    f"code{{font-size:12px;color:{NAVY_RAISED};word-break:break-all}}"
    ".card{overflow:hidden}"
    "@media (max-width:480px){.card{padding:16px 12px}th,td{padding:6px 4px;font-size:12px}"
    "th{font-size:9.5px;letter-spacing:.4px}code{font-size:11px}.tiles td{padding:8px 0}}"
    f"ul{{margin:0;padding-left:20px}}li{{margin:3px 0}}"
    f".foot{{text-align:center;color:{SLATE};font-size:11px;letter-spacing:2px;padding:8px 0 4px}}"
    f".foot b{{font-family:{_SERIF};color:{GOLD_DEEP};letter-spacing:3px}}"
)


def _local(iso: str | None) -> str:
    if not iso:
        return "-"
    parsed = dt_util.parse_datetime(iso)
    if parsed is None:
        return iso
    return dt_util.as_local(parsed).strftime("%Y-%m-%d %H:%M")


def _table(headers: list[str], rows: list[list[str]], total: int) -> str:
    head = "".join(f"<th>{escape(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    more = ""
    if total > len(rows):
        more = f'<p class="muted">… and {total - len(rows)} more (see the report action for all).</p>'
    return f"<table><tr>{head}</tr>{body}</table>{more}"


def _system_alert(report: dict[str, Any]) -> str:
    """One line near the top when the machine itself needs attention."""
    rows = report.get("system") or []
    flagged = [r for r in rows if r.get("level") in ("bad", "warn")]
    if not flagged:
        return ""
    cls = "alert alert-bad" if any(r["level"] == "bad" for r in flagged) else "alert"
    items = " · ".join(f"{escape(r['label'])}: {escape(r['value'])}" for r in flagged[:4])
    more = f" · +{len(flagged) - 4} more" if len(flagged) > 4 else ""
    return f'<div class="{cls}"><b>System needs attention.</b> {items}{more} (details at the bottom)</div>'


def _section(title: str, count: int, inner: str) -> str:
    if not count:
        return ""
    return f'<div class="card"><h2>{escape(title)} ({count})</h2>{inner}</div>'


def render_html(report: dict[str, Any], title: str, new_items: list[str] | None = None,
                include_unavailable: bool = True, logo_cid: bool = False) -> str:
    """HTML body of the report e-mail."""
    e = escape
    counts = report["counts"]
    tiles = [
        ("Offline devices", counts.get("offline_devices", 0)),
        ("Unavailable entities", counts.get("unavailable", 0)),
        ("Low batteries", counts.get("low_batteries", 0)),
        ("Stale devices", counts.get("stale_devices", 0)),
        ("Missing references", counts.get("missing_entities", 0) + counts.get("missing_actions", 0)),
    ]
    tile_html = "".join(
        f'<td width="20%"><div class="n {"bad" if n else "ok"}">{n}</div>'
        f'<div class="muted">{"<br>".join(e(w) for w in label.split(" ", 1))}</div></td>'
        for label, n in tiles
    )
    where = ""
    if report.get("instance"):
        where = f'<div class="where">Home Assistant: <b>{e(report["instance"])}</b>'
        if report.get("url"):
            where += f' · <a href="{e(report["url"])}">Open</a>'
        where += "</div>"
    if logo_cid:
        brand = (
            f'<img src="cid:{LOGO_CID}" width="220" height="64" alt="Calibre Intelligent Living" '
            'style="display:block;border:0;height:auto;max-width:220px">'
        )
    else:
        brand = '<div class="w1">CALIBRE</div><div class="w2">INTELLIGENT LIVING</div>'
    parts = [
        f'<div class="brand">{brand}</div>'
        f'<div class="card head"><h1>{e(title)}</h1>{where}'
        f'<div class="muted">{report["total_issues"]} issue(s) · {e(_local(report.get("updated")))}</div>'
        + (f'<div class="note"><b>Just restarted.</b> {e(report["startup_note"])}</div>' if report.get("startup_note") else "")
        + _system_alert(report)
        + f'<table class="tiles"><tr>{tile_html}</tr></table></div>'
    ]

    bats = report["low_batteries"]
    parts.append(_section("Low batteries", len(bats), _table(
        ["Level", "Device", "Area", "Battery", "Qty"],
        [[
            e(f"{b['level']:.0f}%" if isinstance(b.get("level"), (int, float)) else "LOW"),
            e(b.get("device") or b.get("name") or b["entity_id"]),
            e(b.get("area") or "-"),
            e(b.get("battery_type") or "Unknown"),
            e(str(b["battery_quantity"])) if b.get("battery_quantity") else "Unknown",
        ] for b in bats[:MAX_ROWS]],
        len(bats),
    )))

    offline = report["offline_devices"]
    parts.append(_section("Offline devices", len(offline), _table(
        ["Device", "Area", "Integration", "Entities", "Since"],
        [[
            e(d.get("device") or "-") + (" <b>⚑ used in config</b>" if d.get("used_in_config") else ""),
            e(d.get("area") or "-"),
            e(d.get("integration") or "-"),
            str(d.get("entities", "")),
            e(_local(d.get("since"))),
        ] for d in offline[:MAX_ROWS]],
        len(offline),
    )))

    stale = report["stale_devices"]
    parts.append(_section("Stale devices", len(stale), _table(
        ["Device", "Area", "Silent for", "Limit"],
        [[
            e(s.get("device") or "-"),
            e(s.get("area") or "-"),
            e(f"{s.get('hours')} h"),
            e(f"{s.get('threshold_hours')} h"),
        ] for s in stale[:MAX_ROWS]],
        len(stale),
    )))

    missing = report["missing_entities"]
    parts.append(_section("Missing entities in config", len(missing), _table(
        ["Entity", "Status", "Used in"],
        [[
            f"<code>{e(m['entity_id'])}</code>",
            e(m.get("status") or "-"),
            '<span class="path">' + "<br>".join(e(u) for u in m.get("used_in", [])[:5]) + "</span>",
        ] for m in missing[:MAX_ROWS]],
        len(missing),
    )))

    actions = report["missing_actions"]
    parts.append(_section("Missing actions in config", len(actions), _table(
        ["Action", "Used in"],
        [[f"<code>{e(m['action'])}</code>", '<span class="path">' + "<br>".join(e(u) for u in m.get("used_in", [])[:5]) + "</span>"] for m in actions[:MAX_ROWS]],
        len(actions),
    )))

    unavailable = report["unavailable"]
    if include_unavailable and unavailable:
        groups: dict[str, list[dict]] = defaultdict(list)
        for u in unavailable:
            groups[u.get("integration") or "-"].append(u)
        rows = []
        for integration, items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
            names = ", ".join(i["entity_id"] for i in items[:8])
            if len(items) > 8:
                names += f", … +{len(items) - 8}"
            rows.append([e(integration), str(len(items)), f"<code>{e(names)}</code>"])
        parts.append(_section(
            "Unavailable / unknown entities", len(unavailable),
            _table(["Integration", "Count", "Entities"], rows, len(rows)),
        ))

    repairs = report.get("repairs") or []
    if repairs:
        sev = {"critical": "lv-bad", "error": "lv-bad", "warning": "lv-warn"}
        parts.append(_section("Repairs", len(repairs), _table(
            ["Severity", "Issue", "Integration", "Since"],
            [[
                f'<span class="{sev.get(r["severity"], "")}">{e(r["severity"].capitalize())}</span>',
                e(r["title"]),
                e(r["integration"]),
                e(r["since"]),
            ] for r in repairs[:MAX_ROWS]],
            len(repairs),
        )))

    system = report.get("system") or []
    if system:
        marks = {"bad": "● ", "warn": "▲ "}
        rows_html = "".join(
            f'<tr><th>{e(r["label"])}</th><td class="lv-{r.get("level", "ok")}">'
            f'{marks.get(r.get("level"), "")}{e(r["value"])}</td></tr>'
            for r in system
        )
        parts.append(f'<div class="card sys"><h2>System</h2><table>{rows_html}</table></div>')

    if new_items:
        items = "".join(f"<li>{e(i)}</li>" for i in new_items[:50])
        parts.append(f'<div class="card"><h2>New since the last report ({len(new_items)})</h2><ul>{items}</ul></div>')

    parts.append(
        '<div class="foot"><b>CALIBRE</b> &nbsp;INTELLIGENT LIVING · SYSTEM MONITOR'
        + (f"<br>{e(report['instance'])}" if report.get("instance") else "")
        + "</div>"
    )
    body = "".join(p for p in parts if p)
    return (
        '<html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<meta name="color-scheme" content="light"><link rel="stylesheet" href="{FONTS_URL}">'
        f'<style>{_CSS}</style></head><body><div class="wrap">{body}</div></body></html>'
    )


def summary_text(report: dict[str, Any], new_items: list[str] | None = None) -> str:
    """Short plain-text summary (for push notifications and the text part of the mail)."""
    c = report["counts"]
    lines = []
    if report.get("instance"):
        lines.append(f"Home Assistant: {report['instance']}" + (f" ({report['url']})" if report.get("url") else ""))
    if report.get("startup_note"):
        lines.append(f"Note: {report['startup_note']}")
    flagged = [r for r in report.get("system") or [] if r.get("level") in ("bad", "warn")]
    if flagged:
        lines.append("System needs attention: " + "; ".join(f"{r['label']}: {r['value']}" for r in flagged[:4]))
    lines += [
        f"{report['total_issues']} issue(s): {c.get('offline_devices', 0)} offline devices, "
        f"{c.get('unavailable', 0)} unavailable entities, {c.get('low_batteries', 0)} low batteries, "
        f"{c.get('stale_devices', 0)} stale devices, "
        f"{c.get('missing_entities', 0) + c.get('missing_actions', 0)} missing references.",
    ]
    if new_items:
        lines += ["", "New:"] + [f"- {i}" for i in new_items[:20]]
        if len(new_items) > 20:
            lines.append(f"- … and {len(new_items) - 20} more")
    return "\n".join(lines)


class EmailNotConfigured(HomeAssistantError):
    """The built-in e-mail sender has no login or recipients yet."""


def _smtp_send(o: dict[str, Any], subject: str, text: str, html: str | None) -> dict[str, Any]:
    """Blocking: send one message (runs in the executor). Returns the server's reply."""
    sender = o["smtp_sender"] or o["smtp_username"]
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((o.get("smtp_sender_name") or "", sender))
    msg["To"] = ", ".join(o["smtp_recipients"])
    msg["Message-ID"] = make_msgid(domain=sender.rpartition("@")[2] or None)
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
        if f"cid:{LOGO_CID}" in html and LOGO_FILE.exists():
            html_part = msg.get_payload()[-1]
            html_part.add_related(
                LOGO_FILE.read_bytes(), "image", "png", cid=f"<{LOGO_CID}>",
                filename="calibre-logo.png", disposition="inline",
            )
    host, port, enc = o["smtp_host"], int(o["smtp_port"]), o["smtp_encryption"]
    context = ssl.create_default_context()
    if enc == "tls":
        server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=30, context=context)
    else:
        server = smtplib.SMTP(host, port, timeout=30)
    try:
        if enc == "starttls":
            server.starttls(context=context)
        if o["smtp_username"]:
            server.login(o["smtp_username"], o["smtp_password"])
        # Step by step (rather than send_message) so the server's final reply,
        # which carries its message/queue id, can be returned.
        code, resp = server.mail(sender)
        if code != 250:
            raise smtplib.SMTPSenderRefused(code, resp, sender)
        accepted, refused = [], {}
        for rcpt in o["smtp_recipients"]:
            rcode, rresp = server.rcpt(rcpt)
            if rcode in (250, 251):
                accepted.append(rcpt)
            else:
                refused[rcpt] = (rcode, rresp.decode(errors="replace"))
        if not accepted:
            server.rset()
            raise smtplib.SMTPRecipientsRefused(refused)
        code, resp = server.data(msg.as_bytes(policy=msg.policy.clone(linesep="\r\n")))
        if code != 250:
            server.rset()
            raise smtplib.SMTPDataError(code, resp)
        return {
            "server": host,
            "from": sender,
            "accepted": accepted,
            "refused": refused,
            "reply": f"{code} {resp.decode(errors='replace')}",
            "message_id": msg["Message-ID"],
        }
    finally:
        try:
            server.quit()
        except smtplib.SMTPException:
            pass


def _check_login(o: dict[str, Any]) -> None:
    """Blocking: connect and log in, without sending anything."""
    host, port, enc = o["smtp_host"], int(o["smtp_port"]), o["smtp_encryption"]
    context = ssl.create_default_context()
    if enc == "tls":
        server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=20, context=context)
    else:
        server = smtplib.SMTP(host, port, timeout=20)
    try:
        if enc == "starttls":
            server.starttls(context=context)
        if o.get("smtp_username"):
            server.login(o["smtp_username"], o.get("smtp_password") or "")
    finally:
        try:
            server.quit()
        except smtplib.SMTPException:
            pass


async def async_validate_email(hass: HomeAssistant, options: dict[str, Any]) -> str | None:
    """Check the e-mail server settings. Returns an error key, or None when they work."""
    try:
        await hass.async_add_executor_job(_check_login, options)
    except smtplib.SMTPAuthenticationError:
        return "invalid_auth"
    except (smtplib.SMTPException, OSError, ValueError):
        return "cannot_connect"
    return None


async def async_send_email(
    hass: HomeAssistant,
    options: dict[str, Any],
    title: str,
    report: dict[str, Any],
    *,
    full_text: str,
    html: bool,
    include_unavailable: bool,
    new_items: list[str] | None = None,
) -> dict[str, Any]:
    """Send the report with the built-in SMTP sender."""
    if not (options.get("smtp_host") and options.get("smtp_recipients")):
        raise EmailNotConfigured("E-mail has no server or recipients yet")
    if not (options.get("smtp_username") and options.get("smtp_password")):
        raise EmailNotConfigured("E-mail has no SMTP login or key yet")
    text = summary_text(report, new_items) + "\n\n" + full_text
    body = render_html(report, title, new_items, include_unavailable, logo_cid=True) if html else None
    try:
        result = await hass.async_add_executor_job(_smtp_send, options, title, text, body)
    except smtplib.SMTPAuthenticationError as err:
        raise HomeAssistantError(f"E-mail login was refused by {options['smtp_host']}: check the SMTP login and key") from err
    except (smtplib.SMTPException, OSError) as err:
        raise HomeAssistantError(f"Could not send e-mail via {options['smtp_host']}: {err}") from err
    _LOGGER.info("Report e-mail accepted by %s: %s", options["smtp_host"], result["reply"])
    return result


async def async_send(
    hass: HomeAssistant,
    action: str,
    title: str,
    report: dict[str, Any],
    *,
    full_text: str,
    html: bool,
    include_unavailable: bool,
    new_items: list[str] | None = None,
) -> None:
    """Send the report through a notify action (e-mail gets HTML)."""
    domain, _, service = action.partition(".")
    if not domain or not service or not hass.services.has_service(domain, service):
        raise HomeAssistantError(f"Notify action {action} not found")

    data: dict[str, Any] = {"title": title}
    gmail = domain == "notify" and any(
        slugify(e.title) == service for e in hass.config_entries.async_entries("google_mail")
    )
    if domain == "persistent_notification" or service == "persistent_notification":
        data["message"] = summary_text(report, new_items) + "\n\n" + full_text[:8000]
    elif html and gmail:  # Google Mail sends the message itself as HTML
        data["message"] = render_html(report, title, new_items, include_unavailable)
    elif html:  # SMTP and similar: HTML part in data.html, text as the fallback
        data["message"] = summary_text(report, new_items) + "\n\n" + full_text
        data["data"] = {"html": render_html(report, title, new_items, include_unavailable)}
    else:
        data["message"] = summary_text(report, new_items)
    await hass.services.async_call(domain, service, data, blocking=True)
