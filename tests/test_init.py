"""Tests for setting up the claude_code_conversation config entry."""

from unittest.mock import patch

import aiohttp
from aioresponses import aioresponses

from homeassistant.config_entries import ConfigEntryState

from custom_components.claude_code_conversation.const import (
    CONF_BASE_URL,
    CONF_TOKEN,
    DOMAIN,
)
from homeassistant.core import HomeAssistant

HEALTH_URL = "http://addon:8098/health"


async def test_setup_entry_succeeds(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """A healthy add-on results in a loaded entry carrying the claude version."""
    mock_config_entry.add_to_hass(hass)
    with aioresponses() as mocked:
        mocked.get(HEALTH_URL, payload={"ok": True, "claude_version": "2.1.99"})
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert mock_config_entry.runtime_data.claude_version == "2.1.99"


async def test_setup_entry_retries_when_addon_is_down(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """An unreachable add-on leaves the entry retrying, not failed."""
    mock_config_entry.add_to_hass(hass)
    with aioresponses() as mocked:
        mocked.get(HEALTH_URL, status=500)
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_unload_entry(hass: HomeAssistant, mock_config_entry) -> None:
    """The entry unloads cleanly."""
    mock_config_entry.add_to_hass(hass)
    with aioresponses() as mocked:
        mocked.get(HEALTH_URL, payload={"ok": True, "claude_version": "2.1.99"})
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED


async def test_restart_issue_raised_when_core_runs_stale_files(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """A newer deployed version than the running one raises a repair.

    This is the whole point of the check: the add-on updated the files on disk,
    Home Assistant is still running the old ones, and nothing else in HA can
    tell the user that a restart is what is missing.
    """
    from homeassistant.helpers import issue_registry as ir

    from custom_components.claude_code_conversation import RESTART_REQUIRED_ISSUE

    mock_config_entry.add_to_hass(hass)
    with aioresponses() as mocked:
        mocked.get(
            HEALTH_URL,
            payload={
                "ok": True,
                "claude_version": "2.1.99",
                "integration_version": "99.0.0",
            },
        )
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    issue = ir.async_get(hass).async_get_issue(DOMAIN, RESTART_REQUIRED_ISSUE)
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.translation_placeholders["deployed"] == "99.0.0"


async def test_no_restart_issue_when_versions_agree(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """The add-on reporting our own version raises nothing."""
    import json
    from pathlib import Path

    from homeassistant.helpers import issue_registry as ir

    from custom_components.claude_code_conversation import RESTART_REQUIRED_ISSUE

    manifest = json.loads(
        (
            Path(__file__).parent.parent
            / "custom_components/claude_code_conversation/manifest.json"
        ).read_text()
    )

    mock_config_entry.add_to_hass(hass)
    with aioresponses() as mocked:
        mocked.get(
            HEALTH_URL,
            payload={
                "ok": True,
                "claude_version": "2.1.99",
                "integration_version": manifest["version"],
            },
        )
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert ir.async_get(hass).async_get_issue(DOMAIN, RESTART_REQUIRED_ISSUE) is None


async def test_no_restart_issue_from_an_older_addon(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """An add-on that does not report the field must not look like a mismatch.

    Absence is not disagreement — treating it as one would show every user of
    an older add-on a repair they cannot act on.
    """
    from homeassistant.helpers import issue_registry as ir

    from custom_components.claude_code_conversation import RESTART_REQUIRED_ISSUE

    mock_config_entry.add_to_hass(hass)
    with aioresponses() as mocked:
        mocked.get(HEALTH_URL, payload={"ok": True, "claude_version": "2.1.99"})
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert ir.async_get(hass).async_get_issue(DOMAIN, RESTART_REQUIRED_ISSUE) is None


async def test_setup_records_available_mcp_servers(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """The names the add-on composed become the config flow's options."""
    mock_config_entry.add_to_hass(hass)
    with aioresponses() as mocked:
        mocked.get(
            "http://addon:8098/health",
            payload={
                "ok": True,
                "claude_version": "2.1.99",
                "mcp_servers": ["notes", "weather"],
            },
        )
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.runtime_data.mcp_servers == ["notes", "weather"]


async def test_setup_tolerates_an_addon_without_mcp_servers(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """An older add-on reports no field at all; that is not an error."""
    mock_config_entry.add_to_hass(hass)
    with aioresponses() as mocked:
        mocked.get(
            "http://addon:8098/health",
            payload={"ok": True, "claude_version": "2.1.99"},
        )
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.runtime_data.mcp_servers == []


async def test_setup_tolerates_a_non_list_mcp_servers_field(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """A malformed /health value must not crash setup, let alone the entry.

    An int here used to raise TypeError inside async_setup_entry and take the
    whole config entry down with it — precisely the failure mode this field
    must never cause, since /health is outside this process.
    """
    mock_config_entry.add_to_hass(hass)
    with aioresponses() as mocked:
        mocked.get(
            "http://addon:8098/health",
            payload={"ok": True, "claude_version": "2.1.99", "mcp_servers": 7},
        )
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.runtime_data.mcp_servers == []


async def test_setup_tolerates_a_string_mcp_servers_field(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """A bare string must not be iterated into one-character server names."""
    mock_config_entry.add_to_hass(hass)
    with aioresponses() as mocked:
        mocked.get(
            "http://addon:8098/health",
            payload={
                "ok": True,
                "claude_version": "2.1.99",
                "mcp_servers": "weather",
            },
        )
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.runtime_data.mcp_servers == []


# --- recovering from a stale base_url --------------------------------------
#
# The entry stores the add-on's URL and token once, at creation. The add-on's
# hostname depends on how it was installed (`local-claude-code-agent` from the
# /addons folder, `<repo hash>-claude-code-agent` from a repository), and its
# token lives on its own /data volume, so reinstalling it any other way strands
# the entry: DNS fails forever and setup retries forever. The add-on rewrites
# .addon.json on every start, so setup falls back to whatever it announces.

DISCOVERY = "custom_components.claude_code_conversation.config_flow._read_addon_discovery"
NEW_URL = "http://f5ec3471-claude-code-agent:8098"


async def test_setup_adopts_the_url_the_addon_announces(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """Stored URL unreachable, announced one healthy: switch to it and keep it."""
    mock_config_entry.add_to_hass(hass)
    with (
        aioresponses() as mocked,
        patch(DISCOVERY, return_value={CONF_BASE_URL: NEW_URL, CONF_TOKEN: "new"}),
    ):
        mocked.get(HEALTH_URL, exception=aiohttp.ClientConnectionError("Timeout while contacting DNS servers"))
        mocked.get(f"{NEW_URL}/health", payload={"ok": True, "claude_version": "2.1.99"})
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert mock_config_entry.data == {CONF_BASE_URL: NEW_URL, CONF_TOKEN: "new"}


async def test_setup_adopts_a_regenerated_token(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """Same URL, token rejected, announced token works: adopt it, no reauth."""
    mock_config_entry.add_to_hass(hass)
    with (
        aioresponses() as mocked,
        patch(
            DISCOVERY,
            return_value={CONF_BASE_URL: "http://addon:8098", CONF_TOKEN: "new"},
        ),
    ):
        mocked.get(HEALTH_URL, status=401)
        mocked.get(HEALTH_URL, payload={"ok": True, "claude_version": "2.1.99"})
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert mock_config_entry.data[CONF_TOKEN] == "new"


async def test_setup_retries_when_announcement_matches_stored(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """Nothing new announced: the add-on is just down, keep retrying."""
    mock_config_entry.add_to_hass(hass)
    with (
        aioresponses() as mocked,
        patch(
            DISCOVERY,
            return_value={CONF_BASE_URL: "http://addon:8098", CONF_TOKEN: "secret"},
        ),
    ):
        mocked.get(HEALTH_URL, status=500)
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_keeps_stored_data_when_announced_url_also_fails(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """Both unreachable: retry, and do not overwrite what the user configured."""
    mock_config_entry.add_to_hass(hass)
    with (
        aioresponses() as mocked,
        patch(DISCOVERY, return_value={CONF_BASE_URL: NEW_URL, CONF_TOKEN: "new"}),
    ):
        mocked.get(HEALTH_URL, status=500)
        mocked.get(f"{NEW_URL}/health", status=500)
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert mock_config_entry.data == {
        CONF_BASE_URL: "http://addon:8098",
        CONF_TOKEN: "secret",
    }


async def test_setup_without_discovery_file_still_reports_auth_failure(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """No announcement and a rejected token: reauth, exactly as before."""
    mock_config_entry.add_to_hass(hass)
    with aioresponses() as mocked, patch(DISCOVERY, return_value={}):
        mocked.get(HEALTH_URL, status=401)
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
