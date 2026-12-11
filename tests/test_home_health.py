"""Tests for Calibre Intelligent Living - System Monitor."""

from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import async_fire_time_changed, MockConfigEntry

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er, label_registry as lr

from custom_components.calibre_system_monitor.const import DEFAULT_OPTIONS, DOMAIN


PULSE = "https://pulse.example/ping/0123456789abcdef0123456789abcdef"


@pytest.fixture
def uploads():
    """Reports the integration uploads to Pulse (the upload itself is replaced)."""
    sent: list[dict] = []

    async def _fake(hass, url, envelope):
        sent.append({"url": url, **envelope})
        return {"uploaded": True, "status": 200}

    with patch("custom_components.calibre_system_monitor.coordinator.async_upload", side_effect=_fake):
        yield sent


async def _setup(hass: HomeAssistant, **opts) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        options={**DEFAULT_OPTIONS, "startup_delay": 0, "unavailable_debounce": 0,
                 "unavailable_startup_grace": 0, **opts},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_config_flow(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"instance_name": " Lake House ", "battery_threshold": 15}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pulse"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})  # Pulse address later
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"]["battery_threshold"] == 15
    assert result["options"]["instance_name"] == "Lake House"
    assert result["options"]["heartbeat_enabled"] is False
    assert "report_notify_action" not in result["options"] and "smtp_host" not in result["options"]

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "battery"})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "battery_enabled": True,
            "battery_threshold": 20,
            "battery_include_binary": False,
            "battery_include_attribute": True,
            "battery_exclude_entities": ["sensor.phone_battery"],
        },
    )
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "save"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["battery_threshold"] == 20
    assert entry.options["battery_exclude_entities"] == ["sensor.phone_battery"]
    assert entry.options["battery_exclude_devices"] == []


async def test_unavailable_and_battery(hass: HomeAssistant) -> None:
    ent_reg = er.async_get(hass)
    label = lr.async_get(hass).async_create("ignored")
    ent_reg.async_get_or_create("sensor", "test", "ignored1", suggested_object_id="ignored_thing")
    ent_reg.async_update_entity("sensor.ignored_thing", labels={label.label_id})

    hass.states.async_set("sensor.broken", "unavailable")
    hass.states.async_set("sensor.ignored_thing", "unavailable")
    hass.states.async_set("light.mystery", "unknown")
    hass.states.async_set("button.doorbell", "unknown")  # stateless: not reported
    hass.states.async_set("sensor.lock_battery", "5", {"device_class": "battery", "unit_of_measurement": "%"})
    hass.states.async_set("sensor.remote_battery", "55", {"device_class": "battery", "unit_of_measurement": "%"})
    hass.states.async_set("sensor.phone_battery", "3", {"device_class": "battery", "unit_of_measurement": "%"})
    hass.states.async_set("binary_sensor.smoke_battery", "on", {"device_class": "battery"})
    hass.states.async_set("vacuum.robot", "docked", {"battery_level": 8})

    await _setup(
        hass,
        ignore_labels=[label.label_id],
        battery_exclude_entities=["sensor.phone_battery"],
        scan_enabled=False,
    )

    unavail = hass.states.get("sensor.calibre_monitor_unavailable_entities")
    ids = {e["entity_id"] for e in unavail.attributes["entities"]}
    assert ids == {"sensor.broken", "light.mystery"}
    assert unavail.state == "2"

    batt = hass.states.get("sensor.calibre_monitor_low_batteries")
    ids = [b["entity_id"] for b in batt.attributes["batteries"]]
    assert ids == ["sensor.lock_battery", "vacuum.robot", "binary_sensor.smoke_battery"]
    assert batt.attributes["lowest"] == "sensor.lock_battery"

    assert hass.states.get("binary_sensor.calibre_monitor_problem").state == "on"
    assert hass.states.get("sensor.calibre_monitor_total_issues").state == "5"


