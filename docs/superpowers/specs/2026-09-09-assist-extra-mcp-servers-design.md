# Design — Per-agent extra MCP servers for the Assist conversation agent

Date: 2026-09-09
Status: approved for planning

## 1. Problem

The Assist conversation agent reaches exactly one MCP server: `ha-assist`, HA's
own intent API. A user who wants an Assist agent to reach anything else has one
route today — `claude mcp add --scope user` in the web terminal — and that route
grants the server to **every** Assist agent implicitly, with no per-agent choice
and no visible record inside Home Assistant.

We want extra MCP servers that are defined once and granted **explicitly, per
agent**. An agent with none selected must behave exactly as it does today.

## 2. Correction to the premise

The brief that opened this work stated that `buildArgs()` passes
`--strict-mcp-config`. It does not, and never has:

- `app/lib/claude-runner.js:85` carries an explicit comment saying the flag is
  deliberately omitted so user-scope servers load.
- `app/test/claude-runner.test.js:49` asserts `!args.includes("--strict-mcp-config")`.
- `CLAUDE.md` §5, §7 and §11 all describe the flag as off. The documentation is
  correct; the premise was inverted.

Two consequences shape this design:

1. This work **adds** `--strict-mcp-config`. That is a breaking change for
   anyone who extended the agent with `claude mcp add --scope user`, and it is
   the headline of the changelog entry, not a footnote.
2. The leak the brief worried about — the Vibecode `home-assistant` server with
   `ha_write_file` / `ha_restart` / `ha_delete_*` — does not come from
   `/data/.claude/mcp.json`. That file is a plain file passed explicitly to the
   Remote Control session by `claude-daemon.js:46`; nothing auto-loads it into
   an Assist turn. Per the Claude Code documentation, user scope is the
   top-level `mcpServers` key in `~/.claude.json`, which in this container is
   `/data/.claude/.claude.json`. That is the only implicit inheritance path
   today, and closing it is what `--strict-mcp-config` achieves.

The conclusion the brief reached stands. Only the mechanism was misdescribed.

## 3. Decisions

| Decision | Choice |
|---|---|
| `--strict-mcp-config` | Added. The `--scope user` route stops reaching Assist. |
| Where servers are defined | `/config/.mcp.json` (host `/addon_configs/<slug>/.mcp.json`) |
| How the user edits it | Web terminal: `cd /config && claude mcp add --scope project …` |
| Definitions shared with Remote Control | Yes — one file, two independent grants |
| Per-agent selection | Multi-select in the conversation subentry |
| Unknown server name at turn time | Dropped from argv, logged, turn proceeds |
| New server visible in HA | After an add-on restart (composition is `cont-init`) |
| Per-tool scoping (`--disallowed-tools`) | Not implemented; documented as all-or-nothing |
| `config.yaml` schema | Unchanged — no new add-on option |

### 3.1 Why the terminal, not an add-on option

The definitions carry credentials and are structurally awkward for HA's add-on
schema, which has no free-form dict type — `env` and `headers` would have to be
flattened to `["KEY=value"]` string lists, and HA renders a schema that complex
as a raw YAML textarea anyway, so the discoverability gain is near zero. Against
that, every schema change is a chance to strand a saved value and stop the
add-on booting, which is the failure this project actually shipped in 1.8.0.

`claude mcp add --scope project` writes precisely the file we want, in the
directory the user is standing in, in native MCP format. Verified behaviour:

```
$ cd /config
$ claude mcp add --transport http weather https://mcp.example.com/mcp \
    --header "Authorization: Bearer sk-..."
Added HTTP MCP server weather with URL: https://mcp.example.com/mcp to project config
Headers: { "Authorization": "[REDACTED]" }
```

It validates the entry, redacts the secret in its own output, and `claude mcp
list` connects and reports per-server status on demand. The container ships no
editor beyond busybox `vi` (`Dockerfile:5-16`), so hand-editing a JSON file
would have required the user to install File Editor, Samba or Studio Code
Server. This route needs nothing extra and reuses the terminal the user already
visited for `claude auth login`.

It also makes the breaking change cheap to migrate: the README instruction goes
from `claude mcp add --scope user NAME …` to the same command with `cd /config`
in front and `--scope project`.

Accepted costs, to be stated in the README rather than hidden:

- `.mcp.json` is a dotfile, so File Editor does not list it by default. Studio
  Code Server and Samba do. The terminal is the documented route.
