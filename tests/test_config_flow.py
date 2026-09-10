"""Tests for the claude_code_conversation config flow."""

import json
from unittest.mock import patch

from aioresponses import aioresponses

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.claude_code_conversation import config_flow
from custom_components.claude_code_conversation.const import (
    CONF_BASE_URL,
    CONF_TOKEN,
    DOMAIN,
)

HEALTH_URL = "http://addon:8098/health"
USER_INPUT = {CONF_BASE_URL: "http://addon:8098", CONF_TOKEN: "secret"}


async def test_user_flow_creates_entry(hass: HomeAssistant) -> None:
    """A reachable add-on produces a config entry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    # Creating the entry runs real config-entry setup (async_finish_flow
    # awaits it inline). PLATFORMS forwards to a conversation.py platform
    # that a later task adds, so async_setup_entry is patched out here per
    # the controller ruling — this is HA core's own idiom for flow tests.
    with (
        aioresponses() as mocked,
        patch(
            "custom_components.claude_code_conversation.async_setup_entry",
            return_value=True,
        ),
    ):
        mocked.get(HEALTH_URL, payload={"ok": True, "claude_version": "2.1.99"})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], USER_INPUT
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == USER_INPUT


async def test_user_flow_reports_invalid_auth(hass: HomeAssistant) -> None:
    """A rejected token is reported as bad auth, not as a dead add-on."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    with aioresponses() as mocked:
        mocked.get(HEALTH_URL, status=401)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], USER_INPUT
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


async def test_reauth_updates_the_token(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """Reauth replaces the stored token without creating a second entry."""
    mock_config_entry.add_to_hass(hass)
    result = await mock_config_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM

    # async_update_reload_and_abort schedules a reload of the entry, which
    # runs real config-entry setup. Patched out for the same reason as
    # above — see the comment on test_user_flow_creates_entry.
    with (
        aioresponses() as mocked,
        patch(
            "custom_components.claude_code_conversation.async_setup_entry",
            return_value=True,
        ),
    ):
        mocked.get(HEALTH_URL, payload={"ok": True, "claude_version": "2.1.99"})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_TOKEN: "fresh"}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_config_entry.data[CONF_TOKEN] == "fresh"