async def test_stale_device(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    other = MockConfigEntry(domain="zha_fake")
    other.add_to_hass(hass)
    await hass.config_entries.async_setup(other.entry_id)
    from homeassistant.config_entries import ConfigEntryState
    other.mock_state(hass, ConfigEntryState.LOADED)

    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    device = dev_reg.async_get_or_create(config_entry_id=other.entry_id, identifiers={("zha_fake", "1")}, name="Door sensor")
    ent_reg.async_get_or_create("sensor", "zha_fake", "b1", device_id=device.id, config_entry=other,
                                suggested_object_id="door_battery")
    ent_reg.async_get_or_create("binary_sensor", "zha_fake", "d1", device_id=device.id, config_entry=other,
                                suggested_object_id="door")
    hass.states.async_set("sensor.door_battery", "80", {"device_class": "battery", "unit_of_measurement": "%"})
    hass.states.async_set("binary_sensor.door", "off")

    freezer.tick(timedelta(hours=50))
    await _setup(hass, scan_enabled=False, stale_battery_hours=48)

    stale = hass.states.get("sensor.calibre_monitor_stale_devices")
    assert stale.state == "1"
    item = stale.attributes["devices"][0]
    assert item["device"] == "Door sensor"
    assert item["tier"] == "battery"
    assert item["source"] == "last_reported"


async def test_config_scan_and_report(hass: HomeAssistant, tmp_path: Path) -> None:
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "automations.yaml").write_text(
        "- id: '1'\n"
        "  alias: Lights\n"
        "  triggers:\n"
        "    - trigger: state\n"
        "      entity_id: binary_sensor.gone_motion  # a comment light.in_comment\n"
        "  actions:\n"
        "    - action: light.turn_on\n"
        "      target:\n"
        "        entity_id: light.kitchen\n"
        "    - action: script.does_not_exist\n"
        "    - trigger: door.opened\n"
        "      target:\n"
        "        area_id: hall\n"
        "    - condition: light.is_off\n"
        "- id: '2'\n"
        "  alias: Off one\n"
        "  actions:\n"
        "    - action: light.turn_on\n"
        "      target:\n"
        "        entity_id: light.only_in_disabled\n"
    )
    (tmp_path / "configuration.yaml").write_text("input_number: !include input_number.yaml\n")
    (tmp_path / "secrets.yaml").write_text("x: sensor.secret_thing\n")
    hass.states.async_set("light.kitchen", "on")
    hass.services.async_register("light", "turn_on", lambda call: None)

    ent_reg = er.async_get(hass)
    ent_reg.async_get_or_create("automation", "automation", "2", suggested_object_id="off_one")
    hass.states.async_set("automation.off_one", "off")

    await _setup(hass)
    refs = hass.states.get("sensor.calibre_monitor_missing_references")
    assert {e["entity_id"] for e in refs.attributes["entities"]} == {"binary_sensor.gone_motion"}
    assert refs.attributes["entities"][0]["used_in"] == ["automations.yaml:5"]
    assert [a["action"] for a in refs.attributes["actions"]] == ["script.does_not_exist"]

    response = await hass.services.async_call(
        DOMAIN, "report", {"create_file": True}, blocking=True, return_response=True
    )
    assert response["counts"]["missing_entities"] == 1
    text = (tmp_path / "calibre_system_monitor_report.txt").read_text()
    assert "binary_sensor.gone_motion" in text


async def test_new_issue_event(hass: HomeAssistant) -> None:
    events = []
    hass.bus.async_listen("calibre_system_monitor_new_issue", events.append)
    entry = await _setup(hass, scan_enabled=False)
    hass.states.async_set("sensor.new_break", "unavailable")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert [e.data["id"] for e in events] == ["sensor.new_break"]


async def test_large_install_is_fast(hass: HomeAssistant) -> None:
    """2,000 devices / 10,000 entities: one run of the checks stays well under a second."""
    import time

    from homeassistant.config_entries import ConfigEntryState

    from custom_components.calibre_system_monitor.checks import (
        Context, check_battery, check_stale, check_unavailable,
    )
    from homeassistant.util import dt as dt_util

    other = MockConfigEntry(domain="zha_fake")
    other.add_to_hass(hass)
    other.mock_state(hass, ConfigEntryState.LOADED)
    dev_reg, ent_reg = dr.async_get(hass), er.async_get(hass)
    for d in range(2000):
        dev = dev_reg.async_get_or_create(config_entry_id=other.entry_id, identifiers={("zha_fake", str(d))})
        for k in range(5):
            eid = f"sensor.d{d}_{k}"
            ent_reg.async_get_or_create("sensor", "zha_fake", f"{d}_{k}", device_id=dev.id,
                                        config_entry=other, suggested_object_id=f"d{d}_{k}")
            if k == 0:
                hass.states.async_set(eid, str(d % 100), {"device_class": "battery", "unit_of_measurement": "%"})
            else:
                hass.states.async_set(eid, "unavailable" if d % 3 == 0 else "1")
    ctx = Context(hass, dict(DEFAULT_OPTIONS, unavailable_debounce=0), dt_util.utcnow())
    started = time.monotonic()
    check_unavailable(ctx)
    check_stale(ctx)
    check_battery(ctx)
    elapsed = time.monotonic() - started
    print(f"checks took {elapsed:.3f}s")
    assert elapsed < 1.5


async def test_startup_grace(hass: HomeAssistant) -> None:
    """Entities that go down right after startup are not reported during the grace period."""
    hass.states.async_set("sensor.slow_starter", "unavailable")
    await _setup(hass, unavailable_startup_grace=15, scan_enabled=False)
    assert hass.states.get("sensor.calibre_monitor_unavailable_entities").state == "0"


def _device(hass, domain: str, ident: str, name: str):
    from homeassistant.config_entries import ConfigEntryState

    entries = hass.config_entries.async_entries(domain)
    if entries:
        ce = entries[0]
    else:
        ce = MockConfigEntry(domain=domain)
        ce.add_to_hass(hass)
        ce.mock_state(hass, ConfigEntryState.LOADED)
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=ce.entry_id, identifiers={(domain, ident)}, name=name)
    return ce, dev


def _entity(hass, ce, dev, domain, platform, uid, object_id, state, attrs=None):
    er.async_get(hass).async_get_or_create(
        domain, platform, uid, device_id=dev.id, config_entry=ce if platform == ce.domain else None,
        suggested_object_id=object_id,
    )
    hass.states.async_set(f"{domain}.{object_id}", state, attrs or {})


