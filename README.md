# Home Health

One Home Assistant integration that tells you what needs attention:

| Check | What it finds |
|---|---|
| **Unavailable entities** | Entities that are `unavailable` (or `unknown`) for longer than a debounce time. It also lists **offline devices**, where every one of the device's own entities is down, and marks orphaned entities that their integration no longer provides. |
| **Stale devices** | Devices that still show a value but have stopped reporting. It uses the device's *Last seen* sensor when one exists (Zigbee2MQTT, Z-Wave JS), and otherwise the last time any of its entities reported. Limits come from label tiers, plus a default limit for every battery-powered device. |
| **Low batteries** | Battery sensors below a threshold (default **10%**), *battery low* binary sensors, and `battery_level` attributes. Each entry shows the battery type when [Battery Notes](https://github.com/andrew-codechimp/HA-Battery-Notes) is installed. |
| **Missing references** | Entities and actions that your YAML files and dashboards refer to but that don't exist or are disabled, each with `file:line`. Automations that are turned off are skipped. |

Everything is set up in the UI, with no YAML to copy. Exclusions work by label, entity, wildcard pattern, device, area or integration, and each check also has its own exclusion lists.

It brings together ideas from [Unavailable Entities Sensor](https://github.com/jazzyisj/unavailable-entities-sensor), [Entity Sentinel](https://github.com/TheThinkingHome/Automations) and [Watchman](https://github.com/dummylabs/thewatchman). It is a new implementation and shares no code with them.

## Install

**Marketplace / HACS (custom repository):** add this repository as an *Integration* custom repository, download **Home Health**, then restart Home Assistant.

**Manual:** copy `custom_components/home_health` into `/config/custom_components/`, then restart.

Then go to **Settings → Devices & services → Add integration → Home Health**. To adjust any check later, open the integration and choose **Configure**.

## Entities

| Entity | State | Attributes |
|---|---|---|
| `sensor.home_health_unavailable_entities` | count | `entities`, `offline_devices`, `offline_device_count` |
| `sensor.home_health_stale_devices` | count | `devices` (with `hours`, `threshold_hours`, `last_seen`, `source`, `tier`) |
| `sensor.home_health_low_batteries` | count | `batteries` (lowest first), `threshold`, `lowest` |
| `sensor.home_health_missing_references` | count | `entities`, `actions`, `last_scan`, `files_scanned` |
| `sensor.home_health_total_issues` | count | count per category |
| `binary_sensor.home_health_problem` | on if anything is wrong | |
| `button.home_health_scan_now` | runs every check, including the config scan | |

Attribute lists hold at most 100 items and are not stored in the recorder database. For the full list, use the `home_health.report` action.

## Actions

- `home_health.scan`: runs every check now.
- `home_health.report`: runs every check and **returns** the full report. Options:
  - `create_file: true` writes `/config/home_health_report.txt`.
  - `notify_action: notify.mobile_app_x` sends the report as a notification, split into chunks.

## Event

`home_health_new_issue` fires each time a new issue appears. It does not fire for issues that were already there at startup. The event data has `category` (`unavailable`, `stale`, `battery`, `missing_entity`, `missing_action`), `id`, and the issue's details.

```yaml
triggers:
  - trigger: event
    event_type: home_health_new_issue
    event_data:
      category: battery
actions:
  - action: notify.mobile_app_my_phone
    data:
      title: Low battery
      message: "{{ trigger.event.data.name }} is at {{ trigger.event.data.level }}%"
```

## Dashboard card

```yaml
type: markdown
content: >
  {% for b in state_attr('sensor.home_health_low_batteries', 'batteries') or [] %}
  - **{{ b.name }}**: {{ b.level if b.level is not none else 'LOW' }}{{ '%' if b.level is not none }}
  {%- if b.battery_type %} ({{ b.battery_type }}){% endif %}
  {% endfor %}
```

## Stale-device tiers

1. Create labels such as `Health: lively`, `Health: quiet` and `Health: sleepy`.
2. Put a label on each device, or on one of its entities.
3. In **Configure → Stale devices**, assign each label to a tier and set its limit (defaults: 8 h, 24 h, 72 h).

A device without a tier label but with a battery sensor uses the battery-device limit (default 48 h; set 0 to turn it off). Without a *Last seen* sensor, a device's age restarts at each Home Assistant restart. This can hide a stale device for a while, but it never raises a false alarm.

## Notes and limits

- The config scan matches text line by line. It does not fully parse your config, so a reference built inside a template at runtime is not seen, and an unusual layout can cause a false alarm. To silence one, use an exclude pattern or an ignored file. It reads `.storage/lovelace*` and never changes anything.
- Buttons, scenes, events and other stateless entities are never reported as `unknown`.
- Home Health ignores its own entities.