async def test_user_flow_reports_cannot_connect(hass: HomeAssistant) -> None:
    """An unreachable add-on shows an error and lets the user retry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    with aioresponses() as mocked:
        mocked.get(HEALTH_URL, status=500)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], USER_INPUT
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_user_flow_prefills_from_addon_discovery(hass: HomeAssistant) -> None:
    """The form is pre-filled from the .addon.json the add-on dropped."""
    with patch(
        "custom_components.claude_code_conversation.config_flow._read_addon_discovery",
        return_value={CONF_BASE_URL: "http://discovered:8098", CONF_TOKEN: "found"},
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )

    schema = result["data_schema"].schema
    defaults = {
        str(key): key.description["suggested_value"]
        for key in schema
        if getattr(key, "description", None)
    }
    assert defaults[CONF_BASE_URL] == "http://discovered:8098"
    assert defaults[CONF_TOKEN] == "found"


async def test_conversation_subentry_creates_agent(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """Adding a conversation subentry stores model, prompt and the pinned API."""
    from homeassistant.const import CONF_LLM_HASS_API, CONF_MODEL, CONF_PROMPT
    from homeassistant.helpers import llm

    from custom_components.claude_code_conversation.const import (
        CONF_NAME,
        CONF_WEB_ACCESS,
    )

    mock_config_entry.add_to_hass(hass)
    # The init form now re-fetches /health live (FIX 1), and creating the
    # subentry triggers an entry reload that fetches it again as a background
    # task — repeat=True and staying inside one aioresponses() block covers
    # all of that, as the other subentry tests below do.
    with aioresponses() as mocked:
        mocked.get(
            HEALTH_URL, payload={"ok": True, "claude_version": "2.1.99"}, repeat=True
        )
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        result = await hass.config_entries.subentries.async_init(
            (mock_config_entry.entry_id, "conversation"),
            context={"source": config_entries.SOURCE_USER},
        )
        assert result["type"] is FlowResultType.FORM

        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"],
            {
                CONF_NAME: "Voice",
                CONF_MODEL: "haiku",
                CONF_PROMPT: "Be brief.",
                CONF_WEB_ACCESS: False,
            },
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Voice"
    assert result["data"] == {
        CONF_NAME: "Voice",
        CONF_MODEL: "haiku",
        CONF_PROMPT: "Be brief.",
        CONF_WEB_ACCESS: False,
        CONF_LLM_HASS_API: [llm.LLM_API_ASSIST],
    }


async def test_conversation_subentry_web_access_defaults_off(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """The web toggle is presented off, so creating an agent without touching
    it produces a closed agent."""
    import voluptuous as vol
    from custom_components.claude_code_conversation.const import CONF_WEB_ACCESS

    mock_config_entry.add_to_hass(hass)
    # The init form re-fetches /health live (FIX 1), so the subentry call has
    # to stay inside the mock.
    with aioresponses() as mocked:
        mocked.get(
            HEALTH_URL, payload={"ok": True, "claude_version": "2.1.99"}, repeat=True
        )
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        result = await hass.config_entries.subentries.async_init(
            (mock_config_entry.entry_id, "conversation"),
            context={"source": config_entries.SOURCE_USER},
        )
    key = next(
        k for k in result["data_schema"].schema if str(k) == CONF_WEB_ACCESS
    )
    assert isinstance(key, vol.Required)
    assert key.default() is False


async def test_conversation_subentry_reconfigure(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """Reconfiguring an agent updates it in place rather than adding another."""
    from homeassistant.const import CONF_MODEL, CONF_PROMPT

    from custom_components.claude_code_conversation.const import CONF_NAME

    mock_config_entry.add_to_hass(hass)
    # The init form re-fetches /health live (FIX 1) on every show, and both
    # create and reconfigure trigger an entry reload (another /health call) as
    # a background task — repeat=True covers all of them.
    with aioresponses() as mocked:
        mocked.get(
            HEALTH_URL, payload={"ok": True, "claude_version": "2.1.99"}, repeat=True
        )
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        result = await hass.config_entries.subentries.async_init(
            (mock_config_entry.entry_id, "conversation"),
            context={"source": config_entries.SOURCE_USER},
        )
        await hass.config_entries.subentries.async_configure(
            result["flow_id"],
            {CONF_NAME: "Voice", CONF_MODEL: "haiku", CONF_PROMPT: "Be brief."},
        )
        await hass.async_block_till_done()

        subentry_id = next(iter(mock_config_entry.subentries))
        result = await hass.config_entries.subentries.async_init(
            (mock_config_entry.entry_id, "conversation"),
            context={
                "source": config_entries.SOURCE_RECONFIGURE,
                "subentry_id": subentry_id,
            },
        )
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"],
            {CONF_NAME: "Voice", CONF_MODEL: "opus", CONF_PROMPT: "Be brief."},
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert len(mock_config_entry.subentries) == 1
    assert mock_config_entry.subentries[subentry_id].data[CONF_MODEL] == "opus"


# --- _read_addon_discovery -------------------------------------------------
#
# This is the one function whose input format is produced by a different
# language in a different container: the `jq -n ... '{base_url: $url, token:
# $token}'` call at the end of rootfs/etc/cont-init.d/30-deploy-integration.sh.
# It is on the path every user walks on first install, so the cross-half
# contract gets a real file rather than a mock. It must never raise - a broken
# discovery file has to degrade to an empty form, not a crashed config flow.


def _discovery_at(tmp_path, content: str | None):
    """Point DISCOVERY_FILE at a temp file, optionally writing content."""
    path = tmp_path / ".addon.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    return patch.object(config_flow, "DISCOVERY_FILE", path)


def test_read_addon_discovery_reads_a_real_addon_json(tmp_path) -> None:
    """The exact shape 30-deploy-integration.sh writes is parsed correctly."""
    written_by_the_addon = json.dumps(
        {"base_url": "http://abc123-claude-code-agent:8098", "token": "deadbeef"}
    )
    with _discovery_at(tmp_path, written_by_the_addon):
        assert config_flow._read_addon_discovery() == {
            CONF_BASE_URL: "http://abc123-claude-code-agent:8098",
            CONF_TOKEN: "deadbeef",
        }


def test_read_addon_discovery_tolerates_malformed_json(tmp_path) -> None:
    """A truncated or corrupt file yields {} rather than raising."""
    with _discovery_at(tmp_path, '{"base_url": "http://addon:8098", "tok'):
        assert config_flow._read_addon_discovery() == {}


def test_read_addon_discovery_rejects_a_non_object_top_level(tmp_path) -> None:
    """Valid JSON that is not an object yields {} rather than raising."""
    with _discovery_at(tmp_path, '["http://addon:8098", "deadbeef"]'):
        assert config_flow._read_addon_discovery() == {}


def test_read_addon_discovery_tolerates_a_missing_file(tmp_path) -> None:
    """No add-on installed (or not yet started) means no pre-fill, no error."""
    with _discovery_at(tmp_path, None):
        assert config_flow._read_addon_discovery() == {}


def test_read_addon_discovery_tolerates_missing_keys(tmp_path) -> None:
    """A file missing either key still yields both keys, as empty strings."""
    with _discovery_at(tmp_path, '{"base_url": "http://addon:8098"}'):
        assert config_flow._read_addon_discovery() == {
            CONF_BASE_URL: "http://addon:8098",
            CONF_TOKEN: "",
        }


async def test_subentry_offers_the_addons_mcp_servers(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """The picker lists what the add-on composed, and stores the choice."""
    from homeassistant.const import CONF_LLM_HASS_API, CONF_MODEL, CONF_PROMPT
    from homeassistant.helpers import llm

    from custom_components.claude_code_conversation.const import (
        CONF_MCP_SERVERS,
        CONF_NAME,
        CONF_WEB_ACCESS,
    )

    mock_config_entry.add_to_hass(hass)
    # The init form re-fetches /health live (FIX 1), and creating the
    # subentry triggers an entry reload (another /health call) as a
    # background task — repeat=True inside one aioresponses() block covers
    # all of that.
    with aioresponses() as mocked:
        mocked.get(
            HEALTH_URL,
            payload={
                "ok": True,
                "claude_version": "2.1.99",
                "mcp_servers": ["notes", "weather"],
            },
            repeat=True,
        )
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        result = await hass.config_entries.subentries.async_init(
            (mock_config_entry.entry_id, "conversation"),
            context={"source": config_entries.SOURCE_USER},
        )
        assert CONF_MCP_SERVERS in result["data_schema"].schema

        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"],
            {
                CONF_NAME: "Voice",
                CONF_MODEL: "haiku",
                CONF_PROMPT: "Be brief.",
                CONF_WEB_ACCESS: False,
                CONF_MCP_SERVERS: ["weather"],
            },
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_MCP_SERVERS] == ["weather"]
    assert result["data"][CONF_LLM_HASS_API] == [llm.LLM_API_ASSIST]


async def test_subentry_hides_the_picker_when_no_servers_exist(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """An empty multi-select is worse than no field at all."""
    from custom_components.claude_code_conversation.const import CONF_MCP_SERVERS

    mock_config_entry.add_to_hass(hass)
    # The init form re-fetches /health live (FIX 1), so the subentry call has
    # to stay inside the mock.
    with aioresponses() as mocked:
        mocked.get(
            HEALTH_URL, payload={"ok": True, "claude_version": "2.1.99"}, repeat=True
        )
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        result = await hass.config_entries.subentries.async_init(
            (mock_config_entry.entry_id, "conversation"),
            context={"source": config_entries.SOURCE_USER},
        )
    assert CONF_MCP_SERVERS not in result["data_schema"].schema


async def test_subentry_keeps_a_server_the_addon_no_longer_has(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """A stale selection must stay visible so the user can remove it.

    If the option list held only what the add-on currently reports, the
    selector would reject the stored value and the user could never clear it.
    """
    from homeassistant.const import CONF_MODEL, CONF_PROMPT

    from custom_components.claude_code_conversation.const import (
        CONF_MCP_SERVERS,
        CONF_NAME,
        CONF_WEB_ACCESS,
    )

    mock_config_entry.add_to_hass(hass)
    # Three /health calls report "notes" before anything changes: entry
    # setup, the live re-fetch (FIX 1) the create-flow's init form makes, and
    # the reload that creating the subentry triggers in the background. The
    # fourth call is the live re-fetch for the reconfigure form, by which
    # point the add-on's own state has moved on and "notes" is gone —
    # `repeat=3` keeps that from also swallowing the fourth call.
    with aioresponses() as mocked:
        mocked.get(
            HEALTH_URL,
            payload={"ok": True, "claude_version": "2.1.99", "mcp_servers": ["notes"]},
            repeat=3,
        )
        mocked.get(
            HEALTH_URL,
            payload={
                "ok": True,
                "claude_version": "2.1.99",
                "mcp_servers": ["weather"],
            },
        )
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        result = await hass.config_entries.subentries.async_init(
            (mock_config_entry.entry_id, "conversation"),
            context={"source": config_entries.SOURCE_USER},
        )
        await hass.config_entries.subentries.async_configure(
            result["flow_id"],
            {
                CONF_NAME: "Voice",
                CONF_MODEL: "haiku",
                CONF_PROMPT: "Be brief.",
                CONF_WEB_ACCESS: False,
                CONF_MCP_SERVERS: ["notes"],
            },
        )
        await hass.async_block_till_done()
        subentry_id = next(iter(mock_config_entry.subentries))

        # The add-on now reports a different set; "notes" is gone.
        result = await hass.config_entries.subentries.async_init(
            (mock_config_entry.entry_id, "conversation"),
            context={
                "source": config_entries.SOURCE_RECONFIGURE,
                "entry_id": mock_config_entry.entry_id,
                "subentry_id": subentry_id,
            },
        )
    options = result["data_schema"].schema[CONF_MCP_SERVERS].config["options"]
    assert options == ["notes", "weather"]


async def test_subentry_picker_refreshes_from_a_live_health_check(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """A server added after setup appears in the picker with no HA reload.

    `runtime_data.mcp_servers` is only refreshed by a full config-entry
    reload, and restarting the ADD-ON does not cause that. The picker has to
    ask the add-on again when the form is built, or the documented "restart
    the add-on to see it here" instructions are simply false.
    """
    from custom_components.claude_code_conversation.const import CONF_MCP_SERVERS

    mock_config_entry.add_to_hass(hass)
    with aioresponses() as mocked:
        mocked.get(
            HEALTH_URL,
            payload={"ok": True, "claude_version": "2.1.99", "mcp_servers": ["notes"]},
        )
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        # "weather" was registered in the terminal after setup — no reload
        # happened, only a fresh /health call.
        mocked.get(
            HEALTH_URL,
            payload={
                "ok": True,
                "claude_version": "2.1.99",
                "mcp_servers": ["notes", "weather"],
            },
        )
        result = await hass.config_entries.subentries.async_init(
            (mock_config_entry.entry_id, "conversation"),
            context={"source": config_entries.SOURCE_USER},
        )

    options = result["data_schema"].schema[CONF_MCP_SERVERS].config["options"]
    assert options == ["notes", "weather"]


async def test_subentry_picker_falls_back_when_the_addon_is_unreachable(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """A dead add-on must not block editing an agent's name or model.

    The live refresh is a nice-to-have; the form itself must always render,
    using whichever names were last cached at setup.
    """
    from custom_components.claude_code_conversation.const import CONF_MCP_SERVERS

    mock_config_entry.add_to_hass(hass)
    with aioresponses() as mocked:
        mocked.get(
            HEALTH_URL,
            payload={"ok": True, "claude_version": "2.1.99", "mcp_servers": ["notes"]},
        )
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        # The add-on is unreachable by the time the form is opened.
        mocked.get(HEALTH_URL, status=500)
        result = await hass.config_entries.subentries.async_init(
            (mock_config_entry.entry_id, "conversation"),
            context={"source": config_entries.SOURCE_USER},
        )

    assert result["type"] is FlowResultType.FORM
    options = result["data_schema"].schema[CONF_MCP_SERVERS].config["options"]
    assert options == ["notes"]