async def test_one_battery_per_device_prefers_battery_notes(hass: HomeAssistant) -> None:
    pct = {"device_class": "battery", "unit_of_measurement": "%"}
    # A: own 50%, Battery Notes 5%  -> reported once, from Battery Notes
    ce, a = _device(hass, "zha_fake", "a", "Sensor A")
    _entity(hass, ce, a, "sensor", "zha_fake", "a1", "a_battery", "50", pct)
    _entity(hass, ce, a, "sensor", "battery_notes", "a2", "a_battery_plus", "5",
            {**pct, "battery_type": "AAA", "battery_quantity": 1, "battery_type_and_quantity": "AAA"})
    # B: no Battery Notes (or it is disabled) -> own 5% is used
    _, b = _device(hass, "zha_fake", "b", "Sensor B")
    _entity(hass, ce, b, "sensor", "zha_fake", "b1", "b_battery", "5", pct)
    # C: Battery Notes says 60%, own "low" flag on -> Battery Notes wins, not reported
    _, c = _device(hass, "zha_fake", "c", "Sensor C")
    _entity(hass, ce, c, "binary_sensor", "zha_fake", "c1", "c_battery_low", "on", {"device_class": "battery"})
    _entity(hass, ce, c, "sensor", "battery_notes", "c2", "c_battery_plus", "60", pct)
    # D: Battery Notes unavailable -> falls back to own 3%
    _, d = _device(hass, "zha_fake", "d", "Sensor D")
    _entity(hass, ce, d, "sensor", "zha_fake", "d1", "d_battery", "3", pct)
    _entity(hass, ce, d, "sensor", "battery_notes", "d2", "d_battery_plus", "unavailable", pct)

    await _setup(hass, scan_enabled=False, unavailable_enabled=False, stale_enabled=False)
    batt = hass.states.get("sensor.calibre_monitor_low_batteries").attributes["batteries"]
    got = {(b["device"], b["entity_id"], b["source"]) for b in batt}
    assert got == {
        ("Sensor A", "sensor.a_battery_plus", "battery_notes"),
        ("Sensor B", "sensor.b_battery", "device"),
        ("Sensor D", "sensor.d_battery", "device"),
    }
    a_item = next(b for b in batt if b["device"] == "Sensor A")
    # Battery Notes drops the quantity from its combined text when it is 1; it is still reported.
    assert (a_item["battery_type"], a_item["battery_quantity"]) == ("AAA", 1)


async def test_mqtt_opt_in(hass: HomeAssistant, tmp_path: Path) -> None:
    hass.config.config_dir = str(tmp_path)
    (tmp_path / ".storage").mkdir()
    (tmp_path / ".storage" / "lovelace").write_text(
        '{\n  "key": "lovelace",\n  "data": {"config": {"views": [{"cards": [\n'
        '    {"type": "entity", "entity": "sensor.on_dash_temp"}\n  ]}]}}\n}\n'
    )
    ce, neighbour = _device(hass, "mqtt", "n", "Neighbour sensor")
    _entity(hass, ce, neighbour, "sensor", "mqtt", "n1", "neighbour_temp", "unavailable")
    _, dash = _device(hass, "mqtt", "d", "Dashboard sensor")
    _entity(hass, ce, dash, "sensor", "mqtt", "d1", "on_dash_temp", "unavailable")
    _entity(hass, ce, dash, "sensor", "mqtt", "d2", "on_dash_humidity", "unavailable")
    _, picked = _device(hass, "mqtt", "p", "Picked sensor")
    _entity(hass, ce, picked, "sensor", "mqtt", "p1", "picked_temp", "unavailable")
    _entity(hass, ce, picked, "binary_sensor", "mqtt", "p2", "picked_battery_low", "on", {"device_class": "battery"})
    _entity(hass, ce, neighbour, "binary_sensor", "mqtt", "n2", "neighbour_battery_low", "on", {"device_class": "battery"})

    await _setup(hass, scan_enabled=False, optin_include_devices=[picked.id])
    # Both opted-in devices are entirely down: each is reported once, as an offline device.
    offline = hass.states.get("sensor.calibre_monitor_offline_devices").attributes["devices"]
    assert {d["device"]: sorted(d["entity_ids"]) for d in offline} == {
        "Dashboard sensor": ["sensor.on_dash_humidity", "sensor.on_dash_temp"],
    }
    unavail = hass.states.get("sensor.calibre_monitor_unavailable_entities").attributes["entities"]
    assert {e["entity_id"] for e in unavail} == {"sensor.picked_temp"}  # its battery sensor is still up
    batt = hass.states.get("sensor.calibre_monitor_low_batteries").attributes["batteries"]
    assert [b["entity_id"] for b in batt] == ["binary_sensor.picked_battery_low"]


async def test_optin_options_page(hass: HomeAssistant) -> None:
    entry = await _setup(hass, scan_enabled=False)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "optin"})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"optin_integrations": ["mqtt"], "optin_dashboard_auto": True}
    )
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "save"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["optin_include_devices"] == []


