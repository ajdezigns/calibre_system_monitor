"""Config and options flow for Calibre Intelligent Living - System Monitor."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    AreaSelector,
    AreaSelectorConfig,
    BooleanSelector,
    DeviceSelector,
    DeviceSelectorConfig,
    EntitySelector,
    EntitySelectorConfig,
    LabelSelector,
    LabelSelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
    TimeSelector,
)

from .report_mail import async_validate_email
from .const import (
    CONF_BATTERY_ENABLED,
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
    CONF_INSTANCE_NAME,
    CONF_OPTIN_DASHBOARDS,
    CONF_OPTIN_DEVICES,
    CONF_OPTIN_ENTITIES,
    CONF_OPTIN_INTEGRATIONS,
    CONF_REPORT_ACTION,
    CONF_REPORT_DAILY,
    CONF_REPORT_HTML,
    CONF_REPORT_INCLUDE_UNAVAILABLE,
    CONF_REPORT_SYSTEM_INFO,
    CONF_REPORT_WAN_IP,
    CONF_HEARTBEAT_DOWN_CATEGORIES,
    CONF_HEARTBEAT_ENABLED,
    CONF_HEARTBEAT_INTERVAL,
    CONF_HEARTBEAT_URL,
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
    CONF_SMTP_ENCRYPTION,
    CONF_SMTP_HOST,
    CONF_SMTP_PASSWORD,
    CONF_SMTP_PORT,
    CONF_SMTP_RECIPIENTS,
    CONF_SMTP_SENDER,
    CONF_SMTP_SENDER_NAME,
    CONF_SMTP_USERNAME,
    CONF_STALE_BATTERY_HOURS,
    CONF_STALE_ENABLED,
    CONF_STALE_EXCLUDE_DEVICES,
    CONF_STARTUP_DELAY,
    CONF_STARTUP_GRACE,
    CONF_TIER_HOURS,
    CONF_TIER_LABELS,
    CONF_UNAVAILABLE_DEBOUNCE,
    CONF_UNAVAILABLE_ENABLED,
    CONF_UNAVAILABLE_EXCLUDE_ENTITIES,
    CONF_UNAVAILABLE_EXCLUDE_INTEGRATIONS,
    CONF_UNKNOWN_IGNORE_DOMAINS,
    CONF_UNKNOWN_IGNORE_INTEGRATIONS,
    CONF_UPDATE_INTERVAL,
    DEFAULT_OPTIONS,
    DOMAIN,
    NAME,
    REPORT_ACTION_EMAIL,
    REPORT_CATEGORIES,
    SMTP_ENCRYPTIONS,
    TIER_COUNT,
)


def _num(lo: float, hi: float, step: float = 1, unit: str | None = None) -> NumberSelector:
    config = NumberSelectorConfig(min=lo, max=hi, step=step, mode=NumberSelectorMode.BOX)
    if unit:
        config["unit_of_measurement"] = unit
    return NumberSelector(config)


_ENTITIES = EntitySelector(EntitySelectorConfig(multiple=True))
_DEVICES = DeviceSelector(DeviceSelectorConfig(multiple=True))
_LABELS = LabelSelector(LabelSelectorConfig(multiple=True))
_TEXTS = TextSelector(TextSelectorConfig(multiple=True))
_BOOL = BooleanSelector()


def _multi_select(options: list[str]) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(options=sorted(set(options)), multiple=True, custom_value=True, sort=True)
    )


def _email_schema() -> dict:
    return {
        vol.Required(CONF_SMTP_HOST): TextSelector(),
        vol.Required(CONF_SMTP_PORT): _num(1, 65535),
        vol.Required(CONF_SMTP_ENCRYPTION): SelectSelector(
            SelectSelectorConfig(options=list(SMTP_ENCRYPTIONS), translation_key="smtp_encryption")
        ),
        vol.Optional(CONF_SMTP_USERNAME): TextSelector(),
        vol.Optional(CONF_SMTP_PASSWORD): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
        vol.Optional(CONF_SMTP_SENDER): TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL)),
        vol.Optional(CONF_SMTP_SENDER_NAME): TextSelector(),
        vol.Optional(CONF_SMTP_RECIPIENTS): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL, multiple=True)
        ),
    }


async def _email_errors(hass, values: dict[str, Any]) -> dict[str, str]:
    """Test the login when one is given; returns form errors."""
    if not values.get(CONF_SMTP_USERNAME):
        return {}
    if not values.get(CONF_SMTP_PASSWORD):
        return {CONF_SMTP_PASSWORD: "password_required"}
    if not values.get(CONF_SMTP_RECIPIENTS):
        return {CONF_SMTP_RECIPIENTS: "recipients_required"}
    if error := await async_validate_email(hass, values):
        return {"base": error}
    return {}


async def _test_heartbeat(hass, url: str) -> bool:
    """Call the URL once (status up, message "test")."""
    import asyncio

    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    from .heartbeat import build_url

    try:
        async with asyncio.timeout(15):
            resp = await async_get_clientsession(hass).get(build_url(url, "up", "Calibre System Monitor test", None))
            body = await resp.text()
    except Exception:  # noqa: BLE001
        return False
    return resp.status < 300 and '"ok":false' not in body.replace(" ", "")


class SystemMonitorConfigFlow(ConfigFlow, domain=DOMAIN):
    """Single-instance setup; everything else is in the options."""

    VERSION = 1

    def __init__(self) -> None:
        self._options: dict[str, Any] = dict(DEFAULT_OPTIONS)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Step 1: name this Home Assistant and set the battery threshold."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            self._options[CONF_INSTANCE_NAME] = str(user_input.get(CONF_INSTANCE_NAME) or "").strip()
            self._options[CONF_BATTERY_THRESHOLD] = user_input[CONF_BATTERY_THRESHOLD]
            return await self.async_step_email()
        schema = vol.Schema(
            {
                vol.Optional(CONF_INSTANCE_NAME): TextSelector(),
                vol.Required(CONF_BATTERY_THRESHOLD): _num(1, 100, unit="%"),
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                schema,
                {
                    CONF_INSTANCE_NAME: self.hass.config.location_name,
                    CONF_BATTERY_THRESHOLD: DEFAULT_OPTIONS[CONF_BATTERY_THRESHOLD],
                },
            ),
        )

    async def async_step_email(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Step 2: where the report e-mail goes (optional)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            values = {**self._options, **user_input}
            errors = await _email_errors(self.hass, values)
            if not errors:
                values[CONF_REPORT_ACTION] = (
                    REPORT_ACTION_EMAIL if values.get(CONF_SMTP_USERNAME) else DEFAULT_OPTIONS[CONF_REPORT_ACTION]
                )
                return self.async_create_entry(title=NAME, data={}, options=values)
        return self.async_show_form(
            step_id="email",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(_email_schema()), user_input or self._options
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> SystemMonitorOptionsFlow:
        return SystemMonitorOptionsFlow()


SECTION_NAMES = {
    "general": "Exclusions and timing",
    "optin": "Opt-in integrations",
    "unavailable": "Unavailable entities",
    "stale": "Stale devices",
    "battery": "Low batteries",
    "config_scan": "Configuration scan",
    "report": "Report e-mail",
    "system": "System diagnostics",
    "heartbeat": "Heartbeat",
    "site": "Site name",
    "email": "E-mail server",
}


class SystemMonitorOptionsFlow(OptionsFlowWithReload):
    """A menu with one page per check."""

    def __init__(self) -> None:
        self._options: dict[str, Any] | None = None
        self._changed: list[str] = []  # sections with unsaved changes

    @property
    def opts(self) -> dict[str, Any]:
        if self._options is None:
            self._options = {**DEFAULT_OPTIONS, **self.config_entry.options}
        return self._options

    async def async_step_init(self, user_input=None) -> ConfigFlowResult:
        pending = (
            "**Unsaved changes:** " + ", ".join(SECTION_NAMES[s] for s in self._changed) + "."
            if self._changed
            else "No unsaved changes."
        )
        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "site", "general", "optin", "unavailable", "stale", "battery", "config_scan", "report", "system",
                "email", "heartbeat", "save", "discard",
            ],
            description_placeholders={"pending": pending},
        )

    async def async_step_save(self, user_input=None) -> ConfigFlowResult:
        return self.async_create_entry(data=self.opts)

    async def async_step_discard(self, user_input=None) -> ConfigFlowResult:
        return self.async_abort(reason="discarded")

    async def _page(self, step_id: str, schema: dict, user_input) -> ConfigFlowResult:
        if user_input is not None:
            # Multi-selects left empty are omitted by the frontend: reset them.
            for key in schema:
                name = key.schema if hasattr(key, "schema") else key
                if isinstance(DEFAULT_OPTIONS.get(name), list) and name not in user_input:
                    user_input[name] = []
            if any(self.opts.get(k) != v for k, v in user_input.items()) and step_id not in self._changed:
                self._changed.append(step_id)
            self.opts.update(user_input)
            return await self.async_step_init()
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(vol.Schema(schema), self.opts),
        )

    # ---- pages ------------------------------------------------------------
    async def async_step_site(self, user_input=None) -> ConfigFlowResult:
        if user_input is not None:
            user_input[CONF_INSTANCE_NAME] = str(user_input.get(CONF_INSTANCE_NAME) or "").strip()
        return await self._page("site", {vol.Optional(CONF_INSTANCE_NAME): TextSelector()}, user_input)

    async def async_step_general(self, user_input=None) -> ConfigFlowResult:
        integrations = [
            e.platform for e in er.async_get(self.hass).entities.values()
        ]
        return await self._page(
            "general",
            {
                vol.Optional(CONF_IGNORE_LABELS): _LABELS,
                vol.Optional(CONF_EXCLUDE_ENTITIES): _ENTITIES,
                vol.Optional(CONF_EXCLUDE_PATTERNS): _TEXTS,
                vol.Optional(CONF_EXCLUDE_DEVICES): _DEVICES,
                vol.Optional(CONF_EXCLUDE_AREAS): AreaSelector(AreaSelectorConfig(multiple=True)),
                vol.Optional(CONF_EXCLUDE_INTEGRATIONS): _multi_select(integrations),
                vol.Required(CONF_STARTUP_DELAY): _num(0, 3600, unit="s"),
                vol.Required(CONF_UPDATE_INTERVAL): _num(15, 3600, unit="s"),
            },
            user_input,
        )

    async def async_step_optin(self, user_input=None) -> ConfigFlowResult:
        integrations = [e.platform for e in er.async_get(self.hass).entities.values()]
        return await self._page(
            "optin",
            {
                vol.Optional(CONF_OPTIN_INTEGRATIONS): _multi_select(integrations),
                vol.Required(CONF_OPTIN_DASHBOARDS): _BOOL,
                vol.Optional(CONF_OPTIN_DEVICES): _DEVICES,
                vol.Optional(CONF_OPTIN_ENTITIES): _ENTITIES,
            },
            user_input,
        )

    async def async_step_unavailable(self, user_input=None) -> ConfigFlowResult:
        domains = [s.domain for s in self.hass.states.async_all()]
        integrations = [e.platform for e in er.async_get(self.hass).entities.values()]
        return await self._page(
            "unavailable",
            {
                vol.Required(CONF_UNAVAILABLE_ENABLED): _BOOL,
                vol.Required(CONF_INCLUDE_UNKNOWN): _BOOL,
                vol.Required(CONF_INCLUDE_DIAGNOSTIC): _BOOL,
                vol.Required(CONF_UNAVAILABLE_DEBOUNCE): _num(0, 1440, unit="min"),
                vol.Required(CONF_STARTUP_GRACE): _num(0, 120, unit="min"),
                vol.Optional(CONF_IGNORE_DOMAINS): _multi_select(domains),
                vol.Optional(CONF_UNAVAILABLE_EXCLUDE_ENTITIES): _ENTITIES,
                vol.Optional(CONF_UNAVAILABLE_EXCLUDE_INTEGRATIONS): _multi_select(integrations),
                vol.Required(CONF_IGNORE_NETWORK_CLIENTS): _BOOL,
                vol.Optional(CONF_UNKNOWN_IGNORE_DOMAINS): _multi_select(domains),
                vol.Optional(CONF_UNKNOWN_IGNORE_INTEGRATIONS): _multi_select(integrations),
            },
            user_input,
        )

    async def async_step_stale(self, user_input=None) -> ConfigFlowResult:
        schema: dict = {
            vol.Required(CONF_STALE_ENABLED): _BOOL,
            vol.Required(CONF_STALE_BATTERY_HOURS): _num(0, 720, unit="h"),
        }
        for i in range(1, TIER_COUNT + 1):
            schema[vol.Optional(CONF_TIER_LABELS.format(i))] = _LABELS
            schema[vol.Required(CONF_TIER_HOURS.format(i))] = _num(0, 720, 0.5, "h")
        schema[vol.Optional(CONF_STALE_EXCLUDE_DEVICES)] = _DEVICES
        return await self._page("stale", schema, user_input)

    async def async_step_battery(self, user_input=None) -> ConfigFlowResult:
        return await self._page(
            "battery",
            {
                vol.Required(CONF_BATTERY_ENABLED): _BOOL,
                vol.Required(CONF_BATTERY_THRESHOLD): _num(1, 100, unit="%"),
                vol.Required(CONF_BATTERY_INCLUDE_BINARY): _BOOL,
                vol.Required(CONF_BATTERY_INCLUDE_ATTRIBUTE): _BOOL,
                vol.Optional(CONF_BATTERY_EXCLUDE_ENTITIES): _ENTITIES,
                vol.Optional(CONF_BATTERY_EXCLUDE_DEVICES): _DEVICES,
            },
            user_input,
        )

    async def async_step_config_scan(self, user_input=None) -> ConfigFlowResult:
        return await self._page(
            "config_scan",
            {
                vol.Required(CONF_SCAN_ENABLED): _BOOL,
                vol.Required(CONF_SCAN_INTERVAL_HOURS): _num(1, 168, unit="h"),
                vol.Required(CONF_SCAN_DASHBOARDS): _BOOL,
                vol.Required(CONF_SCAN_SKIP_DISABLED_AUTOMATIONS): _BOOL,
                vol.Optional(CONF_SCAN_IGNORED_FILES): _TEXTS,
            },
            user_input,
        )

    async def async_step_report(self, user_input=None) -> ConfigFlowResult:
        notify = [f"notify.{svc}" for svc in self.hass.services.async_services_for_domain("notify")]
        notify.append("persistent_notification.create")
        choices = [{"value": REPORT_ACTION_EMAIL, "label": "E-mail (built-in sender, e.g. Brevo)"}] + [
            {"value": n, "label": n} for n in sorted(set(notify))
        ]
        return await self._page(
            "report",
            {
                vol.Required(CONF_REPORT_ACTION): SelectSelector(
                    SelectSelectorConfig(options=choices, custom_value=True)
                ),
                vol.Required(CONF_REPORT_TITLE): TextSelector(),
                vol.Required(CONF_REPORT_DAILY): _BOOL,
                vol.Required(CONF_REPORT_TIME): TimeSelector(),
                vol.Required(CONF_REPORT_SKIP_CLEAN): _BOOL,
                vol.Required(CONF_REPORT_ON_NEW): _BOOL,
                vol.Optional(CONF_REPORT_NEW_CATEGORIES): SelectSelector(
                    SelectSelectorConfig(
                        options=list(REPORT_CATEGORIES), multiple=True, translation_key="report_categories"
                    )
                ),
                vol.Required(CONF_REPORT_MIN_GAP): _num(0, 168, 0.5, "h"),
                vol.Required(CONF_REPORT_HTML): _BOOL,
                vol.Required(CONF_REPORT_INCLUDE_UNAVAILABLE): _BOOL,
            },
            user_input,
        )

    async def async_step_system(self, user_input=None) -> ConfigFlowResult:
        pct = _num(1, 100, unit="%")
        schema = {
                vol.Required(CONF_REPORT_SYSTEM_INFO): _BOOL,
                vol.Required(CONF_REPORT_WAN_IP): _BOOL,
                vol.Required("sys_disk_warn"): pct,
                vol.Required("sys_disk_bad"): pct,
                vol.Required("sys_disk_free_min_gb"): _num(0, 1000, 0.5, "GB"),
                vol.Required("sys_ram_warn"): pct,
                vol.Required("sys_ram_bad"): pct,
                vol.Required("sys_swap_warn"): pct,
                vol.Required("sys_load_warn"): _num(0.1, 20, 0.1),
                vol.Required("sys_load_bad"): _num(0.1, 20, 0.1),
                vol.Required("sys_temp_warn"): _num(30, 120, unit="°C"),
                vol.Required("sys_temp_bad"): _num(30, 120, unit="°C"),
                vol.Required("sys_db_warn_gb"): _num(0.5, 500, 0.5, "GB"),
                vol.Required("sys_backup_warn_days"): _num(1, 365, unit="days"),
                vol.Required("sys_backup_bad_days"): _num(1, 365, unit="days"),
        }
        if user_input is not None:
            errors = {
                f"{name}_bad": "red_below_amber"
                for name in ("sys_disk", "sys_ram", "sys_load", "sys_temp", "sys_backup")
                if (warn := user_input.get(f"{name}_warn" if name != "sys_backup" else "sys_backup_warn_days")) is not None
                and (bad := user_input.get(f"{name}_bad" if name != "sys_backup" else "sys_backup_bad_days")) is not None
                and bad < warn
            }
            errors = {("sys_backup_bad_days" if k == "sys_backup_bad" else k): v for k, v in errors.items()}
            if errors:
                return self.async_show_form(
                    step_id="system",
                    data_schema=self.add_suggested_values_to_schema(vol.Schema(schema), {**self.opts, **user_input}),
                    errors=errors,
                )
        return await self._page("system", schema, user_input)

    async def async_step_heartbeat(self, user_input=None) -> ConfigFlowResult:
        schema = {
            vol.Required(CONF_HEARTBEAT_ENABLED): _BOOL,
            vol.Optional(CONF_HEARTBEAT_URL): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
            vol.Required(CONF_HEARTBEAT_INTERVAL): _num(1, 1440, unit="min"),
            vol.Optional(CONF_HEARTBEAT_DOWN_CATEGORIES): SelectSelector(
                SelectSelectorConfig(
                    options=list(REPORT_CATEGORIES), multiple=True, translation_key="report_categories"
                )
            ),
        }
        if user_input is not None:
            url = str(user_input.get(CONF_HEARTBEAT_URL) or "").strip()
            user_input[CONF_HEARTBEAT_URL] = url
            errors: dict[str, str] = {}
            if user_input.get(CONF_HEARTBEAT_ENABLED):
                if not url.lower().startswith(("http://", "https://")):
                    errors[CONF_HEARTBEAT_URL] = "url_required"
                elif url != self.opts.get(CONF_HEARTBEAT_URL) or not self.opts.get(CONF_HEARTBEAT_ENABLED):
                    # New or re-enabled URL: try it once so a typo shows here, not later.
                    if not await _test_heartbeat(self.hass, url):
                        errors[CONF_HEARTBEAT_URL] = "heartbeat_failed"
            if errors:
                return self.async_show_form(
                    step_id="heartbeat",
                    data_schema=self.add_suggested_values_to_schema(vol.Schema(schema), {**self.opts, **user_input}),
                    errors=errors,
                )
        return await self._page("heartbeat", schema, user_input)

    async def async_step_email(self, user_input=None) -> ConfigFlowResult:
        login_keys = (CONF_SMTP_HOST, CONF_SMTP_PORT, CONF_SMTP_ENCRYPTION, CONF_SMTP_USERNAME, CONF_SMTP_PASSWORD)
        # Only test the login when it changed, so "Back to menu" without edits is instant.
        if user_input is not None and any(user_input.get(k) != self.opts.get(k) for k in login_keys if k in user_input):
            errors = await _email_errors(self.hass, {**self.opts, **user_input})
            if errors:
                return self.async_show_form(
                    step_id="email",
                    data_schema=self.add_suggested_values_to_schema(
                        vol.Schema(_email_schema()), {**self.opts, **user_input}
                    ),
                    errors=errors,
                )
        return await self._page("email", _email_schema(), user_input)
