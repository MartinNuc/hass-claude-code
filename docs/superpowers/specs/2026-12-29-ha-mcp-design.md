# Replace the HA Vibecode Agent with ha-mcp

Status: approved, released in 2.0.0

## Intent

Give the Remote Control session its Home Assistant tools through
[ha-mcp](https://github.com/homeassistant-ai/ha-mcp) only. The Vibecode Agent
goes away completely, with no fallback or dual support.

## Non-goals

- Authentication. `claude auth login` stays the only path. A `claude
  setup-token` token was considered and dropped: it cannot establish Remote
  Control sessions.
- The Assist surface. It keeps HA's own `/api/mcp/assist` endpoint, its tool
  policy and its separate config.
- Installing, bundling or updating ha-mcp for the user.

## Approaches

- **A. One URL option, direct HTTP. Chosen.** The user installs ha-mcp and
  pastes its URL once. Smallest change; ha-mcp updates independently.
- **B. Run ha-mcp inside this container.** Nothing to paste, but a bigger
  image, updates to manage, possibly broader Supervisor permissions, and a
  clash with an existing ha-mcp (one server per Home Assistant).
- **C. No option, `claude mcp add --scope project`.** Least code, but harder
  setup, and it makes ha-mcp selectable by Assist agents.

Auto-detection is not possible: Supervisor restricts reading discovery
messages to Home Assistant itself.

## Design

**Option.** `ha_mcp_url` (`str?`, default `""`) replaces `ha_agent_url` and
`ha_agent_key`. The add-on goes from four options to three. Supervisor ignores
leftover values for the old keys with a log warning. Old values are not
migrated; they are useless to ha-mcp.

**Config.** `10-setup.sh` writes this to `/data/.claude/mcp.json`, still
created at mode 600 before any content:

    {"mcpServers": {"home-assistant": {"type": "http", "url": "<ha_mcp_url>"}}}

The name stays `home-assistant`: it is already reserved in
`20-mcp-assist.sh`, which keeps it away from Assist agents. Shared servers
from `/config/.mcp.json` merge as before, with the add-on's entry winning.

**Blank or malformed URL.** Warn and start without the server; never exit
non-zero. Malformed means not starting with `http://` or `https://`.

**The URL is a credential.** Its path is the secret. It is never logged, not
even in the malformed case.

**Start order (builder's call).** The old `npx` bridge was a local process
that always started. A direct HTTP server may not be up yet after a host
reboot, and the long-lived session could then come up without its tools. So
the daemon waits up to 120 s for the URL to answer with any HTTP status
before launching the daemon. On timeout it warns and starts anyway; on a 404
it warns that the secret path looks wrong. The wait is in the service, not in
`cont-init.d`, so Assist and the web terminal are not delayed.

## User instructions

A requirement in its own right: someone who has never heard of MCP must get
from nothing to a working setup without leaving our instructions to guess.
Every step names the exact screen, and each stage ends with a visible check.

**One recommended path: the HA-MCP integration.** It is ha-mcp's own
recommendation, and one install is enough. The ha-mcp app also needs the
integration beside it (as "File & YAML Tools") for full function, so it is a
collapsed alternative in the README, not an equal choice.

README step 4, "Give Claude your Home Assistant tools":

1. Check Home Assistant is 2026.12.1 or newer.
2. Settings > Marketplace, search HA-MCP, Install, restart Home Assistant.
3. Settings > Devices & Services > Add Integration > HA-MCP > **HA-MCP
   Server** (not "File & YAML Tools").
4. In the form: provide administrator access (preferably a separate account
   with Allow login, Local access only and Administrator on; otherwise a
   long-lived token from your profile's Security tab). Leave remote access
   disabled. Set **Network access** to **Local network**; the default, "this
   machine only", blocks the add-on.
5. HA-MCP Server > Configure: copy the URL marked **(direct access)**,
   `http://<ip>:9584/private_...`. Not the `/api/webhook/` one.
6. Claude Code Agent > Configuration: paste it into **HA-MCP server URL**,
   Save, Restart.
7. Check the log says ha-mcp is reachable, then ask Claude "what lights do I
   have?".

Alternative (app): install, start, turn on "Start on boot" (it ships off),
copy the URL from its log (port 9583) replacing any `<home-assistant-ip>`
placeholder with the real address, and add the integration as "File & YAML
Tools". Never run both servers.

Also state: the URL is a password granting administrator control; how to
rotate it (Configure > Regenerate connect secrets now, then paste the new one).

**Where users meet the instructions**

| Place | Content |
|---|---|
| README | full walkthrough above, plus "Upgrading from 1.x" |
| `DOCS.md` (new) | shown in the add-on's Documentation tab, which has no content today: install, Claude login, Remote Control, ha-mcp and Assist in short steps, linking to the README |
| `ha_mcp_url` option description | where to find the URL, what it looks like |
| Add-on log | each failure names its cause and the fix (below) |
| CHANGELOG | the switch steps first |

**Log messages**, never containing the URL:

| Case | Message says |
|---|---|
| blank | Home Assistant tools are off; where to get and paste the URL |
| not http(s) | the value is not a URL; what it should look like |
| `/api/webhook/` URL | probably the wrong URL; use the "(direct access)" one. Still tried |
| no answer in 120 s | is ha-mcp running, and is Network access "Local network"? |
| 404 | the secret path is wrong or was regenerated; copy it again |
| any other answer | ha-mcp is reachable |

README troubleshooting covers the same cases, plus "tools vanished after a
Home Assistant restart": restart this add-on.

## Other documentation

`docs/ASSIST_DEBUGGING.md`, comments in `20-mcp-assist.sh`, and CLAUDE.md
(§1, §3, §4, §5, §6, §11). Historical changelog entries and
`docs/superpowers/**` stay untouched.

## Release

Version 2.0.0, because Remote Control loses its Home Assistant tools until
`ha_mcp_url` is set. The changelog leads with: install ha-mcp and have its URL
ready, update, paste the URL, restart the add-on, then remove the Vibecode
Agent. The integration manifest does not change, so no Home Assistant restart
is needed on our account.

## Verification

- Run `10-setup.sh`'s config generation with a stubbed `bashio`: URL set,
  blank, malformed, and set alongside a shared `home-assistant` entry. Check
  the JSON, the mode and that the log never contains the URL.
- Run the wait against a local server that is up, late, absent and returning
  404.
- Existing Node and pytest suites still pass.
- On a real HA OS host: Remote Control lists ha-mcp's tools, including after a
  host reboot. This needs the user, following the README literally so that
  unclear steps surface.
- Same host: restart Home Assistant Core alone. The integration's server stops
  with Core, and it is unverified whether Claude reconnects by itself. The
  result decides whether the troubleshooting entry above stays.