async def test_offline_device_folding_and_unavailable_exclusions(hass: HomeAssistant) -> None:
    # A device with every entity down is counted once, with its entities folded in.
    ce, hub = _device(hass, "zha_fake", "hub", "Hub")
    for n in range(3):
        _entity(hass, ce, hub, "sensor", "zha_fake", f"h{n}", f"hub_{n}", "unavailable")
    # A device with only one entity down keeps that entity in the list.
    _, plug = _device(hass, "zha_fake", "plug", "Plug")
    _entity(hass, ce, plug, "sensor", "zha_fake", "p1", "plug_power", "unavailable")
    _entity(hass, ce, plug, "switch", "zha_fake", "p2", "plug", "on")
    # Battery Notes and Music Assistant are ignored by default.
    _entity(hass, ce, plug, "sensor", "battery_notes", "bn", "plug_battery_plus", "unavailable")
    _, player = _device(hass, "zha_fake", "ma", "Web player")
    _entity(hass, ce, player, "media_player", "music_assistant", "ma1", "web_player", "unavailable")
    # UniFi: clients and WLANs are skipped, network gear is still checked.
    dev_reg = dr.async_get(hass)
    _, phone = _device(hass, "zha_fake", "phone", "Phone")
    dev_reg.async_update_device(phone.id, manufacturer="Apple")
    _entity(hass, ce, phone, "device_tracker", "unifi", "u1", "phone", "unavailable")
    _entity(hass, ce, phone, "switch", "unifi", "u2", "phone_block", "unavailable")
    _, wlan = _device(hass, "zha_fake", "wlan", "IOT")
    dev_reg.async_update_device(wlan.id, manufacturer="Ubiquiti Networks", model="UniFi WLAN")
    _entity(hass, ce, wlan, "switch", "unifi", "u3", "iot", "unavailable")
    _, switch = _device(hass, "zha_fake", "sw", "USW Flex Mini")
    dev_reg.async_update_device(switch.id, manufacturer="Ubiquiti Networks", model="USW Flex Mini")
    _entity(hass, ce, switch, "sensor", "unifi_insights", "u4", "flex_cpu", "unavailable")
    _entity(hass, ce, switch, "button", "unifi_insights", "u5", "flex_laptop_reconnect", "unavailable")

    entry = await _setup(hass, scan_enabled=False)
    offline = hass.states.get("sensor.calibre_monitor_offline_devices")
    assert offline.state == "1"
    hub_item = offline.attributes["devices"][0]
    assert hub_item["device"] == "Hub"
    assert hub_item["entities"] == 3
    assert hub_item["integration"] == "zha_fake"
    unavail = hass.states.get("sensor.calibre_monitor_unavailable_entities")
    assert sorted(e["entity_id"] for e in unavail.attributes["entities"]) == ["sensor.flex_cpu", "sensor.plug_power"]
    assert hass.states.get("sensor.calibre_monitor_total_issues").state == "3"

    # Turning the defaults off brings them back.
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "unavailable_exclude_integrations": [], "unavailable_ignore_network_clients": False},
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    unavail = hass.states.get("sensor.calibre_monitor_unavailable_entities").attributes["entities"]
    assert {e["entity_id"] for e in unavail} == {
        "sensor.flex_cpu", "sensor.plug_power", "sensor.plug_battery_plus", "media_player.web_player",
        "device_tracker.phone", "switch.phone_block", "switch.iot", "button.flex_laptop_reconnect",
    }


async def test_unknown_filters(hass: HomeAssistant) -> None:
    ce, dev = _device(hass, "zha_fake", "fw", "Bulb")
    _entity(hass, ce, dev, "update", "zha_fake", "fw1", "bulb_firmware", "unknown")
    _entity(hass, ce, dev, "light", "zha_fake", "l1", "bulb", "on")
    _, city = _device(hass, "zha_fake", "city", "Barrie")
    _entity(hass, ce, city, "sensor", "environment_canada", "ec1", "barrie_humidex", "unknown")
    _entity(hass, ce, city, "sensor", "environment_canada", "ec2", "barrie_temp", "unavailable")
    hass.states.async_set("sensor.other_unknown", "unknown")

    await _setup(hass, scan_enabled=False)
    unavail = hass.states.get("sensor.calibre_monitor_unavailable_entities").attributes["entities"]
    assert {e["entity_id"] for e in unavail} == {"sensor.barrie_temp", "sensor.other_unknown"}


async def test_send_report_uploads_to_pulse(hass: HomeAssistant, uploads) -> None:
    hass.states.async_set("sensor.lock_battery", "5", {"device_class": "battery", "unit_of_measurement": "%"})
    await _setup(hass, scan_enabled=False, report_on_new=False, heartbeat_url=PULSE)
    await hass.services.async_call(DOMAIN, "send_report", blocking=True)
    await hass.async_block_till_done()
    assert len(uploads) == 1
    sent = uploads[0]
    assert sent["url"] == PULSE
    assert sent["pulse_report"] == 1 and sent["kind"] == "manual"
    assert sent["title"] == "[test home] Calibre Intelligent Living - System Monitor report"
    report = sent["report"]
    assert report["instance"] == "test home"
    assert report["counts"]["low_batteries"] == 1 and report["low_batteries"][0]["level"] == 5

    # Automations from before 1.16 that pass notify_action still work: it is ignored.
    await hass.services.async_call(DOMAIN, "send_report", {"notify_action": "notify.phone"}, blocking=True)
    await hass.async_block_till_done()
    assert len(uploads) == 2


async def test_report_as_needed(hass: HomeAssistant, uploads) -> None:
    pct = {"device_class": "battery", "unit_of_measurement": "%"}
    hass.states.async_set("sensor.old_battery", "5", pct)
    await _setup(hass, scan_enabled=False, report_daily=False, report_min_gap_hours=0)
    assert uploads == []  # what already exists is the baseline, not news

    hass.states.async_set("sensor.new_battery", "3", pct)
    await hass.services.async_call(DOMAIN, "scan", blocking=True)
    await hass.async_block_till_done()
    assert len(uploads) == 1
    assert uploads[0]["kind"] == "as_needed"
    assert "1 new issue" in uploads[0]["title"]
    assert uploads[0]["new_items"] == ["Low battery: new battery 3% (battery type and quantity unknown)"]

    # Nothing new: no second report.
    await hass.services.async_call(DOMAIN, "scan", blocking=True)
    await hass.async_block_till_done()
    assert len(uploads) == 1


