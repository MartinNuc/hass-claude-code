"""Tests for Supervisor (hassio) discovery of the add-on.

The add-on announces `{host, port, token}` to Supervisor on every start, and
Home Assistant hands that to `async_step_hassio`. The add-on's hostname is
derived from how it was installed (`local-…` from /addons, `<repo hash>-…`
from a repository) and its token from its own /data volume, so this is how an
existing entry follows the add-on without a Home Assistant restart, and how a
fresh install is offered as "Discovered" instead of as a form.
"""

from unittest.mock import patch

from aioresponses import aioresponses
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.hassio import HassioServiceInfo

from custom_components.claude_code_conversation.const import (
    CONF_BASE_URL,
    CONF_TOKEN,
    DOMAIN,
)

NEW_URL = "http://f5ec3471-claude-code-agent:8098"
SETUP_ENTRY = "custom_components.claude_code_conversation.async_setup_entry"


def _service_info(config: dict | None = None) -> HassioServiceInfo:
    return HassioServiceInfo(
        config=config
        if config is not None
        else {"host": "f5ec3471-claude-code-agent", "port": 8098, "token": "new"},
        name="Claude Code Agent",
        slug="f5ec3471_claude-code-agent",
        uuid="0123456789abcdef0123456789abcdef",
    )


async def _discover(hass: HomeAssistant, info: HassioServiceInfo):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_HASSIO}, data=info
    )


async def test_discovery_updates_an_existing_entry(hass: HomeAssistant) -> None:
    """The add-on moved: the entry follows it and nothing asks the user."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        data={CONF_BASE_URL: "http://local-claude-code-agent:8098", CONF_TOKEN: "old"},
    )
    entry.add_to_hass(hass)

    with patch(SETUP_ENTRY, return_value=True):
        result = await _discover(hass, _service_info())
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data == {CONF_BASE_URL: NEW_URL, CONF_TOKEN: "new"}


async def test_discovery_reaches_an_entry_created_before_unique_ids(
    hass: HomeAssistant,
) -> None:
    """Entries from 1.12.2 and older have no unique ID; setup assigns one.

    Without that, discovery could never match them, and they would be stuck on
    whatever URL they were created with — the bug this whole mechanism fixes.
    """
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_BASE_URL: "http://local-claude-code-agent:8098", CONF_TOKEN: "old"},
    )
    entry.add_to_hass(hass)
    with aioresponses() as mocked, patch(
        "custom_components.claude_code_conversation.config_flow._read_addon_discovery",
        return_value={},
    ):
        mocked.get("http://local-claude-code-agent:8098/health", status=500)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.unique_id == DOMAIN

    with patch(SETUP_ENTRY, return_value=True):
        result = await _discover(hass, _service_info())
        await hass.async_block_till_done()

    assert result["reason"] == "already_configured"
    assert entry.data[CONF_BASE_URL] == NEW_URL


async def test_discovery_offers_a_fresh_install(hass: HomeAssistant) -> None:
    """No entry yet: a confirm-only card, which creates the entry."""
    result = await _discover(hass, _service_info())
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "hassio_confirm"

    with aioresponses() as mocked, patch(SETUP_ENTRY, return_value=True):
        mocked.get(f"{NEW_URL}/health", payload={"ok": True})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_BASE_URL: NEW_URL, CONF_TOKEN: "new"}
    assert result["result"].unique_id == DOMAIN


async def test_discovery_confirm_reports_an_unreachable_addon(
    hass: HomeAssistant,
) -> None:
    """Confirming while the add-on is still starting shows an error, not a dead entry."""
    result = await _discover(hass, _service_info())
    with aioresponses() as mocked:
        mocked.get(f"{NEW_URL}/health", status=500)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_discovery_rejects_a_malformed_announcement(hass: HomeAssistant) -> None:
    """Missing host or token: abort rather than store a half-empty URL."""
    result = await _discover(hass, _service_info({"host": "x", "port": 8098}))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "invalid_discovery_info"


async def test_user_flow_still_allows_only_one_entry(hass: HomeAssistant) -> None:
    """Dropping single_config_entry must not allow a second connection."""
    MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, data={}).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


async def test_discovery_adopts_a_legacy_entry_that_never_set_up(
    hass: HomeAssistant,
) -> None:
    """A pre-unique-ID entry that is disabled (so setup never migrated it).

    Discovery must update it, not offer a card that would create a second one.
    """
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_BASE_URL: "http://local-claude-code-agent:8098", CONF_TOKEN: "old"},
        disabled_by=config_entries.ConfigEntryDisabler.USER,
    )
    entry.add_to_hass(hass)

    result = await _discover(hass, _service_info())

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.unique_id == DOMAIN
    assert entry.data == {CONF_BASE_URL: NEW_URL, CONF_TOKEN: "new"}
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