- `claude mcp add` writes the file mode 644 (verified). `20-mcp-assist.sh`
  chmods it to 600 at every container start and creates it at 600 when absent,
  but between a user's `claude mcp add` and the next restart it may sit 644
  inside `/addon_configs`. Files *we* compose under `/data` are 600 always.

## 4. Architecture

```
/config/.mcp.json                      user-editable, native MCP JSON
  (host: /addon_configs/<slug>/.mcp.json)
        |
        +--> 10-setup.sh ------> /data/.claude/mcp.json            [600]
        |       = vibecode "home-assistant" + ALL shared servers
        |       +--> Remote Control (shell, --permission-mode auto)
        |
        +--> 20-mcp-assist.sh
                +--> /data/.claude/mcp-assist.json                 [600]  { ha-assist }
                +--> /data/.claude/mcp-assist.d/<name>.json        [600]  { <name> }  one per server
                        +--> Assist: ha-assist + ONLY the names an agent selected

subentry.data["mcp_servers"] -> entity -> client -> POST body -> prompt-api -> buildArgs
/health.mcp_servers          -> runtime_data -> subentry flow multi-select options
```

The Vibecode server is injected by `10-setup.sh` and is never a member of the
shared file, so no Assist agent can select it. The split is structural, not a
filter that could be got wrong.

Widening Remote Control to every shared server is not an escalation: per §2 and
§7 of `CLAUDE.md` that surface already has a shell, read-write `/homeassistant`
and `--permission-mode auto`, and is as privileged as the account holder.

## 5. Composition

### 5.1 `10-setup.sh`

Reads `/config/.mcp.json` when it exists and parses as an object with an
`mcpServers` object; merges those entries into `/data/.claude/mcp.json`
alongside the Vibecode server. The Vibecode entry wins a name collision, and the
collision is logged — a shared definition must not be able to shadow it.
Malformed or absent file means "no shared servers", logged, never fatal (§3.5).

### 5.2 `20-mcp-assist.sh`

Unchanged for `mcp-assist.json`. Then:

1. `chmod 600 /config/.mcp.json` when it exists.
2. Recreate `/data/.claude/mcp-assist.d/` (mode 700). The `rm -rf` target is a
   hardcoded literal under `/data` and gets the same defensive path check
   `30-deploy-integration.sh` uses before its own `rm -rf`.
3. For each key in `.mcpServers`:
   - reject a name not matching `^[A-Za-z0-9_-]{1,64}$` — log and skip;
   - reject the reserved names `ha-assist` and `home-assistant` — log and skip;
   - `install -m 600 /dev/null <dir>/<name>.json`, then write
     `{"mcpServers": {"<name>": <definition>}}` into it.

Name validation at composition time is what makes the runtime safe: a path is
only ever built from a name that already passed this filter and already exists
as a file on disk. `buildArgs` never concatenates a POST-body string into a
path.

### 5.3 Probe

Extends the existing non-fatal probe. For each composed server: if it declares
an `http`/`sse` transport, run the same `initialize` curl with `--max-time 10`
and log the status; otherwise log `configured (stdio, not probed)`. The probe
logs the server **name only** — never its URL, headers or env, since a
user-supplied URL may itself carry a token. Failure is never fatal, exactly as
the `ha-assist` probe is not.

`claude mcp list` from `/config` remains the user's own on-demand check, and is
a better one than the probe: it performs a real MCP handshake per server.

## 6. Argv

```
--mcp-config /data/.claude/mcp-assist.json \
             /data/.claude/mcp-assist.d/weather.json \
--strict-mcp-config
```

`--mcp-config <configs...>` is variadic and terminates at the next `--` token.
Composed paths are a fixed directory plus a validated name, so a path can never
begin with `--` and swallow a following flag. This is asserted by a test rather
than assumed.

`buildArgs` gains `mcpServerFiles = []`, defaulting to today's behaviour.
`createRunner` reads the directory once at construction into a `name -> path`
map, resolves each requested name against it, sorts for a stable argv, and drops
unknown names.

## 7. Wire protocol

**Request** gains `mcp_servers: string[]`. Anything that is not an array of
strings becomes `[]` — an older integration that never sends the field fails
closed, the same rule `web_access` already follows.

**`/health`** gains `mcp_servers: string[]`, the names actually composed. This
is the channel that feeds the config flow; `.addon.json` is not extended,
because `/health` is already called at entry setup and reflects the running
container rather than a file written at deploy time.