async def test_report_during_grace_is_not_the_baseline(hass: HomeAssistant, freezer: FrozenDateTimeFactory, uploads) -> None:
    pct = {"device_class": "battery", "unit_of_measurement": "%"}
    hass.states.async_set("sensor.old_battery", "5", pct)
    await _setup(hass, scan_enabled=False, report_daily=False,
                 report_min_gap_hours=0, unavailable_startup_grace=30)
    await hass.services.async_call(DOMAIN, "send_report", blocking=True)  # during the grace period
    assert len(uploads) == 1
    hass.states.async_set("sensor.mid_battery", "4", pct)
    freezer.tick(timedelta(minutes=31))
    await hass.services.async_call(DOMAIN, "scan", blocking=True)  # first run after grace: baseline only
    await hass.async_block_till_done()
    # No "new issues" report (the full report after the restart may also have gone out by now).
    assert "as_needed" not in [u["kind"] for u in uploads]
    assert uploads[0]["kind"] == "manual"


async def test_old_email_settings_are_removed(hass: HomeAssistant, uploads) -> None:
    entry = await _setup(hass, scan_enabled=False, report_on_new=False, report_notify_action="email",
                         report_html=True, smtp_username="u@smtp-brevo.com", smtp_password="key",
                         smtp_recipients=["me@example.com"])
    for key in ("report_notify_action", "report_html", "smtp_username", "smtp_password", "smtp_recipients"):
        assert key not in entry.options, key
    await hass.services.async_call(DOMAIN, "send_report", blocking=True)
    await hass.async_block_till_done()
    assert len(uploads) == 1


async def test_every_options_page_serializes(hass: HomeAssistant) -> None:
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv

    entry = await _setup(hass, scan_enabled=False)
    for page in ["site", "general", "optin", "unavailable", "stale", "battery", "config_scan", "report", "system", "heartbeat"]:
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": page})
        assert result["type"] is FlowResultType.FORM, page
        voluptuous_serialize.convert(result["data_schema"], custom_serializer=cv.custom_serializer)
        hass.config_entries.options.async_abort(result["flow_id"])


async def test_setup_with_pulse_address(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(PULSE, text="OK")
    aioclient_mock.get("https://pulse.example/ping/ffffffffffffffffffffffffffffffff", status=404, text="Not found")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"instance_name": "Cottage", "battery_threshold": 20}
    )
    assert result["step_id"] == "pulse"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"heartbeat_url": "pulse.example"})
    assert result["errors"] == {"heartbeat_url": "url_required"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"heartbeat_url": "https://pulse.example/ping/ffffffffffffffffffffffffffffffff"})
    assert result["errors"] == {"heartbeat_url": "heartbeat_failed"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"heartbeat_url": f" {PULSE} "})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    o = result["options"]
    assert o["heartbeat_url"] == PULSE and o["heartbeat_enabled"] is True
    assert o["instance_name"] == "Cottage"
    assert "status=up" in str(aioclient_mock.mock_calls[-1][1])  # the test check-in carries the status


async def test_battery_threshold_number(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.lock_battery", "5", {"device_class": "battery", "unit_of_measurement": "%"})
    hass.states.async_set("sensor.remote_battery", "15", {"device_class": "battery", "unit_of_measurement": "%"})
    await _setup(hass, scan_enabled=False)

    number = hass.states.get("number.calibre_monitor_battery_threshold")
    assert float(number.state) == 10
    assert hass.states.get("sensor.calibre_monitor_low_batteries").state == "1"

    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.calibre_monitor_battery_threshold", "value": 20}, blocking=True
    )
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.options["battery_threshold"] == 20
    assert float(hass.states.get("number.calibre_monitor_battery_threshold").state) == 20
    assert hass.states.get("sensor.calibre_monitor_low_batteries").state == "2"


async def test_report_notes_restart_grace(hass: HomeAssistant, freezer: FrozenDateTimeFactory, uploads) -> None:
    await _setup(hass, scan_enabled=False, report_on_new=False, unavailable_startup_grace=15)
    await hass.services.async_call(DOMAIN, "send_report", blocking=True)
    await hass.async_block_till_done()
    note = uploads[0]["report"]["startup_note"]
    assert "Home Assistant restarted at" in note and "A full report follows automatically at" in note

    # A second report during the grace period does not add a second follow-up.
    await hass.services.async_call(DOMAIN, "send_report", blocking=True)
    await hass.async_block_till_done()
    assert len(uploads) == 2

    # When the checks resume, the full report goes out on its own, once.
    uploads.clear()
    freezer.tick(timedelta(minutes=17))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(uploads) == 1
    assert uploads[0]["kind"] == "follow_up"
    assert uploads[0]["title"].endswith("(full, after restart)")
    assert not uploads[0]["report"]["startup_note"]

    # Outside the grace period nothing extra is scheduled.
    uploads.clear()
    await hass.services.async_call(DOMAIN, "send_report", blocking=True)
    freezer.tick(timedelta(minutes=30))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(uploads) == 1


