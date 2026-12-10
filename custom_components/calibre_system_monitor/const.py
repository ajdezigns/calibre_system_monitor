"""Constants for Calibre Intelligent Living - System Monitor."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "calibre_system_monitor"
NAME: Final = "Calibre Intelligent Living - System Monitor"

EVENT_NEW_ISSUE: Final = f"{DOMAIN}_new_issue"

SERVICE_SCAN: Final = "scan"
SERVICE_REPORT: Final = "report"
SERVICE_SEND_REPORT: Final = "send_report"

# Categories of issues
CAT_UNAVAILABLE: Final = "unavailable"
CAT_OFFLINE_DEVICE: Final = "offline_device"
CAT_STALE: Final = "stale"
CAT_BATTERY: Final = "battery"
CAT_MISSING_ENTITY: Final = "missing_entity"
CAT_MISSING_ACTION: Final = "missing_action"

# ---- General options ----
CONF_IGNORE_LABELS: Final = "ignore_labels"
CONF_EXCLUDE_ENTITIES: Final = "exclude_entities"
CONF_EXCLUDE_PATTERNS: Final = "exclude_patterns"
CONF_EXCLUDE_DEVICES: Final = "exclude_devices"
CONF_EXCLUDE_AREAS: Final = "exclude_areas"
CONF_EXCLUDE_INTEGRATIONS: Final = "exclude_integrations"
CONF_STARTUP_DELAY: Final = "startup_delay"
CONF_UPDATE_INTERVAL: Final = "update_interval"

# ---- Opt-in integrations (e.g. MQTT) ----
# Entities and devices from these integrations are only checked when they are
# on the include lists, or (optionally) appear on a dashboard.
CONF_OPTIN_INTEGRATIONS: Final = "optin_integrations"
CONF_OPTIN_DEVICES: Final = "optin_include_devices"
CONF_OPTIN_ENTITIES: Final = "optin_include_entities"
CONF_OPTIN_DASHBOARDS: Final = "optin_dashboard_auto"

# ---- Unavailable check ----
CONF_UNAVAILABLE_ENABLED: Final = "unavailable_enabled"
CONF_INCLUDE_UNKNOWN: Final = "include_unknown"
CONF_UNAVAILABLE_DEBOUNCE: Final = "unavailable_debounce"
CONF_IGNORE_DOMAINS: Final = "ignore_domains"
CONF_UNAVAILABLE_EXCLUDE_ENTITIES: Final = "unavailable_exclude_entities"
CONF_INCLUDE_DIAGNOSTIC: Final = "include_diagnostic"
CONF_STARTUP_GRACE: Final = "unavailable_startup_grace"
CONF_UNAVAILABLE_EXCLUDE_INTEGRATIONS: Final = "unavailable_exclude_integrations"
CONF_IGNORE_NETWORK_CLIENTS: Final = "unavailable_ignore_network_clients"
# Integrations whose client devices come and go all the time (phones, laptops, WLANs).
NETWORK_INTEGRATIONS: Final = frozenset({"unifi", "unifi_insights"})
NETWORK_CLIENT_MODELS: Final = frozenset({"UniFi WLAN", "Network Client"})
NETWORK_CLIENT_SUFFIXES: Final = ("_reconnect", "_allow")
MAX_FOLDED_ENTITIES: Final = 20
CONF_UNKNOWN_IGNORE_DOMAINS: Final = "unknown_ignore_domains"
CONF_UNKNOWN_IGNORE_INTEGRATIONS: Final = "unknown_ignore_integrations"

# ---- Stale (frozen) device check ----
CONF_STALE_ENABLED: Final = "stale_enabled"
CONF_STALE_BATTERY_HOURS: Final = "stale_battery_hours"
CONF_STALE_EXCLUDE_DEVICES: Final = "stale_exclude_devices"
CONF_TIER_LABELS: Final = "tier{}_labels"
CONF_TIER_HOURS: Final = "tier{}_hours"
TIER_COUNT: Final = 3
DEFAULT_TIER_HOURS: Final = (8, 24, 72)

# ---- Battery check ----
CONF_BATTERY_ENABLED: Final = "battery_enabled"
CONF_BATTERY_THRESHOLD: Final = "battery_threshold"
CONF_BATTERY_INCLUDE_BINARY: Final = "battery_include_binary"
CONF_BATTERY_INCLUDE_ATTRIBUTE: Final = "battery_include_attribute"
CONF_BATTERY_EXCLUDE_ENTITIES: Final = "battery_exclude_entities"
CONF_BATTERY_EXCLUDE_DEVICES: Final = "battery_exclude_devices"

# ---- Config reference scan ----
CONF_SCAN_ENABLED: Final = "scan_enabled"
CONF_SCAN_INTERVAL_HOURS: Final = "scan_interval_hours"
CONF_SCAN_DASHBOARDS: Final = "scan_dashboards"
CONF_SCAN_IGNORED_FILES: Final = "scan_ignored_files"
CONF_SCAN_SKIP_DISABLED_AUTOMATIONS: Final = "scan_skip_disabled_automations"

DEFAULT_SCAN_IGNORED_FILES: Final = [
    "secrets.yaml",
    "blueprints/*",
    "esphome/*",
    "custom_components/*",
    "www/*",
]

# ---- Scheduled report ----
CONF_REPORT_ACTION: Final = "report_notify_action"
CONF_REPORT_TITLE: Final = "report_title"
CONF_INSTANCE_NAME: Final = "instance_name"
CONF_REPORT_DAILY: Final = "report_daily"
CONF_REPORT_TIME: Final = "report_time"
CONF_REPORT_SKIP_CLEAN: Final = "report_skip_if_clean"
CONF_REPORT_ON_NEW: Final = "report_on_new"
CONF_REPORT_NEW_CATEGORIES: Final = "report_new_categories"
CONF_REPORT_MIN_GAP: Final = "report_min_gap_hours"
CONF_REPORT_HTML: Final = "report_html"
CONF_REPORT_INCLUDE_UNAVAILABLE: Final = "report_include_unavailable"
CONF_REPORT_SYSTEM_INFO: Final = "report_system_info"
CONF_REPORT_WAN_IP: Final = "report_wan_ip"

CONF_HEARTBEAT_ENABLED: Final = "heartbeat_enabled"
CONF_HEARTBEAT_URL: Final = "heartbeat_url"
CONF_HEARTBEAT_INTERVAL: Final = "heartbeat_interval"
CONF_HEARTBEAT_DOWN_CATEGORIES: Final = "heartbeat_down_categories"

# System diagnostics thresholds (amber / red)
SYSTEM_THRESHOLDS: Final = {
    "sys_disk_warn": 80,  # % used
    "sys_disk_bad": 90,
    "sys_disk_free_min_gb": 5,  # red below this much free space
    "sys_ram_warn": 85,  # % used
    "sys_ram_bad": 95,
    "sys_swap_warn": 50,  # % used
    "sys_load_warn": 1.0,  # 15-min load per CPU core
    "sys_load_bad": 2.0,
    "sys_temp_warn": 75,  # deg C
    "sys_temp_bad": 85,
    "sys_db_warn_gb": 5,
    "sys_backup_warn_days": 2,
    "sys_backup_bad_days": 7,
}
# Built-in e-mail (SMTP), e.g. Brevo: smtp-relay.brevo.com:587 with STARTTLS.
REPORT_ACTION_EMAIL: Final = "email"
CONF_SMTP_HOST: Final = "smtp_host"
CONF_SMTP_PORT: Final = "smtp_port"
CONF_SMTP_ENCRYPTION: Final = "smtp_encryption"
CONF_SMTP_USERNAME: Final = "smtp_username"
CONF_SMTP_PASSWORD: Final = "smtp_password"
CONF_SMTP_SENDER: Final = "smtp_sender"
CONF_SMTP_SENDER_NAME: Final = "smtp_sender_name"
CONF_SMTP_RECIPIENTS: Final = "smtp_recipients"
SMTP_ENCRYPTIONS: Final = ("starttls", "tls", "none")

REPORT_CATEGORIES: Final = (
    "offline_device", "battery", "stale", "missing_entity", "missing_action", "unavailable",
)

# Domains whose "unknown" state is normal (they are stateless until used).
STATELESS_DOMAINS: Final = frozenset(
    {
        "ai_task",
        "assist_satellite",
        "button",
        "conversation",
        "event",
        "image",
        "input_button",
        "notify",
        "scene",
        "stt",
        "tts",
        "wake_word",
    }
)

DEFAULT_OPTIONS: Final[dict] = {
    # general
    CONF_IGNORE_LABELS: [],
    CONF_EXCLUDE_ENTITIES: [],
    CONF_EXCLUDE_PATTERNS: [],
    CONF_EXCLUDE_DEVICES: [],
    CONF_EXCLUDE_AREAS: [],
    CONF_EXCLUDE_INTEGRATIONS: [],
    CONF_STARTUP_DELAY: 120,
    CONF_UPDATE_INTERVAL: 60,
    # opt-in integrations
    CONF_OPTIN_INTEGRATIONS: ["mqtt"],
    CONF_OPTIN_DEVICES: [],
    CONF_OPTIN_ENTITIES: [],
    CONF_OPTIN_DASHBOARDS: True,
    # unavailable
    CONF_UNAVAILABLE_ENABLED: True,
    CONF_INCLUDE_UNKNOWN: True,
    CONF_UNAVAILABLE_DEBOUNCE: 3,
    CONF_IGNORE_DOMAINS: [],
    CONF_UNAVAILABLE_EXCLUDE_ENTITIES: [],
    CONF_INCLUDE_DIAGNOSTIC: True,
    CONF_STARTUP_GRACE: 15,
    CONF_UNAVAILABLE_EXCLUDE_INTEGRATIONS: ["music_assistant", "battery_notes"],
    CONF_IGNORE_NETWORK_CLIENTS: True,
    CONF_UNKNOWN_IGNORE_DOMAINS: ["update"],
    CONF_UNKNOWN_IGNORE_INTEGRATIONS: ["environment_canada"],
    # stale
    CONF_STALE_ENABLED: True,
    CONF_STALE_BATTERY_HOURS: 48,
    CONF_STALE_EXCLUDE_DEVICES: [],
    **{CONF_TIER_LABELS.format(i + 1): [] for i in range(TIER_COUNT)},
    **{CONF_TIER_HOURS.format(i + 1): DEFAULT_TIER_HOURS[i] for i in range(TIER_COUNT)},
    # battery
    CONF_BATTERY_ENABLED: True,
    CONF_BATTERY_THRESHOLD: 10,
    CONF_BATTERY_INCLUDE_BINARY: True,
    CONF_BATTERY_INCLUDE_ATTRIBUTE: True,
    CONF_BATTERY_EXCLUDE_ENTITIES: [],
    CONF_BATTERY_EXCLUDE_DEVICES: [],
    # config scan
    CONF_SCAN_ENABLED: True,
    CONF_SCAN_INTERVAL_HOURS: 6,
    CONF_SCAN_DASHBOARDS: True,
    CONF_SCAN_IGNORED_FILES: DEFAULT_SCAN_IGNORED_FILES,
    CONF_SCAN_SKIP_DISABLED_AUTOMATIONS: True,
    # scheduled report
    CONF_REPORT_ACTION: "notify.persistent_notification",
    CONF_REPORT_TITLE: NAME + " report",
    CONF_INSTANCE_NAME: "",  # empty: use the home name from Settings → System → General
    CONF_REPORT_DAILY: True,
    CONF_REPORT_TIME: "08:00:00",
    CONF_REPORT_SKIP_CLEAN: True,
    CONF_REPORT_ON_NEW: True,
    CONF_REPORT_NEW_CATEGORIES: ["offline_device", "battery", "stale", "missing_entity", "missing_action"],
    CONF_REPORT_MIN_GAP: 6,
    CONF_REPORT_HTML: True,
    CONF_REPORT_INCLUDE_UNAVAILABLE: True,
    CONF_REPORT_SYSTEM_INFO: True,
    CONF_REPORT_WAN_IP: True,
    **SYSTEM_THRESHOLDS,
    CONF_HEARTBEAT_ENABLED: False,
    CONF_HEARTBEAT_URL: "",
    CONF_HEARTBEAT_INTERVAL: 1,
    CONF_HEARTBEAT_DOWN_CATEGORIES: [],
    CONF_SMTP_HOST: "smtp-relay.brevo.com",
    CONF_SMTP_PORT: 587,
    CONF_SMTP_ENCRYPTION: "starttls",
    CONF_SMTP_USERNAME: "",
    CONF_SMTP_PASSWORD: "",
    CONF_SMTP_SENDER: "no-reply@calibreliving.ca",
    CONF_SMTP_SENDER_NAME: "Calibre System Monitor",
    CONF_SMTP_RECIPIENTS: [],
}

# Max list items kept in a sensor's attributes (the full list is in the report).
MAX_ATTR_ITEMS: Final = 100
