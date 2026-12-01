"""Config flow for the Claude Code Agent conversation integration."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_USER,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_LLM_HASS_API, CONF_MODEL, CONF_PROMPT
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.hassio import HassioServiceInfo
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TemplateSelector,
)

from . import sanitize_mcp_servers
from .client import PromptApiAuthError, PromptApiClient, PromptApiError
from .const import (
    CONF_BASE_URL,
    CONF_EFFORT,
    CONF_MCP_SERVERS,
    CONF_NAME,
    CONF_TOKEN,
    CONF_WEB_ACCESS,
    DOMAIN,
    EFFORT_LEVELS,
    LOGGER,
    MODELS,
    RECOMMENDED_CONVERSATION_OPTIONS,
    RECOMMENDED_MODEL,
)

# Written by the add-on's 30-deploy-integration.sh, beside this package. The
# add-on knows its own Supervisor hostname; an integration inside HA Core
# cannot guess it, because it is prefixed with the repository hash.
DISCOVERY_FILE = Path(__file__).parent / ".addon.json"


def _read_addon_discovery() -> dict[str, str]:
    """Return connection details the add-on left for us, or an empty dict."""
    try:
        raw = json.loads(DISCOVERY_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {
        CONF_BASE_URL: str(raw.get("base_url", "")),
        CONF_TOKEN: str(raw.get("token", "")),
    }


class ClaudeCodeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Connect Home Assistant to the Claude Code Agent add-on."""

    VERSION = 1

    _discovered: dict[str, str]

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Each conversation agent is a subentry of the add-on connection."""
        return {"conversation": ConversationSubentryFlowHandler}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for (or confirm) the add-on's prompt API details."""
        # One connection only. The manifest no longer says single_config_entry
        # because HA aborts every discovery flow for such an integration once
        # an entry exists — which would stop async_step_hassio from ever
        # updating the entry it exists to update. The fixed unique ID enforces
        # the same rule; the entry-count check covers an entry from 1.12.2 or
        # older that has not been set up (and so given its unique ID) yet.
        if self._async_current_entries(include_ignore=False):
            return self.async_abort(reason="single_instance_allowed")
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        errors: dict[str, str] = {}

        if user_input is not None:
            client = PromptApiClient(
                user_input[CONF_BASE_URL],
                user_input[CONF_TOKEN],
                async_get_clientsession(self.hass),
            )
            try:
                await client.async_health()
            except PromptApiAuthError:
                errors["base"] = "invalid_auth"
            except PromptApiError:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                LOGGER.exception("Unexpected error validating the prompt API")
                errors["base"] = "unknown"
            else:
                return self.async_create_entry(
                    title="Claude Code Agent", data=user_input
                )

        discovered = await self.hass.async_add_executor_job(_read_addon_discovery)
        suggested = {**discovered, **(user_input or {})}

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_BASE_URL,
                        description={
                            "suggested_value": suggested.get(CONF_BASE_URL, "")
                        },
                    ): str,
                    vol.Required(
                        CONF_TOKEN,
                        description={"suggested_value": suggested.get(CONF_TOKEN, "")},
                    ): str,
                }
            ),
            errors=errors,
        )

    async def async_step_hassio(
        self, discovery_info: HassioServiceInfo
    ) -> ConfigFlowResult:
        """Follow the add-on's own announcement, sent by Supervisor.

        The add-on posts `{host, port, token}` on every start. Its hostname
        depends on how it was installed and its token on its own /data, so this
        is what keeps an existing entry pointed at the add-on that is actually
        running. An existing entry is updated (and reloaded only if something
        changed) without asking anyone; a fresh install gets a confirm card.

        The unique ID is the domain, never `discovery_info.uuid`: when a
        discovery message goes away (the add-on is uninstalled), Core deletes
        any hassio-sourced entry whose unique ID equals that message's UUID —
        and with it every agent the user configured.
        """
        config = discovery_info.config
        host = config.get("host")
        port = config.get("port")
        token = config.get("token")
        if not (isinstance(host, str) and host and isinstance(token, str) and token):
            return self.async_abort(reason="invalid_discovery_info")
        if not isinstance(port, int):
            return self.async_abort(reason="invalid_discovery_info")

        self._discovered = {CONF_BASE_URL: f"http://{host}:{port}", CONF_TOKEN: token}

        # An entry from 1.12.2 or older that has never been set up since (it
        # is disabled, say) still has no unique ID, so nothing below would
        # match it and confirming would create a second connection. Claim it.
        for entry in self._async_current_entries(include_ignore=False):
            if entry.unique_id is None:
                self.hass.config_entries.async_update_entry(entry, unique_id=DOMAIN)

        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured(updates=self._discovered)
        return await self.async_step_hassio_confirm()

    async def async_step_hassio_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm connecting to the add-on Supervisor discovered."""
        errors: dict[str, str] = {}
        if user_input is not None:
            client = PromptApiClient(
                self._discovered[CONF_BASE_URL],
                self._discovered[CONF_TOKEN],
                async_get_clientsession(self.hass),
            )
            try:
                await client.async_health()
            except PromptApiAuthError:
                errors["base"] = "invalid_auth"
            except PromptApiError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(
                    title="Claude Code Agent", data=self._discovered
                )

        self._set_confirm_only()
        return self.async_show_form(step_id="hassio_confirm", errors=errors)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauth when the stored token stops working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a fresh token, pre-filled from the add-on if it left one."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            client = PromptApiClient(
                entry.data[CONF_BASE_URL],
                user_input[CONF_TOKEN],
                async_get_clientsession(self.hass),
            )
            try:
                await client.async_health()
            except PromptApiAuthError:
                errors["base"] = "invalid_auth"
            except PromptApiError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_TOKEN: user_input[CONF_TOKEN]}
                )

        discovered = await self.hass.async_add_executor_job(_read_addon_discovery)

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_TOKEN,
                        description={
                            "suggested_value": discovered.get(CONF_TOKEN, "")
                        },
                    ): str
                }
            ),
            errors=errors,
        )


class ConversationSubentryFlowHandler(ConfigSubentryFlow):
    """Create or reconfigure one Claude conversation agent."""

    def __init__(self) -> None:
        """Start with no options loaded."""
        self.options: dict[str, Any] = {}

    @property
    def _is_new(self) -> bool:
        """Return True when creating rather than reconfiguring."""
        return self.source == SOURCE_USER

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Create a new agent."""
        self.options = dict(RECOMMENDED_CONVERSATION_OPTIONS)
        return await self.async_step_init(user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Reconfigure an existing agent."""
        self.options = dict(self._get_reconfigure_subentry().data)
        return await self.async_step_init(user_input)

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Collect the agent's name, model and system prompt."""
        if user_input is not None:
            data = {
                **user_input,
                CONF_LLM_HASS_API: RECOMMENDED_CONVERSATION_OPTIONS[CONF_LLM_HASS_API],
            }
            if self._is_new:
                return self.async_create_entry(title=user_input[CONF_NAME], data=data)
            return self.async_update_and_abort(
                self._get_entry(),
                self._get_reconfigure_subentry(),
                title=user_input[CONF_NAME],
                data=data,
            )

        schema: dict[Any, Any] = {
            vol.Required(
                CONF_NAME,
                description={"suggested_value": self.options.get(CONF_NAME, "Claude")},
            ): str,
            vol.Required(
                CONF_MODEL,
                default=self.options.get(CONF_MODEL, RECOMMENDED_MODEL),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=MODELS,
                    mode=SelectSelectorMode.DROPDOWN,
                    custom_value=True,
                )
            ),
            vol.Optional(
                CONF_EFFORT,
                description={"suggested_value": self.options.get(CONF_EFFORT)},
            ): SelectSelector(
                SelectSelectorConfig(
                    options=EFFORT_LEVELS,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                CONF_PROMPT,
                description={
                    "suggested_value": self.options.get(
                        CONF_PROMPT, RECOMMENDED_CONVERSATION_OPTIONS[CONF_PROMPT]
                    )
                },
            ): TemplateSelector(),
            vol.Required(
                CONF_WEB_ACCESS,
                default=self.options.get(CONF_WEB_ACCESS, False),
            ): bool,
        }

        # The entry is loaded whenever a subentry flow can run, but read
        # defensively: an unloaded entry has no runtime_data at all.
        runtime = getattr(self._get_entry(), "runtime_data", None)
        available = list(runtime.mcp_servers) if runtime else []
        if runtime is not None:
            # `runtime.mcp_servers` is only ever refreshed by a full entry
            # reload (restarting the HA integration, not the add-on), so a
            # server added in the terminal since setup would otherwise never
            # appear here no matter how many times the user reopens this
            # form. Re-fetch live and prefer that; fall back to the cached
            # value when the add-on is unreachable so the form still renders
            # and the user can still edit the agent's name or model.
            try:
                health = await runtime.client.async_health()
            except PromptApiError:
                pass
            else:
                available = sanitize_mcp_servers(health.get("mcp_servers"))
        stored = sanitize_mcp_servers(self.options.get(CONF_MCP_SERVERS))
        # A stored name the add-on no longer reports still has to appear, or
        # the selector rejects the saved value and the user can never clear
        # it. Union, not just what the add-on currently has.
        choices = sorted(set(available) | set(stored))
        if choices:
            schema[vol.Optional(CONF_MCP_SERVERS, default=stored)] = SelectSelector(
                SelectSelectorConfig(
                    options=choices,
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                )
            )

        return self.async_show_form(step_id="init", data_schema=vol.Schema(schema))