async def test_options_back_and_discard(hass: HomeAssistant) -> None:
    await _setup(hass, scan_enabled=False)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    before = dict(entry.options)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["description_placeholders"]["pending"] == "No unsaved changes."
    assert "discard" in result["menu_options"]

    # A change is listed, then thrown away by "Close without saving".
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "battery"})
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"battery_enabled": True, "battery_threshold": 40, "battery_include_binary": True,
         "battery_include_attribute": True},
    )
    assert result["description_placeholders"]["pending"] == "**Unsaved changes:** Low batteries."
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "discard"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "discarded"
    assert dict(entry.options) == before


async def test_report_system_section(hass: HomeAssistant, uploads) -> None:
    from unittest.mock import AsyncMock

    hass.states.async_set("update.core", "on", {"friendly_name": "Core update"})
    await _setup(hass, scan_enabled=False, report_on_new=False)
    with (
        patch("custom_components.calibre_system_monitor.sysinfo._wan_ip", AsyncMock(return_value="203.0.113.7")),
        patch("custom_components.calibre_system_monitor.sysinfo._local_ip", AsyncMock(return_value="192.168.0.10")),
    ):
        await hass.services.async_call(DOMAIN, "send_report", blocking=True)
        await hass.async_block_till_done()
    system = uploads[0]["report"]["system"]
    text = str(system)
    for word in ("WAN IP", "203.0.113.7", "192.168.0.10", "RAM", "Disk", "Core update", "Home Assistant uptime"):
        assert word in text, word
    # No backup sensor in the test: flagged amber.
    backup = next(r for r in system if r["label"] == "Last backup")
    assert backup["value"] == "none found" and backup["level"] == "warn"

    # Both switches off: no lookup and no section.
    uploads.clear()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    hass.config_entries.async_update_entry(entry, options={**entry.options, "report_wan_ip": False})
    assert await hass.config_entries.async_reload(entry.entry_id)
    with patch("custom_components.calibre_system_monitor.sysinfo._wan_ip") as wan:
        await hass.services.async_call(DOMAIN, "send_report", blocking=True)
        await hass.async_block_till_done()
    wan.assert_not_called()
    assert "WAN IP" not in str(uploads[0]["report"]["system"])
    uploads.clear()
    hass.config_entries.async_update_entry(entry, options={**entry.options, "report_system_info": False})
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.services.async_call(DOMAIN, "send_report", blocking=True)
    await hass.async_block_till_done()
    assert "system" not in uploads[0]["report"]


def test_system_levels() -> None:
    from custom_components.calibre_system_monitor import sysinfo

    assert sysinfo._level(79, 80, 90) == "ok"
    assert sysinfo._level(85, 80, 90) == "warn"
    assert sysinfo._level(95, 80, 90) == "bad"
    rows = [
        {"label": "Disk", "value": "1 GB free", "level": "bad"},
        {"label": "Repairs", "value": "2", "level": "warn"},
        {"label": "RAM", "value": "ok", "level": "ok"},
    ]
    assert sysinfo.warnings(rows) == ["Disk: 1 GB free", "Repairs: 2"]



async def test_system_thresholds_are_options(hass: HomeAssistant) -> None:
    from unittest.mock import AsyncMock, patch

    from custom_components.calibre_system_monitor import sysinfo

    machine = {"disk": (85 * 1024**3, 100 * 1024**3, 15 * 1024**3), "ram": (50, 100)}
    with (
        patch.object(sysinfo, "_read_machine", return_value=machine),
        patch.object(sysinfo, "_local_ip", AsyncMock(return_value=None)),
    ):
        rows = await sysinfo.async_collect(hass, None, lookup_wan=False)
        disk = next(r for r in rows if r["label"] == "Disk")
        assert disk["level"] == "warn"  # 85 % used, default amber at 80
        rows = await sysinfo.async_collect(hass, None, lookup_wan=False, thresholds={"sys_disk_warn": 90, "sys_disk_bad": 95})
        disk = next(r for r in rows if r["label"] == "Disk")
        assert disk["level"] == "ok"
        rows = await sysinfo.async_collect(hass, None, lookup_wan=False, thresholds={"sys_disk_free_min_gb": 20})
        assert next(r for r in rows if r["label"] == "Disk")["level"] == "bad"

    # The page saves the values.
    await _setup(hass, scan_enabled=False)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "system"})
    assert result["type"] is FlowResultType.FORM
    values = {k: v for k, v in entry.options.items() if k.startswith("sys_") or k in ("report_system_info", "report_wan_ip")}
    bad = {**values, "sys_ram_warn": 90, "sys_ram_bad": 80}
    result = await hass.config_entries.options.async_configure(result["flow_id"], bad)
    assert result["errors"] == {"sys_ram_bad": "red_below_amber"}
    values.update({"sys_disk_warn": 70, "sys_backup_bad_days": 14})
    result = await hass.config_entries.options.async_configure(result["flow_id"], values)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "save"})
    assert entry.options["sys_disk_warn"] == 70 and entry.options["sys_backup_bad_days"] == 14


async def test_report_repairs_section(hass: HomeAssistant, uploads) -> None:
    from homeassistant.helpers import issue_registry as ir

    ir.async_create_issue(hass, "test", "old_thing", is_fixable=False, severity=ir.IssueSeverity.ERROR,
                          translation_key="old_thing_removed")
    ir.async_create_issue(hass, "test", "ignored", is_fixable=False, severity=ir.IssueSeverity.WARNING,
                          translation_key="ignored_issue")
    ir.async_ignore_issue(hass, "test", "ignored", True)
    await _setup(hass, scan_enabled=False, report_on_new=False)
    await hass.services.async_call(DOMAIN, "send_report", blocking=True)
    await hass.async_block_till_done()
    repairs = uploads[0]["report"]["repairs"]
    assert [r["title"] for r in repairs] == ["old thing removed"]
    assert repairs[0]["severity"] == "error"