## 8. Integration

- `const.py` — `CONF_MCP_SERVERS = "mcp_servers"`; `RECOMMENDED_CONVERSATION_OPTIONS`
  gains `[]`, so a new agent starts with nothing selected.
- `__init__.py` — `ClaudeCodeData` gains `mcp_servers: list[str]` from `/health`.
- `client.py` — `async_converse(..., mcp_servers: list[str] | None = None)`.
- `entity.py` — passes `self.subentry.data.get(CONF_MCP_SERVERS) or []`, so an
  agent predating the option stays closed.
- `config_flow.py` — a `SelectSelector(multiple=True)`. The field is omitted
  entirely when the add-on reports no shared servers, rather than rendering an
  empty picker. Its option list is `sorted(set(available) | set(stored))`: a
  stored name the add-on no longer has must stay visible so the user can
  deselect it, instead of being rejected by the selector.
- `strings.json` / `translations/en.json` — the field's description states
  plainly that:
  - selecting a server grants the agent **every tool that server exposes**;
    `--tools` is an allowlist over built-ins only and does not govern MCP tools,
    and `--permission-mode bypassPermissions` means nothing gates them at
    runtime;
  - each server adds handshake latency and its tool definitions to **every**
    turn, against a 60s hard timeout and a $0.50 per-turn budget;
  - an Assist turn runs unattended, triggerable by anyone within earshot of a
    voice satellite.

## 9. Failure modes

| Condition | Behaviour |
|---|---|
| `/config/.mcp.json` absent | No shared servers. Not an error. |
| `/config/.mcp.json` malformed | Loud multi-line log, no shared servers, container still starts. |
| Invalid or reserved server name | Skipped, logged by name. |
| Subentry names a server the add-on lacks | Dropped from argv, `console.error` at turn time, turn proceeds with what remains. |
| `mcp_servers` absent or not `string[]` | Treated as `[]`. Fails closed. |
| Server slow or unreachable | Counts against the 60s timeout; the turn 504s. Warned about in the config flow. |
| Turn times out with an stdio server running | Already handled: `detached: true` plus `process.kill(-child.pid)`, proven by the existing grandchild test at `app/test/claude-runner.test.js:218`. No new mechanism. |

The "dropped and logged" choice keeps a deleted server from taking an agent's
Home Assistant intent tools offline with it. The accepted cost is that an agent
can quietly lose a capability; the log line is the only signal, and an HA repair
for this was considered and rejected as more machinery than the case warrants.

## 10. Out of scope

- Per-tool scoping via `--disallowed-tools` with `mcp__<server>__<tool>`
  patterns. Selection is all-or-nothing per server and is documented as such.
- Recomposing without an add-on restart. Adding a server then requires
  restarting the add-on before it appears in the HA picker, matching how
  `ha_agent_key` already behaves.
- Any `config.yaml` option. §6's "four options" promise is preserved.

## 11. Testing

Node (`app/test/`):

- no servers selected: exactly one `--mcp-config` value, `--strict-mcp-config` present;
- servers selected: base file first, then one path per selection in stable order, `--strict-mcp-config` still present;
- an unknown name is dropped and the rest still pass;
- `mcp_servers` that is not an array of strings yields base-only argv;
- no composed path begins with `--`;
- `/health` reports the composed names.

Python (`tests/`):

- the multi-select is absent when the add-on reports no servers;
- a stored name the add-on no longer reports stays selectable so it can be removed;
- the entity forwards the subentry's selection;
- the client puts `mcp_servers` in the payload;
- an agent with no key sends `[]`.

The existing process-group test covers stdio MCP children; it is cited, not
duplicated.

## 12. Docs and release

- `config.yaml` 1.10.1 -> **1.11.0**; `manifest.json` 1.2.1 -> **1.3.0**.
- `CHANGELOG.md` leads with the migration (servers added via `claude mcp add
  --scope user` stop reaching Assist agents; re-add them with `cd /config` and
  `--scope project`) and with "restart Home Assistant", since the manifest moved.
- `CLAUDE.md` §1, §3(6), §5, §6, §7 and §11 updated. The §11 checklist line
  currently asserts the opposite of what ships and must be flipped.
- `docs/ASSIST_DEBUGGING.md` (baked in as `/root/CLAUDE.md`) and `README.md`
  "Extra MCP servers" rewritten.
- `docs/superpowers/**` is historical and is not edited (§14).
