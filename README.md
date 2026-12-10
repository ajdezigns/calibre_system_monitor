# Calibre Intelligent Living - System Monitor

One Home Assistant integration that tells you what needs attention:

| Check | What it finds |
|---|---|
| **Unavailable entities** | Entities that are `unavailable` (or `unknown`) for longer than a debounce time. When every one of a device's own entities is down, the device is reported once as an **offline device** (its entities are folded into it, not counted separately). Orphaned entities that their integration no longer provides are marked. Music Assistant and Battery Notes entities, and UniFi network clients (phones, laptops, Wi-Fi networks), are ignored by default for this check only; UniFi switches, access points and gateways are still checked. |
| **Stale devices** | Devices that still show a value but have stopped reporting. It uses the device's *Last seen* sensor when one exists (Zigbee2MQTT, Z-Wave JS), and otherwise the last time any of its entities reported. Limits come from label tiers, plus a default limit for every battery-powered device. |
| **Low batteries** | One battery per device, below a threshold (default **10%**). When [Battery Notes](https://github.com/andrew-codechimp/HA-Battery-Notes) has a battery for the device, that one is used; otherwise the device's own battery sensor, *battery low* binary sensor or `battery_level` attribute. Each entry shows the battery type. |
| **Missing references** | Entities and actions that your YAML files and dashboards refer to but that don't exist or are disabled, each with `file:line`. Automations that are turned off are skipped. |

Everything is set up in the UI, with no YAML to copy. Exclusions work by label, entity, wildcard pattern, device, area or integration, and each check also has its own exclusion lists.

It brings together ideas from [Unavailable Entities Sensor](https://github.com/jazzyisj/unavailable-entities-sensor), [Entity Sentinel](https://github.com/TheThinkingHome/Automations) and [Watchman](https://github.com/dummylabs/thewatchman). It is a new implementation and shares no code with them.

## Install

**Marketplace / HACS (custom repository):** add this repository as an *Integration* custom repository, download **Calibre Intelligent Living - System Monitor**, then restart Home Assistant.

**Manual:** copy `custom_components/calibre_system_monitor` into `/config/custom_components/`, then restart.

Then go to **Settings → Devices & services → Add integration → Calibre Intelligent Living - System Monitor**. Setup asks two things:

1. **Site name** (e.g. *Calibre Office*, defaults to the home name) and the low-battery threshold (default 10 %; change it any time later with the *Low battery threshold* control on the System Monitor device).
2. **Report e-mail**: the Brevo SMTP login, SMTP key and the addresses to send to. The server defaults to Brevo and the sender to `no-reply@calibreliving.ca`. The login is tested before the integration is created. Leave the username empty to skip e-mail; reports then go to Home Assistant notifications until you add it under **Configure → E-mail server**.

Everything lives in the integration's options, so a deploy is just *install, add integration, fill in the two screens*: no YAML. To adjust any check later, open the integration and choose **Configure**.

## Opt-in integrations (MQTT)

Some integrations discover many devices you don't own: MQTT with rtl_433 picks up neighbours' weather sensors, for example. Integrations on the **opt-in list** (default: `mqtt`) are ignored by every check, except:

- devices and entities you add to the include lists, and
- any device with an entity shown on a dashboard (on by default).

Dashboards are re-read with the configuration scan (default every 6 h) and whenever you press **Scan now**. Set it in **Configure → Opt-in integrations**.

## Entities

| Entity | State | Attributes |
|---|---|---|
| `sensor.calibre_monitor_unavailable_entities` | count | `entities`, `offline_device_count` |
| `sensor.calibre_monitor_offline_devices` | count | `devices` (each with `entities`, `entity_ids`, `integration`, `since`) |
| `sensor.calibre_monitor_stale_devices` | count | `devices` (with `hours`, `threshold_hours`, `last_seen`, `source`, `tier`) |
| `sensor.calibre_monitor_low_batteries` | count | `batteries` (lowest first), `threshold`, `lowest` |
| `sensor.calibre_monitor_missing_references` | count | `entities`, `actions`, `last_scan`, `files_scanned` |
| `sensor.calibre_monitor_total_issues` | count | count per category |
| `binary_sensor.calibre_monitor_problem` | on if anything is wrong | |
| `button.calibre_monitor_scan_now` | runs every check, including the config scan | |
| `button.calibre_monitor_send_report_now` | sends the full report now, the same way as the daily one | |
| `number.calibre_monitor_battery_threshold` | low-battery threshold in % (default 10) | change it any time; batteries are re-checked right away |

Attribute lists hold at most 100 items and are not stored in the recorder database. For the full list, use the `calibre_system_monitor.report` action.

## Actions

- `calibre_system_monitor.scan`: runs every check now.
- `calibre_system_monitor.report`: runs every check and **returns** the full report. Options:
  - `create_file: true` writes `/config/calibre_system_monitor_report.txt`.
  - `notify_action: notify.mobile_app_x` sends the report as a notification, split into chunks.

## Report e-mail (daily or as needed)

Under **Configure → Report e-mail**:

- **Send with**: any notify action. For e-mail, add an e-mail notifier first, then pick its `notify.<name>` action here. Google Mail (Settings → Devices & services → Add integration → Google Mail) and SMTP both work; the right HTML format is chosen automatically. Until then the report goes to Home Assistant's notifications.
- **Daily report** at a set time, skipped when there are no issues (optional).
- **As needed**: a report is sent when new issues appear (offline devices, low batteries, stale devices and missing references by default). Each issue is reported once, and again only if it clears and comes back. New issues found within the minimum gap (default 6 h) wait and go out together.
- E-mail notifiers get a formatted HTML report with a plain-text copy; turn **Formatted (HTML) e-mail** off for push notifications, which then get a short summary.

### Built-in e-mail (Brevo or any SMTP server)

No e-mail integration is needed: pick **E-mail (built-in sender)** under *Send with*, then fill in **Configure → E-mail server**. For a free [Brevo](https://www.brevo.com) account:

| Field | Value |
|---|---|
| Server | `smtp-relay.brevo.com` |
| Port / Encryption | `587` / STARTTLS |
| Username | the SMTP login from Brevo → SMTP & API → SMTP |
| Password | an SMTP key generated on the same page |
| From address | an address verified in Brevo (Senders, domains & dedicated IPs) |
| Send to | one or more addresses |

Every report names the Home Assistant it came from (subject `[Name] …` and the report header, with a link to open it). The name is the home name from Settings → System → General unless you set **Name of this Home Assistant** under Report e-mail.

Open items from *Settings → Repairs* (not the ones you ignored) are listed in a **Repairs** section, worst first, just above the System section.

Each report ends with a **System** section about the machine that sent it: Home Assistant and OS version, machine and board, local and WAN IP, RAM and swap use, free disk space, database size, CPU load and temperature, machine and Home Assistant uptime, updates waiting, last backup, and entity / integration counts. The WAN IP is looked up from api.ipify.org (ifconfig.me as fallback); both the section and the lookup can be turned off under *System diagnostics*.

Values that need attention are marked amber (▲) or red (●), and listed together near the top of the report as *System needs attention*. Every limit can be changed under **Configure → System diagnostics**; the defaults are: disk over 80 % / 90 % used or under 5 GB free, RAM over 85 % / 95 %, swap over 50 %, 15-minute CPU load per core over 1 / 2, CPU over 75 / 85 °C, a database over 5 GB or over half the free disk, log errors since start, an unhealthy or unsupported Supervisor, no backup or the last one older than 2 / 7 days, and a WAN IP that could not be looked up.

The report e-mail uses the Calibre Intelligent Living look (navy header with the logo embedded in the message, Cinzel/Montserrat type, gold accents).

A report sent in the first minutes after a restart (while *Ignore unavailable during startup* is in effect) carries a note saying when Home Assistant restarted and when offline and unavailable counting resumes, since those counts are held back until then. A full report then follows on its own a minute after counting resumes (title ending *(full, after restart)*), sent the same way; several early reports share one follow-up.

Until the login and key are filled in, reports go to Home Assistant's notifications with a note saying why.

`calibre_system_monitor.send_report` sends it right away (optionally with another `notify_action`).

## Heartbeat (Uptime Kuma and other monitors)

Configure → **Heartbeat** calls a monitoring URL every few minutes, so an outside service alerts you
when this Home Assistant, its machine or its internet connection stops.

**Uptime Kuma:** Add New Monitor → type **Push** → copy the Push URL
(`https://your-kuma/api/push/<token>?status=up&msg=OK&ping=`) → paste it under Configure → Heartbeat →
turn on **Send a heartbeat** and pick an interval. In Kuma set the monitor's heartbeat interval a bit
longer than this one (for example 1 min here, 2 min in Kuma, or Kuma retries above 0).
The URL is tested when you save it; a wrong token is refused.

For a Kuma push URL the integration fills in `status`, `msg` (a short summary such as `OK, 12 issue(s)`)
and `ping` (how long the previous call took). Under **Report as down when there are** you can pick
issue categories (for example Offline devices): while there are any, Kuma shows the monitor as down
with the reason. Leave it empty to report up for as long as Home Assistant runs.
Any other URL (Healthchecks.io, Better Stack, cron monitors) is called as it is with a GET.

While enabled, `sensor.calibre_monitor_last_heartbeat` shows when the monitor last answered, with
`last_attempt`, `status_sent`, `message_sent` and `error` attributes. A failing call is logged once and
again when it works.

## Event

`calibre_system_monitor_new_issue` fires each time a new issue appears. It does not fire for issues that were already there at startup. The event data has `category` (`unavailable`, `stale`, `battery`, `missing_entity`, `missing_action`), `id`, and the issue's details.

```yaml
triggers:
  - trigger: event
    event_type: calibre_system_monitor_new_issue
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
  {% for b in state_attr('sensor.calibre_monitor_low_batteries', 'batteries') or [] %}
  - **{{ b.name }}**: {{ b.level if b.level is not none else 'LOW' }}{{ '%' if b.level is not none }}
  {%- if b.battery_type %} ({{ b.battery_type }}){% endif %}
  {% endfor %}
```

## Stale-device tiers

1. Create labels such as `Monitor: lively`, `Monitor: quiet` and `Monitor: sleepy`.
2. Put a label on each device, or on one of its entities.
3. In **Configure → Stale devices**, assign each label to a tier and set its limit (defaults: 8 h, 24 h, 72 h).

A device without a tier label but with a battery sensor uses the battery-device limit (default 48 h; set 0 to turn it off). Without a *Last seen* sensor, a device's age restarts at each Home Assistant restart. This can hide a stale device for a while, but it never raises a false alarm.

## Notes and limits

- The config scan matches text line by line. It does not fully parse your config, so a reference built inside a template at runtime is not seen, and an unusual layout can cause a false alarm. To silence one, use an exclude pattern or an ignored file. It reads `.storage/lovelace*` and never changes anything.
- Buttons, scenes, events and other stateless entities are never reported as `unknown`.
- System Monitor ignores its own entities.