async def test_battery_type_and_quantity_unknowns(hass: HomeAssistant) -> None:
    from custom_components.calibre_system_monitor.coordinator import battery_kind

    pct = {"device_class": "battery", "unit_of_measurement": "%"}
    ce, a = _device(hass, "zha_fake", "a", "Both known")
    _entity(hass, ce, a, "sensor", "zha_fake", "a1", "a_battery", "5", pct)
    _entity(hass, ce, a, "sensor", "battery_notes", "a2", "a_type", "2× AAA", {"battery_type": "AAA", "battery_quantity": 2})
    _, b = _device(hass, "zha_fake", "b", "No quantity")
    _entity(hass, ce, b, "sensor", "zha_fake", "b1", "b_battery", "5", pct)
    _entity(hass, ce, b, "sensor", "battery_notes", "b2", "b_type", "CR2032", {"battery_type": "CR2032"})
    _, c = _device(hass, "zha_fake", "c", "No Battery Notes")
    _entity(hass, ce, c, "sensor", "zha_fake", "c1", "c_battery", "5", pct)
    _, d = _device(hass, "zha_fake", "d", "Split across entities")
    _entity(hass, ce, d, "sensor", "zha_fake", "d1", "d_battery", "5", pct)
    _entity(hass, ce, d, "sensor", "battery_notes", "d2", "d_type", "AA", {"battery_type": "AA"})
    _entity(hass, ce, d, "binary_sensor", "battery_notes", "d3", "d_low", "off", {"battery_type": "AA", "battery_quantity": 4})
    _, f = _device(hass, "zha_fake", "f", "Unknown type")
    _entity(hass, ce, f, "sensor", "zha_fake", "f1", "f_battery", "5", pct)
    _entity(hass, ce, f, "sensor", "battery_notes", "f2", "f_type", "unknown", {"battery_type": "Unknown", "battery_quantity": 3})

    await _setup(hass, scan_enabled=False, unavailable_enabled=False, stale_enabled=False)
    batt = {b["device"]: b for b in hass.states.get("sensor.calibre_monitor_low_batteries").attributes["batteries"]}
    got = {name: (i.get("battery_type"), i.get("battery_quantity")) for name, i in batt.items()}
    assert got == {
        "Both known": ("AAA", 2),
        "No quantity": ("CR2032", None),  # never assumed to be 1
        "No Battery Notes": (None, None),
        "Split across entities": ("AA", 4),
        "Unknown type": (None, 3),
    }
    assert battery_kind(batt["Both known"]) == "2× AAA"
    assert battery_kind(batt["No quantity"]) == "CR2032, quantity unknown"
    assert battery_kind(batt["No Battery Notes"]) == "battery type and quantity unknown"
    assert battery_kind(batt["Unknown type"]) == "3× battery type unknown"


async def test_send_report_button(hass: HomeAssistant, uploads) -> None:
    await _setup(hass, scan_enabled=False, report_on_new=False)
    assert hass.states.get("button.calibre_monitor_send_report_now") is not None
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.calibre_monitor_send_report_now"}, blocking=True
    )
    await hass.async_block_till_done()
    assert len(uploads) == 1
    assert uploads[0]["kind"] == "manual" and uploads[0]["title"].startswith("[test home]")


def test_heartbeat_build_url() -> None:
    from custom_components.calibre_system_monitor.heartbeat import build_url

    kuma = "https://kuma.example/api/push/abc123?status=up&msg=OK&ping="
    url = build_url(kuma, "down", "2 offline", 42)
    assert url.startswith("https://kuma.example/api/push/abc123?")
    assert "status=down" in url and "msg=2+offline" in url and "ping=42" in url
    pulse = build_url(PULSE, "down", "2 offline", 42, "1.17.0")
    assert pulse.startswith(PULSE + "?") and "status=down" in pulse and "msg=2+offline" in pulse
    assert "v=1.17.0" in pulse
    assert "v=" not in build_url(kuma, "up", "OK", None, "1.17.0")  # only Pulse gets the version
    other = "https://hc-ping.com/1234-5678"
    assert build_url(other, "down", "x", 5) == other


