"""Config flow for miniEMS integration."""
from __future__ import annotations

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.data_entry_flow import FlowResult

from . import (
    CONF_BASE_URL,
    CONF_GENERATE_DASHBOARD,
    CONF_POLL_INTERVAL,
    DEFAULT_BASE_URL,
    DEFAULT_GENERATE_DASHBOARD,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
)
from .coordinator import REQUEST_TIMEOUT


def _url_schema(default: str) -> vol.Schema:
    return vol.Schema({vol.Required(CONF_BASE_URL, default=default): str})


async def _test_connection(hass, base_url: str) -> bool:
    """Return True if GET /api/status responds with HTTP 200."""
    url = f"{base_url.rstrip('/')}/api/status"
    try:
        async with async_get_clientsession(hass).get(
            url, timeout=REQUEST_TIMEOUT
        ) as resp:
            return resp.status == 200
    except (aiohttp.ClientError, TimeoutError):
        return False


async def _check_url(hass, base_url: str) -> dict[str, str]:
    """Form errors for the entered add-on URL; empty when it answers."""
    if not base_url.startswith(("http://", "https://")):
        return {CONF_BASE_URL: "invalid_url"}
    if not await _test_connection(hass, base_url):
        return {"base": "cannot_connect"}
    return {}


class MiniEMSConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle the initial config flow for miniEMS."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            base_url = user_input[CONF_BASE_URL].strip().rstrip("/")
            errors = await _check_url(self.hass, base_url)
            if not errors:
                await self.async_set_unique_id(DOMAIN)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="miniEMS",
                    data={CONF_BASE_URL: base_url},
                )

        return self.async_show_form(
            step_id="user",
            data_schema=_url_schema(DEFAULT_BASE_URL),
            errors=errors,
            description_placeholders={"default_url": DEFAULT_BASE_URL},
        )

    async def async_step_reconfigure(
        self, user_input: dict | None = None
    ) -> FlowResult:
        """Change the add-on URL; entities, options and history stay."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        base_url = entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL)

        if user_input is not None:
            base_url = user_input[CONF_BASE_URL].strip().rstrip("/")
            errors = await _check_url(self.hass, base_url)
            if not errors:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_BASE_URL: base_url}
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_url_schema(base_url),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> MiniEMSOptionsFlow:
        return MiniEMSOptionsFlow(config_entry)


class MiniEMSOptionsFlow(config_entries.OptionsFlow):
    """Handle options (poll interval) for miniEMS."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._entry = config_entry

    async def async_step_init(
        self, user_input: dict | None = None
    ) -> FlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current_poll = self._entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
        current_dashboard = self._entry.options.get(
            CONF_GENERATE_DASHBOARD, DEFAULT_GENERATE_DASHBOARD
        )
        schema = vol.Schema(
            {
                vol.Required(CONF_POLL_INTERVAL, default=current_poll): vol.All(
                    int, vol.Range(min=10, max=300)
                ),
                # A one-shot trigger, not a persistent mode switch: turning
                # this on generates the bundled dashboard once (if it hasn't
                # been already – see __init__.py's "_dashboard_generated"
                # flag) and creates a repair issue asking for a restart to
                # see it. Turning it back off does not remove an
                # already-generated dashboard.
                vol.Required(
                    CONF_GENERATE_DASHBOARD, default=current_dashboard
                ): bool,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
