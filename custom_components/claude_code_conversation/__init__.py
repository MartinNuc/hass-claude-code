"""The Claude Code Agent conversation integration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.loader import async_get_integration

from .client import PromptApiAuthError, PromptApiClient, PromptApiError
from .const import CONF_BASE_URL, CONF_TOKEN, DOMAIN, LOGGER

RESTART_REQUIRED_ISSUE = "restart_required"

PLATFORMS = [Platform.CONVERSATION]


@dataclass(slots=True)
class ClaudeCodeData:
    """Runtime data shared by every agent on this connection."""

    client: PromptApiClient
    claude_version: str
    # Names the add-on composed at container start. The subentry flow offers
    # these as choices; an older add-on reports nothing, which means none.
    mcp_servers: list[str]


type ClaudeCodeConfigEntry = ConfigEntry[ClaudeCodeData]


def sanitize_mcp_servers(raw: Any) -> list[str]:
    """Return `raw` as a list of str server names, or `[]` for anything else.

    `/health`'s `mcp_servers` key comes from outside this process, so it could
    be anything: a bare string, a dict, an int. `isinstance(raw, list)` guards
    the CONTAINER, not just its elements — without it a non-list either feeds
    garbage names into the picker (iterating a string yields one-character
    names) or, for an int, raises TypeError. Shared by entry setup, the
    subentry flow's live re-fetch (config_flow.py), and the turn handler
    reading the stored selection back (entity.py) — the exact same defect was
    fixed here first and then found again in both other places.
    """
    if not isinstance(raw, list):
        return []
    return [name for name in raw if isinstance(name, str)]


async def async_setup_entry(
    hass: HomeAssistant, entry: ClaudeCodeConfigEntry
) -> bool:
    """Set up the add-on connection."""
    # Entries from 1.12.2 and older have no unique ID, so Supervisor discovery
    # (config_flow.async_step_hassio) could never match them. Done before the
    # health check so an entry stuck retrying on a dead URL is matchable too.
    if entry.unique_id is None:
        hass.config_entries.async_update_entry(entry, unique_id=DOMAIN)

    session = async_get_clientsession(hass)
    client = PromptApiClient(entry.data[CONF_BASE_URL], entry.data[CONF_TOKEN], session)

    try:
        health = await client.async_health()
    except PromptApiError as err:
        recovered = await _async_try_announced_connection(hass, entry, session)
        if recovered is None:
            if isinstance(err, PromptApiAuthError):
                raise ConfigEntryAuthFailed(str(err)) from err
            raise ConfigEntryNotReady(str(err)) from err
        client, health = recovered

    entry.runtime_data = ClaudeCodeData(
        client=client,
        claude_version=health.get("claude_version", "unknown"),
        mcp_servers=sanitize_mcp_servers(health.get("mcp_servers")),
    )

    await _async_check_restart_required(hass, health)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_try_announced_connection(
    hass: HomeAssistant,
    entry: ClaudeCodeConfigEntry,
    session: aiohttp.ClientSession,
) -> tuple[PromptApiClient, dict[str, Any]] | None:
    """Fall back to the URL and token the add-on last announced.

    The entry stores both once, at creation, but neither is stable: the
    add-on's hostname depends on how it was installed
    (`local-claude-code-agent` from the /addons folder,
    `<repo hash>-claude-code-agent` from a repository), and its token lives on
    that installation's own /data volume. Reinstall it any other way and the
    stored URL fails DNS on every retry, forever, with nothing the user can do
    short of deleting the entry and every agent under it. The add-on rewrites
    .addon.json on every start, so it is the current truth.

    The announced pair is adopted only after it answers /health; otherwise the
    stored data is left exactly as the user configured it.
    """
    # Imported here: config_flow imports from this package at module load.
    from .config_flow import _read_addon_discovery

    announced = await hass.async_add_executor_job(_read_addon_discovery)
    url = announced.get(CONF_BASE_URL, "")
    token = announced.get(CONF_TOKEN, "")
    if not url or not token:
        return None
    if url == entry.data[CONF_BASE_URL] and token == entry.data[CONF_TOKEN]:
        return None

    client = PromptApiClient(url, token, session)
    try:
        health = await client.async_health()
    except PromptApiError:
        return None

    LOGGER.info(
        "The add-on moved from %s to %s; updating the connection",
        entry.data[CONF_BASE_URL],
        url,
    )
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_BASE_URL: url, CONF_TOKEN: token}
    )
    return client, health


async def _async_check_restart_required(
    hass: HomeAssistant, health: dict[str, Any]
) -> None:
    """Warn when the add-on has deployed a newer integration than Core is running.

    The add-on copies its integration into the config directory at container
    start, but Home Assistant only loads custom integrations at Core startup.
    Between those two events the files on disk and the code in memory differ,
    and nothing in Home Assistant says so: the user updates the add-on, sees no
    new options, and has no way to tell that a restart is what is missing. The
    add-on does log it, but nobody reads an add-on log after clicking Update.

    Comparing what the add-on shipped against what we actually are is the only
    signal available from inside Home Assistant, so surface it as a repair.
    """
    deployed = health.get("integration_version")
    if not deployed or deployed == "unknown":
        # An older add-on does not report this. Absence is not a mismatch.
        return

    integration = await async_get_integration(hass, DOMAIN)
    running = str(integration.version) if integration.version else None
    if running is None or running == deployed:
        ir.async_delete_issue(hass, DOMAIN, RESTART_REQUIRED_ISSUE)
        return

    ir.async_create_issue(
        hass,
        DOMAIN,
        RESTART_REQUIRED_ISSUE,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=RESTART_REQUIRED_ISSUE,
        translation_placeholders={"running": running, "deployed": deployed},
    )


async def _async_update_listener(
    hass: HomeAssistant, entry: ClaudeCodeConfigEntry
) -> None:
    """Reload when the user edits the entry or a subentry."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(
    hass: HomeAssistant, entry: ClaudeCodeConfigEntry
) -> bool:
    """Unload the connection."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