async def test_heartbeat_pushes_on_a_timer(hass: HomeAssistant, aioclient_mock, freezer: FrozenDateTimeFactory) -> None:
    kuma = "https://kuma.example/api/push/abc123"
    aioclient_mock.get(kuma, text='{"ok":true}')
    hass.states.async_set("sensor.door_battery", "5", {"device_class": "battery", "unit_of_measurement": "%"})
    await _setup(hass, scan_enabled=False, heartbeat_enabled=True, heartbeat_url=kuma + "?status=up&msg=OK&ping=",
                 heartbeat_interval=2)
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 1
    state = hass.states.get("sensor.calibre_monitor_last_heartbeat")
    assert state is not None and state.state not in ("unknown", "unavailable")
    assert state.attributes["error"] is None

    freezer.tick(timedelta(minutes=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 2
    sent = str(aioclient_mock.mock_calls[-1][1])
    assert "status=up" in sent and "ping=" in sent


async def test_heartbeat_down_and_failure(hass: HomeAssistant, aioclient_mock) -> None:
    kuma = "https://kuma.example/api/push/abc123"
    aioclient_mock.get(kuma, text='{"ok":false,"msg":"Monitor not found or not active."}')
    hass.states.async_set("sensor.door_battery", "5", {"device_class": "battery", "unit_of_measurement": "%"})
    entry = await _setup(hass, scan_enabled=False, heartbeat_enabled=True, heartbeat_url=kuma,
                         heartbeat_down_categories=["battery"])
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert coordinator.heartbeat.status()[0] == "down"
    assert "low battery" in coordinator.heartbeat.status()[1]
    assert await coordinator.heartbeat.async_push() is False
    assert "status=down" in str(aioclient_mock.mock_calls[-1][1])
    state = hass.states.get("sensor.calibre_monitor_last_heartbeat")
    assert "not found" in state.attributes["error"]


async def test_heartbeat_options_page(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get("https://kuma.example/api/push/good", text='{"ok":true}')
    aioclient_mock.get("https://kuma.example/api/push/bad", text='{"ok":false}')
    entry = await _setup(hass, scan_enabled=False)
    assert hass.states.get("sensor.calibre_monitor_last_heartbeat") is None
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "heartbeat"})
    base = {"heartbeat_enabled": True, "heartbeat_interval": 5, "heartbeat_down_categories": []}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**base, "heartbeat_url": "kuma"})
    assert result["errors"] == {"heartbeat_url": "url_required"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**base, "heartbeat_url": "https://kuma.example/api/push/bad"})
    assert result["errors"] == {"heartbeat_url": "heartbeat_failed"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**base, "heartbeat_url": "https://kuma.example/api/push/good"})
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "save"})
    await hass.async_block_till_done()
    assert entry.options["heartbeat_interval"] == 5
    assert hass.states.get("sensor.calibre_monitor_last_heartbeat") is not None


async def test_site_name_page(hass: HomeAssistant) -> None:
    entry = await _setup(hass, scan_enabled=False, instance_name="Old")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "site"})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"instance_name": " 215 Rynard Dr "})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "save"})
    assert entry.options["instance_name"] == "215 Rynard Dr"


async def test_upload_posts_gzipped_json_to_the_pulse_address(hass: HomeAssistant, aioclient_mock) -> None:
    import gzip
    import json

    from custom_components.calibre_system_monitor.report_upload import async_upload, build_envelope

    aioclient_mock.post(PULSE, text="OK (report saved)")
    envelope = build_envelope({"total_issues": 0, "counts": {}}, "daily", "[Home] report", [], "1.16.0")
    result = await async_upload(hass, PULSE + "?status=up&msg=OK", envelope)
    assert result["uploaded"] is True
    method, url, data, headers = aioclient_mock.mock_calls[-1][:4]
    assert method == "POST" and str(url) == PULSE  # heartbeat query removed
    assert headers["Content-Type"] == "application/gzip"
    sent = json.loads(gzip.decompress(data))
    assert sent["pulse_report"] == 1 and sent["kind"] == "daily" and sent["integration_version"] == "1.16.0"


async def test_upload_failure_is_silent(hass: HomeAssistant, aioclient_mock) -> None:
    from homeassistant.components import persistent_notification as pn
    from homeassistant.setup import async_setup_component

    from custom_components.calibre_system_monitor import report_upload

    assert await async_setup_component(hass, "persistent_notification", {})
    envelope = report_upload.build_envelope({"total_issues": 0}, "daily", "t", [], None)

    aioclient_mock.post(PULSE, status=404, text="Not found")
    result = await report_upload.async_upload(hass, PULSE, envelope)
    assert result == {"uploaded": False, "error": "HTTP 404: Not found"}
    assert aioclient_mock.call_count == 1  # a wrong address isn't retried

    aioclient_mock.clear_requests()
    aioclient_mock.post(PULSE, status=503, text="Temporarily unavailable")
    with patch.object(report_upload, "RETRY_DELAYS", (0, 0, 0)):
        result = await report_upload.async_upload(hass, PULSE, envelope)
    assert result["uploaded"] is False and aioclient_mock.call_count == 3

    assert (await report_upload.async_upload(hass, "", envelope))["uploaded"] is False
    assert pn._async_get_or_create_notifications(hass) == {}


async def test_failed_upload_shows_on_heartbeat_sensor(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(PULSE, text="OK")
    aioclient_mock.post(PULSE, status=404, text="Not found")
    await _setup(hass, scan_enabled=False, report_on_new=False, heartbeat_enabled=True, heartbeat_url=PULSE)
    await hass.services.async_call(DOMAIN, "send_report", blocking=True)  # does not raise
    await hass.async_block_till_done()
    attrs = hass.states.get("sensor.calibre_monitor_last_heartbeat").attributes
    assert attrs["last_report_uploaded"] is False and "404" in attrs["last_report_error"]


async def test_daily_report_is_sent_even_when_clean(hass: HomeAssistant, uploads) -> None:
    entry = await _setup(hass, scan_enabled=False, report_on_new=False, report_skip_if_clean=True)
    assert "report_skip_if_clean" not in entry.options  # old option removed
    await entry.runtime_data.async_send_report(scheduled=True)  # what the daily timer calls
    await hass.async_block_till_done()
    assert [u["kind"] for u in uploads] == ["daily"]
    assert uploads[0]["report"]["total_issues"] == 0
    assert uploads[0]["integration_version"] == entry.runtime_data.version
