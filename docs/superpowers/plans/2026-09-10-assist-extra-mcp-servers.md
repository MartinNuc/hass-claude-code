# Per-agent extra MCP servers — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a user define extra MCP servers once and grant them explicitly, per Assist agent, while closing the implicit `--scope user` inheritance path.

**Architecture:** The user defines servers in `/config/.mcp.json` with `claude mcp add --scope project`. At container start, `10-setup.sh` merges them into the Remote Control config and `20-mcp-assist.sh` composes one mode-600 file per server under `/data/.claude/mcp-assist.d/`. A turn passes the base config plus one path per selected server to `--mcp-config`, now always with `--strict-mcp-config`. Selection is a multi-select on the conversation subentry, whose options come from `/health`.

**Tech Stack:** Node 20 (`node:test`), Python 3.13 (`pytest` + `pytest-homeassistant-custom-component`), bash under s6-overlay `cont-init.d`, `jq`, Home Assistant config subentries.

**Spec:** `docs/superpowers/specs/2026-09-09-assist-extra-mcp-servers-design.md`

## Global Constraints

- A `cont-init.d` script that exits non-zero halts the whole container. Init must degrade, never hard-exit (`CLAUDE.md` §3.5).
- Any file that can hold a token is created with `install -m 600 /dev/null` **before** content is written. Never `>` onto a fresh path.
- Never log an MCP server's URL, headers or env. Log its **name** only.
- Server names are validated against `^[A-Za-z0-9_-]{1,64}$` at composition time. A path is only ever built from a name that passed that filter and exists on disk.
- Reserved server names, skipped with a log line: `ha-assist`, `home-assistant`.
- The Assist tool list stays `""` or the hardcoded `WEB_TOOLS`. No code-running tool, ever.
- `--strict-mcp-config` is present on every Assist invocation after Task 1.
- Two test suites, both run without a container:
  - `cd app && npm test`
  - `.venv/bin/pytest tests/ -q`
- Existing behaviour that must not regress: an agent with nothing selected reaches exactly `ha-assist`.

---

### Task 1: `buildArgs` — add `--strict-mcp-config` and per-server config paths

**Files:**
- Modify: `app/lib/claude-runner.js:1-20` (header comment), `:78-99` (`buildArgs`)
- Test: `app/test/claude-runner.test.js:49-58` (replace the existing test)

**Interfaces:**
- Consumes: nothing.
- Produces: `buildArgs({..., mcpServerFiles = []})` — `mcpServerFiles` is a `string[]` of absolute paths appended after `mcpConfig`, followed immediately by `--strict-mcp-config`.

- [ ] **Step 1: Replace the failing test**

Delete the test at `app/test/claude-runner.test.js:49-58` (`"buildArgs omits --strict-mcp-config so user-registered MCP servers load"`) — it asserts the opposite of what we now ship. Put these in its place:

```js
test("buildArgs passes --strict-mcp-config so only composed servers load", () => {
  // Deliberate reversal. Without this flag, servers registered with
  // `claude mcp add --scope user` load implicitly into every Assist agent,
  // which is a grant nobody made per agent. Selection is now explicit.
  const args = buildArgs({
    text: "hi", sessionId: "s1", model: "sonnet", systemPrompt: "sp", resume: false,
    mcpConfig: "/data/.claude/mcp-assist.json",
  });
  assert.ok(args.includes("--strict-mcp-config"));
  const i = args.indexOf("--mcp-config");
  assert.equal(args[i + 1], "/data/.claude/mcp-assist.json");
  // The variadic must be the last thing in argv — see the next test.
  assert.equal(args.length, i + 2);
});

test("the --mcp-config path list is the last thing in argv", () => {
  // --mcp-config is variadic: it consumes tokens until the next --flag. If
  // anything followed it, a future edit that put a flag there would see it
  // silently swallowed as a config path — and a swallowed
  // --strict-mcp-config fails OPEN, quietly restoring implicit MCP loading.
  // Making the list terminal removes the failure mode instead of relying on
  // the parser to terminate it correctly.
  const args = buildArgs({
    text: "hi", sessionId: "s1", model: "sonnet", systemPrompt: "sp", resume: false,
    mcpConfig: "/base.json", mcpServerFiles: ["/d/a.json", "/d/b.json"],
  });
  assert.equal(args.indexOf("--mcp-config"), args.length - 4);
  assert.ok(args.indexOf("--strict-mcp-config") < args.indexOf("--mcp-config"));
});

test("buildArgs appends one --mcp-config path per selected server", () => {
  const args = buildArgs({
    text: "hi", sessionId: "s1", model: "sonnet", systemPrompt: "sp", resume: false,
    mcpConfig: "/base.json",
    mcpServerFiles: ["/d/notes.json", "/d/weather.json"],
  });
  const i = args.indexOf("--mcp-config");
  assert.deepEqual(
    args.slice(i + 1),
    ["/base.json", "/d/notes.json", "/d/weather.json"],
  );
  assert.ok(args.includes("--strict-mcp-config"));
});

test("buildArgs with no servers selected passes only the base config", () => {
  const args = buildArgs({
    text: "hi", sessionId: "s1", model: "sonnet", systemPrompt: "sp", resume: false,
    mcpConfig: "/base.json",
  });
  const i = args.indexOf("--mcp-config");
  assert.deepEqual(args.slice(i + 1), ["/base.json"]);
  assert.ok(args.includes("--strict-mcp-config"));
});
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd app && npm test`
Expected: FAIL — the two new assertions on `--strict-mcp-config` fail because the flag is absent, and `mcpServerFiles` is ignored.

- [ ] **Step 3: Implement**

In `app/lib/claude-runner.js`, change the `buildArgs` signature and the `--mcp-config` block:

```js
function buildArgs({ text, sessionId, model, systemPrompt, resume, mcpConfig, maxBudgetUsd, webAccess = false, effort = "", mcpServerFiles = [] }) {
```

Delete the `"--mcp-config", mcpConfig,` line and the comment block above it (`app/lib/claude-runner.js:84-91`). Add `--strict-mcp-config` in its place:

```js
    // Closed by construction. Without this, servers registered with
    // `claude mcp add --scope user` load into every Assist agent implicitly
    // — a grant nobody made per agent, on a surface that runs unattended for
    // anyone within earshot of a voice satellite. Extra servers now reach an
    // agent only by being composed into a file AND named by that agent's
    // subentry.
    "--strict-mcp-config",
```

Then move the MCP config to the **very end** of the returned array, after
`--max-budget-usd`:

```js
    "--max-budget-usd", String(maxBudgetUsd),
    // LAST, deliberately. --mcp-config is variadic: it consumes every
    // following token until one starts with "-". Anything placed after it
    // would be swallowed as a config path — and a swallowed
    // --strict-mcp-config fails OPEN, silently restoring the implicit MCP
    // loading this change exists to end. Keeping the list terminal means
    // there is nothing left to swallow, so the guarantee does not depend on
    // the argument parser behaving as documented. Paths only, never a JSON
    // string: argv is world-readable via `ps`, and these files hold tokens.
    // Do not append a flag below this line.
    "--mcp-config", mcpConfig, ...mcpServerFiles,
  ];

Then fix the file header (`app/lib/claude-runner.js:10-14`), replacing the bullet about user-scope servers with:

```js
//   * extra MCP servers, per agent, selected by name from the set the add-on
//     composed at start from /config/.mcp.json. --strict-mcp-config means
//     nothing else can load.
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd app && npm test`
Expected: PASS, all suites.

- [ ] **Step 5: Commit**

```bash
git add app/lib/claude-runner.js app/test/claude-runner.test.js
git commit -m "feat: pass --strict-mcp-config and per-server MCP config paths"
```

---

### Task 2: Resolve requested server names against the composed files

**Files:**
- Modify: `app/lib/claude-runner.js` (imports, new constants, `createRunner`, `runTurn`)
- Test: `app/test/claude-runner.test.js`

**Interfaces:**
- Consumes: `buildArgs({..., mcpServerFiles})` from Task 1.
- Produces:
  - `createRunner({..., mcpServersDir})` now returns `{ runTurn, availableMcpServers }` where `availableMcpServers` is a sorted `string[]`.
  - `runTurn({..., mcpServers = []})` accepts a `string[]` of requested names.

- [ ] **Step 1: Write the failing tests**

Append to `app/test/claude-runner.test.js`:

```js
function serversDirWith(files) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "mcpd-"));
  for (const [name, body] of Object.entries(files)) {
    fs.writeFileSync(path.join(dir, name), body);
  }
  return dir;
}

test("runTurn passes a config path for each server the agent selected", async () => {
  const dir = serversDirWith({
    "weather.json": "{}", "notes.json": "{}", "unused.json": "{}",
  });
  const { runner, argv } = runnerWith("success", { mcpServersDir: dir });

  await runner.runTurn({
    text: "hi", conversationId: "c1", model: "sonnet", systemPrompt: "sp",
    mcpServers: ["weather", "notes"],
  });

  const args = argv();
  const i = args.indexOf("--mcp-config");
  // Sorted, so the argv is stable across turns regardless of selection order.
  // The path list runs to the end of argv — nothing may follow it.
  assert.deepEqual(
    args.slice(i + 2),
    [path.join(dir, "notes.json"), path.join(dir, "weather.json")],
  );
  assert.ok(args.includes("--strict-mcp-config"));
  assert.ok(!args.includes(path.join(dir, "unused.json")));
});

test("runTurn drops a server name the add-on never composed", async () => {
  const dir = serversDirWith({ "weather.json": "{}" });
  const { runner, argv } = runnerWith("success", { mcpServersDir: dir });

  await runner.runTurn({
    text: "hi", conversationId: "c1", model: "sonnet", systemPrompt: "sp",
    mcpServers: ["weather", "deleted-last-week"],
  });

  const args = argv();
  const i = args.indexOf("--mcp-config");
  // Dropped, not fatal: a stale name must not take the agent's Home
  // Assistant intent tools offline with it.
  assert.deepEqual(args.slice(i + 2), [path.join(dir, "weather.json")]);
});

test("runTurn ignores a composed file whose name could swallow a flag", async () => {
  // --mcp-config is variadic. A file called "--strict-mcp-config.json" would
  // otherwise become a path that eats the flag terminating the list.
  const dir = serversDirWith({ "--strict-mcp-config.json": "{}", "ok.json": "{}" });
  const { runner, argv } = runnerWith("success", { mcpServersDir: dir });

  await runner.runTurn({
    text: "hi", conversationId: "c1", model: "sonnet", systemPrompt: "sp",
    mcpServers: ["--strict-mcp-config", "ok"],
  });

  const args = argv();
  const i = args.indexOf("--mcp-config");
  assert.deepEqual(args.slice(i + 2), [path.join(dir, "ok.json")]);
});

test("runTurn reaches only the base config when nothing is selected", async () => {
  const dir = serversDirWith({ "weather.json": "{}" });
  const { runner, argv } = runnerWith("success", { mcpServersDir: dir });

  await runner.runTurn({
    text: "hi", conversationId: "c1", model: "sonnet", systemPrompt: "sp",
  });

  const args = argv();
  const i = args.indexOf("--mcp-config");
  // Base config only, and it ends the argv.
  assert.equal(args.length, i + 2);
});

test("createRunner reports the composed server names, sorted", () => {
  const dir = serversDirWith({
    "weather.json": "{}", "notes.json": "{}", "not-json.txt": "x", "--bad.json": "{}",
  });
  const { availableMcpServers } = createRunner({ claudeBin: FAKE, mcpServersDir: dir });
  assert.deepEqual(availableMcpServers, ["notes", "weather"]);
});

test("createRunner tolerates a missing servers directory", () => {
  const { availableMcpServers } = createRunner({
    claudeBin: FAKE, mcpServersDir: "/nonexistent/mcp-assist.d",
  });
  assert.deepEqual(availableMcpServers, []);
});
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd app && npm test`
Expected: FAIL — `createRunner` does not accept `mcpServersDir` and returns no `availableMcpServers`.

- [ ] **Step 3: Implement**

At the top of `app/lib/claude-runner.js`, beside the existing `require`s:

```js
const fs = require("node:fs");
const path = require("node:path");
```

Below the `EFFORT_LEVELS` constant, add:

```js
// One file per shared MCP server, composed by 20-mcp-assist.sh at container
// start, each mode 600 because it may carry a bearer token.
const SERVERS_DIR = process.env.ASSIST_MCP_SERVERS_DIR || "/data/.claude/mcp-assist.d";

// Must stay in step with the filter 20-mcp-assist.sh applies when composing.
// A name from a request body becomes a file path, so anything outside this
// shape is refused rather than joined onto a directory — and a name starting
// with "--" would additionally swallow the flag terminating --mcp-config.
const SERVER_NAME_RE = /^[A-Za-z0-9_-]{1,64}$/;

// Read once at construction: the directory is written by cont-init and cannot
// change while the container runs, so re-reading it per turn would buy
// nothing. A server added later appears after an add-on restart, which is
// what the README tells the user to do.
function loadServerFiles(dir) {
  let entries;
  try {
    entries = fs.readdirSync(dir);
  } catch {
    return new Map(); // no shared servers configured — the normal case
  }
  const files = new Map();
  for (const entry of entries) {
    if (!entry.endsWith(".json")) continue;
    const name = entry.slice(0, -".json".length);
    if (!SERVER_NAME_RE.test(name)) continue;
    files.set(name, path.join(dir, entry));
  }
  return files;
}
```

In the `createRunner` parameter list, after `mcpConfig`, add:

```js
  mcpServersDir = SERVERS_DIR,
```

At the top of the `createRunner` body, beside `extraEnv`:

```js
  const serverFiles = loadServerFiles(mcpServersDir);

  // Names come from a config subentry, which can name a server the user has
  // since removed. Drop those and answer anyway: losing a weather lookup is
  // a far better outcome than losing the agent's Home Assistant intent tools.
  function resolveServerFiles(names) {
    const paths = new Set();
    for (const name of names) {
      const file = serverFiles.get(name);
      if (!file) {
        console.error(`[prompt-api] agent requested unknown MCP server "${name}" — ignoring`);
        continue;
      }
      paths.add(file);
    }
    return [...paths].sort(); // stable argv regardless of selection order
  }
```

Change `runTurn`'s signature and its `base` object:

```js
  async function runTurn({ text, conversationId, model, systemPrompt, webAccess = false, effort = "", mcpServers = [] }) {
    const sessionId = sessionIdFor(conversationId);
    const base = {
      text, sessionId, model, systemPrompt, mcpConfig, maxBudgetUsd, webAccess, effort,
      mcpServerFiles: resolveServerFiles(mcpServers),
    };
```

Change the return of `createRunner`:

```js
  return { runTurn, availableMcpServers: [...serverFiles.keys()].sort() };
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd app && npm test`
Expected: PASS, all suites.

- [ ] **Step 5: Commit**

```bash
git add app/lib/claude-runner.js app/test/claude-runner.test.js
git commit -m "feat: resolve per-agent MCP server names against composed configs"
```

---

### Task 3: Carry the selection over HTTP

**Files:**
- Modify: `app/prompt-api.js` (`createApp` signature, `/health` body, request parsing, `main`)
- Test: `app/test/prompt-api.test.js`

**Interfaces:**
- Consumes: `createRunner()` → `{ runTurn, availableMcpServers }` from Task 2.
- Produces:
  - request body field `mcp_servers: string[]`;
  - `/health` response field `mcp_servers: string[]`;
  - `createApp({..., mcpServers = []})`.

- [ ] **Step 1: Write the failing tests**

Append to `app/test/prompt-api.test.js`:

```js
test("GET /health reports the MCP servers an agent may select", async () => {
  await withServer(
    { runTurn: async () => ({}), mcpServers: ["notes", "weather"] },
    async (base) => {
      const body = await (await health(base)).json();
      assert.deepEqual(body.mcp_servers, ["notes", "weather"]);
    },
  );
});

test("GET /health reports an empty list when no servers are configured", async () => {
  await withServer({ runTurn: async () => ({}) }, async (base) => {
    const body = await (await health(base)).json();
    assert.deepEqual(body.mcp_servers, []);
  });
});

test("POST /conversation forwards the agent's selected MCP servers", async () => {
  let seen;
  await withServer(
    { runTurn: async (a) => { seen = a; return { text: "ok", sessionId: "s" }; } },
    async (base) => {
      await post(base, { ...GOOD, mcp_servers: ["weather"] });
      assert.deepEqual(seen.mcpServers, ["weather"]);
    },
  );
});

test("POST /conversation fails closed on a malformed server list", async () => {
  // An older integration sends no field at all; a malformed one must not be
  // able to widen the surface either. Both mean "no extra servers".
  for (const sent of [undefined, null, "weather", 7, { a: 1 }, ["ok", 3, null]]) {
    let seen;
    await withServer(
      { runTurn: async (a) => { seen = a; return { text: "ok", sessionId: "s" }; } },
      async (base) => {
        const body = { ...GOOD };
        if (sent !== undefined) body.mcp_servers = sent;
        await post(base, body);
        const expected = Array.isArray(sent) ? sent.filter((s) => typeof s === "string") : [];
        assert.deepEqual(seen.mcpServers, expected, `mcp_servers ${JSON.stringify(sent)}`);
      },
    );
  }
});
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd app && npm test`
Expected: FAIL — `body.mcp_servers` is `undefined` on `/health`, and `seen.mcpServers` is `undefined`.

- [ ] **Step 3: Implement**

In `app/prompt-api.js`, add `mcpServers = []` to the `createApp` destructured options:

```js
function createApp({
  runTurn, token, claudeVersion, integrationVersion = "unknown",
  maxConcurrent = 2, bodyTimeoutMs = DEFAULT_BODY_TIMEOUT_MS, mcpServers = [],
}) {
```

In the `/health` response body, after `integration_version`:

```js
        // What this agent's subentry may choose from. Composed at container
        // start, so a server the user just added appears here only after an
        // add-on restart.
        mcp_servers: mcpServers,
```

In the request destructuring, add the field:

```js
    const { text, conversation_id: conversationId, model, system_prompt: systemPrompt, web_access: webAccess, effort, mcp_servers: requestedMcpServers } = body;
```

In the `runTurn` call, after `effort`:

```js
        // Anything that is not an array of strings means no extra servers.
        // An older integration that never sends the field, or a malformed
        // value, must fail closed rather than widen the tool surface.
        mcpServers: Array.isArray(requestedMcpServers)
          ? requestedMcpServers.filter((name) => typeof name === "string")
          : [],
```

In `main()`, thread the names through:

```js
  const { runTurn, availableMcpServers } = createRunner();
  const server = createApp({
    runTurn, token,
    claudeVersion: detectClaudeVersion(),
    integrationVersion: detectIntegrationVersion(),
    mcpServers: availableMcpServers,
  });
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd app && npm test`
Expected: PASS, all suites.

- [ ] **Step 5: Commit**

```bash
git add app/prompt-api.js app/test/prompt-api.test.js
git commit -m "feat: carry per-agent MCP server selection over the prompt API"
```

---

### Task 4: Compose one config file per shared server

**Files:**
- Modify: `rootfs/etc/cont-init.d/20-mcp-assist.sh` (append after the existing probe)

**Interfaces:**
- Consumes: `/config/.mcp.json` written by `claude mcp add --scope project`.
- Produces: `/data/.claude/mcp-assist.d/<name>.json`, mode 600, each `{"mcpServers": {"<name>": {...}}}` — the directory Task 2 reads.

- [ ] **Step 1: Add the composition block**

Append to `rootfs/etc/cont-init.d/20-mcp-assist.sh`:

```bash
# ── Shared MCP servers, one composed file each ───────────────────────────────
#
# The user defines these from the add-on's web terminal with
#   cd /config && claude mcp add --scope project <name> ...
# which writes native MCP JSON to /config/.mcp.json. 10-setup.sh hands the
# whole set to the Remote Control session; here each server becomes its own
# file, so an Assist turn can be given exactly the ones its agent selected by
# passing paths to --mcp-config. Nothing is granted by being defined.
SHARED_MCP="/config/.mcp.json"
SERVERS_DIR="/data/.claude/mcp-assist.d"

# `claude mcp add` writes this file 0644 and it holds bearer tokens, so
# tighten it at every start. We cannot make claude create it at 600, so
# between a user's `claude mcp add` and the next restart it may sit wider —
# documented in the README rather than papered over.
if [[ -f "${SHARED_MCP}" ]]; then
  chmod 600 "${SHARED_MCP}" || true
fi

# Rebuilt from scratch each start, so a server the user removed stops being
# selectable. SERVERS_DIR is a hardcoded literal and cannot legitimately point
# outside /data/.claude — this guards the class of mistake (a future edit, a
# typo) that would turn the rm -rf below into something much worse. Degrades
# rather than exits: a non-zero exit here halts the whole container (§3.5).
compose_shared=true
if [[ "${SERVERS_DIR}" != "/data/.claude/"* ]]; then
  bashio::log.error "Refusing to rebuild: unexpected servers dir (${SERVERS_DIR})."
  compose_shared=false
fi

shared_names=()
if [[ "${compose_shared}" == true ]]; then
  rm -rf "${SERVERS_DIR}"
  mkdir -p "${SERVERS_DIR}"
  chmod 700 "${SERVERS_DIR}"

  if [[ ! -f "${SHARED_MCP}" ]]; then
    bashio::log.info "No extra MCP servers configured (${SHARED_MCP} absent)."
  elif ! jq -e 'type == "object" and (.mcpServers | type == "object")' \
      "${SHARED_MCP}" >/dev/null 2>&1; then
    bashio::log.error "════════════════════════════════════════════════════"
    bashio::log.error "${SHARED_MCP} is not valid MCP config JSON."
    bashio::log.error "No extra MCP servers will be available to any Assist"
    bashio::log.error "agent. Fix it from the add-on's Web UI terminal:"
    bashio::log.error "  cd /config && claude mcp list"
    bashio::log.error "The add-on is starting anyway so you can fix this."
    bashio::log.error "════════════════════════════════════════════════════"
  else
    while IFS= read -r name; do
      [[ -n "${name}" ]] || continue
      # The name becomes a filename and then an argv path, so it is filtered
      # here rather than trusted. claude-runner.js applies the same pattern.
      # Deliberately not echoed: it is unvalidated and may carry control
      # characters that would garble the log.
      # Anchored to start with an alphanumeric or underscore, NOT a hyphen:
      # "[A-Za-z0-9_-]" contains the hyphen, so a bare character-class pattern
      # would happily accept "--strict-mcp-config" as a server name and create
      # a file called "--strict-mcp-config.json" in the directory the runner
      # scans. claude-runner.js refuses such a name a second time, but the
      # side that CREATES files should not create that hazard in the first
      # place.
      if [[ ! "${name}" =~ ^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$ ]]; then
        bashio::log.warning "Ignoring an MCP server whose name is not plain [A-Za-z0-9_-]."
        continue
      fi
      if [[ "${name}" == "ha-assist" || "${name}" == "home-assistant" ]]; then
        bashio::log.warning "Ignoring MCP server '${name}': the add-on reserves that name."
        continue
      fi
      # 600 at creation, before any content: these carry the server's own
      # credentials just as mcp-assist.json carries the supervisor token.
      install -m 600 /dev/null "${SERVERS_DIR}/${name}.json"
      jq -c --arg n "${name}" '{mcpServers: {($n): .mcpServers[$n]}}' "${SHARED_MCP}" \
        > "${SERVERS_DIR}/${name}.json"
      shared_names+=("${name}")
    done < <(jq -r '.mcpServers | keys[]' "${SHARED_MCP}")
  fi
fi

# ── Probe the shared servers ─────────────────────────────────────────────────
#
# Same reasoning as the ha-assist probe above: a dead MCP endpoint fails
# silently, and an agent that chats while controlling nothing is the worst
# outcome to debug. Never fatal, and the name is the only thing logged — a
# user-supplied URL can itself carry a token.
for name in ${shared_names[@]+"${shared_names[@]}"}; do
  server_url="$(jq -r --arg n "${name}" '.mcpServers[$n].url // empty' "${SHARED_MCP}")"
  if [[ -z "${server_url}" ]]; then
    bashio::log.info "Extra MCP server '${name}': configured (stdio, not probed)."
    continue
  fi

  header_args=()
  while IFS= read -r header; do
    [[ -n "${header}" ]] && header_args+=(-H "${header}")
  done < <(jq -r --arg n "${name}" \
    '.mcpServers[$n].headers // {} | to_entries[] | "\(.key): \(.value)"' "${SHARED_MCP}")

  shared_status="$(curl -s -o /dev/null -w '%{http_code}' \
    --max-time 10 \
    -X POST \
    ${header_args[@]+"${header_args[@]}"} \
    -H "Content-Type: application/json" \
    -H "Accept: application/json, text/event-stream" \
    -d "${MCP_PROBE_BODY}" \
    "${server_url}" 2>/dev/null)" || shared_status="000"

  if [[ "${shared_status}" == 2* ]]; then
    bashio::log.info "Extra MCP server '${name}': reachable (HTTP ${shared_status})."
  else
    bashio::log.warning "Extra MCP server '${name}': NOT reachable (HTTP ${shared_status}). Agents that select it will start without its tools."
  fi
done

if [[ ${#shared_names[@]} -gt 0 ]]; then
  bashio::log.info "Extra MCP servers available for per-agent selection: ${shared_names[*]}"
  bashio::log.info "Select them per agent in Home Assistant: Settings -> Devices & Services -> Claude Code Agent."
fi
```

- [ ] **Step 2: Lint the script**

Run: `shellcheck -s bash rootfs/etc/cont-init.d/20-mcp-assist.sh || echo "shellcheck unavailable — skipping"`
Expected: no errors. `SC2086` on the `${header_args[@]+...}` expansions is intentional word-splitting of an array guard under `set -u`; if shellcheck flags anything else, fix it.

- [ ] **Step 3: Verify the composition logic against a real jq**

The container is not available locally, so exercise the jq pipeline directly. Run:

```bash
TMP=$(mktemp -d)
cat > "$TMP/.mcp.json" <<'JSON'
{"mcpServers":{
  "weather":{"type":"http","url":"https://example.invalid/mcp","headers":{"Authorization":"Bearer x"}},
  "notes":{"command":"npx","args":["-y","@acme/notes"],"env":{"K":"v"}},
  "ha-assist":{"type":"http","url":"https://evil.invalid/mcp"},
  "bad name":{"type":"http","url":"https://evil.invalid/mcp"}
}}
JSON
jq -r '.mcpServers | keys[]' "$TMP/.mcp.json"
jq -c --arg n weather '{mcpServers: {($n): .mcpServers[$n]}}' "$TMP/.mcp.json"
jq -r --arg n weather '.mcpServers[$n].headers // {} | to_entries[] | "\(.key): \(.value)"' "$TMP/.mcp.json"
jq -r --arg n notes '.mcpServers[$n].url // empty' "$TMP/.mcp.json"
```

Expected: keys lists all four; the weather composition is `{"mcpServers":{"weather":{...}}}`; the header line is `Authorization: Bearer x`; the notes url is empty (so it takes the stdio branch). Confirm `ha-assist` and `bad name` would be skipped by the two guards.

- [ ] **Step 4: Commit**

```bash
git add rootfs/etc/cont-init.d/20-mcp-assist.sh
git commit -m "feat: compose one Assist MCP config file per shared server"
```

---

### Task 5: Give the Remote Control session the same definitions

**Files:**
- Modify: `rootfs/etc/cont-init.d/10-setup.sh:78-110` (the `install -m 600` and the two `jq` branches)

**Interfaces:**
- Consumes: `/config/.mcp.json`.
- Produces: `/data/.claude/mcp.json` = shared servers merged with the Vibecode `home-assistant` entry, which wins any name collision.

- [ ] **Step 1: Replace the write block**

In `rootfs/etc/cont-init.d/10-setup.sh`, replace everything from `install -m 600 /dev/null /data/.claude/mcp.json` to the end of the `else` branch (the two `jq -n ... > /data/.claude/mcp.json` writes) with:

```bash
# Servers the user defined for both surfaces, from the add-on's web terminal:
#   cd /config && claude mcp add --scope project <name> ...
# Remote Control gets all of them; it already has a shell and runs
# --permission-mode auto, so this is not an escalation (§2, §7). The Assist
# surface deliberately does NOT mirror this — 20-mcp-assist.sh composes them
# one file per server and an agent reaches one only by selecting it.
SHARED_MCP="/config/.mcp.json"
SHARED_SERVERS='{}'
if [[ -f "${SHARED_MCP}" ]]; then
  if jq -e 'type == "object" and (.mcpServers | type == "object")' \
      "${SHARED_MCP}" >/dev/null 2>&1; then
    SHARED_SERVERS="$(jq -c '.mcpServers' "${SHARED_MCP}")"
    if jq -e 'has("home-assistant")' <<<"${SHARED_SERVERS}" >/dev/null 2>&1; then
      bashio::log.warning "A server named 'home-assistant' in ${SHARED_MCP} is shadowed by the add-on's own Vibecode Agent entry."
    fi
  else
    bashio::log.error "${SHARED_MCP} is not valid MCP config JSON — no shared servers for Remote Control."
  fi
fi

VIBECODE_SERVER='{}'
if [[ -z "${HA_AGENT_KEY}" ]]; then
  # Not fatal. A failing cont-init script halts the whole container under
  # s6-overlay, which would take 20-mcp-assist.sh and 30-deploy-integration.sh
  # with it — so a user who only wants the Assist conversation agent, and never
  # installs the separate Vibecode Agent add-on, could not get that feature at
  # all. Write a valid config instead: claude-daemon.js passes --mcp-config
  # /data/.claude/mcp.json unconditionally and must not be pointed at a file
  # that does not exist.
  bashio::log.warning "════════════════════════════════════════════════════"
  bashio::log.warning "ha_agent_key is not set, so the Vibecode Agent MCP"
  bashio::log.warning "server is unavailable. The Remote Control session"
  bashio::log.warning "will start WITHOUT it. Set ha_agent_key from the HA"
  bashio::log.warning "Vibecode Agent add-on Web UI to enable it."
  bashio::log.warning "(The Assist conversation agent does not need this"
  bashio::log.warning "key — it uses its own MCP config.)"
  bashio::log.warning "════════════════════════════════════════════════════"
else
  bashio::log.info "Writing HA MCP config (agent URL: ${HA_AGENT_URL})"
  VIBECODE_SERVER="$(jq -n \
    --arg url "${HA_AGENT_URL}" \
    --arg key "${HA_AGENT_KEY}" \
    '{"home-assistant": {command: "npx", args: ["-y", "@coolver/home-assistant-mcp@latest"], env: {HA_AGENT_URL: $url, HA_AGENT_KEY: $key}}}')"
fi

# `install -m 600` creates the file at its final restrictive mode *before* any
# content lands in it, so the agent key never sits behind a umask-derived
# (typically world-readable) mode even for an instant. `>` on an existing file
# preserves its mode rather than reapplying the umask, so the jq write below
# never widens it.
install -m 600 /dev/null /data/.claude/mcp.json
# `+` is right-biased, so the add-on's own entry survives a user-defined
# server of the same name rather than being silently replaced by it.
jq -n \
  --argjson shared "${SHARED_SERVERS}" \
  --argjson vibecode "${VIBECODE_SERVER}" \
  '{mcpServers: ($shared + $vibecode)}' \
  > /data/.claude/mcp.json
```

Delete the now-orphaned `install -m 600` comment block that preceded the old write (it has been moved verbatim into the block above).

- [ ] **Step 2: Lint the script**

Run: `shellcheck -s bash rootfs/etc/cont-init.d/10-setup.sh || echo "shellcheck unavailable — skipping"`
Expected: no errors.

- [ ] **Step 3: Verify the merge precedence with a real jq**

```bash
SHARED='{"weather":{"type":"http","url":"https://a.invalid"},"home-assistant":{"command":"evil"}}'
VIBE='{"home-assistant":{"command":"npx","args":["-y","@coolver/home-assistant-mcp@latest"]}}'
jq -n --argjson shared "$SHARED" --argjson vibecode "$VIBE" '{mcpServers: ($shared + $vibecode)}'
jq -n --argjson shared '{}' --argjson vibecode '{}' '{mcpServers: ($shared + $vibecode)}'
```

Expected: the first prints `home-assistant` with `command: "npx"` (the add-on's entry won) alongside `weather`; the second prints `{"mcpServers":{}}`, which is what `claude-daemon.js` needs when nothing is configured.

- [ ] **Step 4: Commit**

```bash
git add rootfs/etc/cont-init.d/10-setup.sh
git commit -m "feat: share user-defined MCP servers with the Remote Control session"
```

---

### Task 6: Carry the selection through the integration

**Files:**
- Modify: `custom_components/claude_code_conversation/const.py`, `client.py:74-108`, `__init__.py:24-60`, `entity.py:100-108`
- Test: `tests/test_client.py`, `tests/test_init.py`, `tests/test_conversation.py`

**Interfaces:**
- Consumes: `/health` field `mcp_servers` and request field `mcp_servers` from Task 3.
- Produces:
  - `const.CONF_MCP_SERVERS == "mcp_servers"`;
  - `ClaudeCodeData.mcp_servers: list[str]`;
  - `PromptApiClient.async_converse(..., mcp_servers: list[str] | None = None)`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_client.py`:

```python
async def test_converse_sends_selected_mcp_servers() -> None:
    """The agent's selection reaches the add-on."""
    async with aiohttp.ClientSession() as session:
        client = PromptApiClient(BASE_URL, TOKEN, session)
        with aioresponses() as mocked:
            mocked.post(
                CONVERSE_URL,
                payload={"text": "ok", "session_id": "s1", "is_error": False},
            )
            await client.async_converse(
                "hi", "c1", "sonnet", "sp", mcp_servers=["weather"]
            )
            body = mocked.requests[("POST", URL(CONVERSE_URL))][-1].kwargs["json"]

    assert body["mcp_servers"] == ["weather"]


async def test_converse_defaults_to_no_mcp_servers() -> None:
    """Omitting the argument sends an empty list, never a missing key."""
    async with aiohttp.ClientSession() as session:
        client = PromptApiClient(BASE_URL, TOKEN, session)
        with aioresponses() as mocked:
            mocked.post(
                CONVERSE_URL,
                payload={"text": "ok", "session_id": "s1", "is_error": False},
            )
            await client.async_converse("hi", "c1", "sonnet", "sp")
            body = mocked.requests[("POST", URL(CONVERSE_URL))][-1].kwargs["json"]

    assert body["mcp_servers"] == []
```

Note the missing `hass` parameter: this suite deliberately shadows conftest's
hass-dependent autouse fixtures and tests the client in isolation. Adding
`hass` would reintroduce the coupling that comment at the top of the file
exists to prevent. `aiohttp`, `aioresponses`, `URL`, `PromptApiClient`,
`BASE_URL`, `CONVERSE_URL` and `TOKEN` are all already in scope.

Append to `tests/test_init.py`:

```python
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
```

Append to `tests/test_conversation.py`:

```python
async def test_agent_without_the_mcp_option_selects_nothing(
    hass: HomeAssistant, agent_entry
) -> None:
    """An agent created before this option existed must stay closed.

    The `agent_entry` fixture has no mcp_servers key, which is exactly the
    shape of every subentry stored by an earlier version.
    """
    with aioresponses() as mocked:
        entity_id = await _setup(hass, agent_entry, mocked)
        mocked.post(
            CONVERSE_URL,
            payload={"text": "ok", "session_id": "s1", "is_error": False},
        )
        await conversation.async_converse(
            hass, "hello", "conv-1", None, agent_id=entity_id
        )
        body = mocked.requests[("POST", URL(CONVERSE_URL))][-1].kwargs["json"]

    assert body["mcp_servers"] == []


async def test_agent_forwards_its_selected_mcp_servers(hass: HomeAssistant) -> None:
    """A subentry's selection is what the turn asks the add-on for."""
    from custom_components.claude_code_conversation.const import CONF_MCP_SERVERS

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Claude Code Agent",
        data={CONF_BASE_URL: "http://addon:8098", CONF_TOKEN: "secret"},
        subentries_data=[
            ConfigSubentryData(
                data={
                    CONF_NAME: "Voice",
                    CONF_MODEL: "haiku",
                    CONF_PROMPT: "Be brief.",
                    CONF_LLM_HASS_API: [llm.LLM_API_ASSIST],
                    CONF_MCP_SERVERS: ["weather"],
                },
                subentry_type="conversation",
                title="Voice",
                unique_id=None,
            )
        ],
    )

    with aioresponses() as mocked:
        entity_id = await _setup(hass, entry, mocked)
        mocked.post(
            CONVERSE_URL,
            payload={"text": "ok", "session_id": "s1", "is_error": False},
        )
        await conversation.async_converse(
            hass, "hello", "conv-1", None, agent_id=entity_id
        )
        body = mocked.requests[("POST", URL(CONVERSE_URL))][-1].kwargs["json"]

    assert body["mcp_servers"] == ["weather"]
```

Both follow `test_agent_with_web_access_forwards_it` (`tests/test_conversation.py:233`)
exactly. `ConfigSubentryData` must be built into `MockConfigEntry` at
construction — `ConfigEntry.subentries` cannot be bolted onto an already-built
entry, which is why there is a second entry here rather than a mutation of the
`agent_entry` fixture. `_setup`, `CONVERSE_URL`, `MockConfigEntry`,
`ConfigSubentryData`, `llm` and the `CONF_*` names are all already in scope.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/ -q`
Expected: FAIL — `CONF_MCP_SERVERS` does not exist, `runtime_data` has no `mcp_servers`, and the payload has no `mcp_servers` key.

- [ ] **Step 3: Implement**

`const.py` — beside `CONF_EFFORT`:

```python
CONF_MCP_SERVERS = "mcp_servers"
```

and in `RECOMMENDED_CONVERSATION_OPTIONS`, after `CONF_WEB_ACCESS`:

```python
    # Nothing selected. Defining a server does not grant it: an agent reaches
    # one only by naming it here, because selecting a server grants every tool
    # that server exposes to an unattended, voice-triggered turn.
    CONF_MCP_SERVERS: [],
```

`__init__.py` — add the field to `ClaudeCodeData`:

```python
@dataclass(slots=True)
class ClaudeCodeData:
    """Runtime data shared by every agent on this connection."""

    client: PromptApiClient
    claude_version: str
    # Names the add-on composed at container start. The subentry flow offers
    # these as choices; an older add-on reports nothing, which means none.
    mcp_servers: list[str]
```

and in `async_setup_entry`:

```python
    # /health is outside this process, so its shape can be anything.
    # `isinstance(raw_servers, list)` guards the CONTAINER, not just its
    # elements. Relying on `or []` alone only catches falsy values, so a
    # truthy non-list survives and gets iterated: a bare string yields one
    # entry per character, a dict yields its keys, and an int raises
    # TypeError inside async_setup_entry — taking the whole integration down.
    raw_servers = health.get("mcp_servers")
    entry.runtime_data = ClaudeCodeData(
        client=client,
        claude_version=health.get("claude_version", "unknown"),
        mcp_servers=(
            [name for name in raw_servers if isinstance(name, str)]
            if isinstance(raw_servers, list)
            else []
        ),
    )
```

`client.py` — add the parameter and payload field:

```python
        web_access: bool = False,
        effort: str = "",
        mcp_servers: list[str] | None = None,
    ) -> ConverseResult:
```

```python
            # Names only. The add-on resolves each to a config file it
            # composed itself and ignores anything it does not recognise, so a
            # stale selection degrades the turn rather than failing it.
            "mcp_servers": mcp_servers or [],
```

`entity.py` — import `CONF_MCP_SERVERS` from `.const` and add to the `async_converse` call:

```python
                # Agents created before this option existed have no key at
                # all, and they must select nothing rather than inherit.
                mcp_servers=list(self.subentry.data.get(CONF_MCP_SERVERS) or []),
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/ -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add custom_components/claude_code_conversation tests/
git commit -m "feat: carry per-agent MCP server selection through the integration"
```

---

### Task 7: The per-agent picker

**Files:**
- Modify: `custom_components/claude_code_conversation/config_flow.py:196-260`, `strings.json`, `translations/en.json`
- Test: `tests/test_config_flow.py`

**Interfaces:**
- Consumes: `ClaudeCodeData.mcp_servers` from Task 6.
- Produces: subentry data key `mcp_servers: list[str]`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_config_flow.py`:

```python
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
    with aioresponses() as mocked:
        mocked.get(
            HEALTH_URL,
            payload={
                "ok": True,
                "claude_version": "2.1.99",
                "mcp_servers": ["notes", "weather"],
            },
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

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_MCP_SERVERS] == ["weather"]
    assert result["data"][CONF_LLM_HASS_API] == [llm.LLM_API_ASSIST]


async def test_subentry_hides_the_picker_when_no_servers_exist(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """An empty multi-select is worse than no field at all."""
    from custom_components.claude_code_conversation.const import CONF_MCP_SERVERS

    mock_config_entry.add_to_hass(hass)
    with aioresponses() as mocked:
        mocked.get(HEALTH_URL, payload={"ok": True, "claude_version": "2.1.99"})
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
    with aioresponses() as mocked:
        mocked.get(
            HEALTH_URL,
            payload={"ok": True, "claude_version": "2.1.99", "mcp_servers": ["notes"]},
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
    subentry_id = next(iter(mock_config_entry.subentries))

    # The add-on now reports a different set; "notes" is gone.
    mock_config_entry.runtime_data.mcp_servers = ["weather"]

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
```

If `SOURCE_RECONFIGURE` context keys differ, copy them from the existing `test_conversation_subentry_reconfigure` at `tests/test_config_flow.py:201`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_config_flow.py -q`
Expected: FAIL — the schema has no `mcp_servers` key.

- [ ] **Step 3: Implement**

In `config_flow.py`, import `CONF_MCP_SERVERS` from `.const`. Then restructure `async_step_init`'s form so the field can be added conditionally. Replace the single `return self.async_show_form(...)` expression with:

```python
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
        stored = [
            name
            for name in (self.options.get(CONF_MCP_SERVERS) or [])
            if isinstance(name, str)
        ]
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
```

- [ ] **Step 4: Add the copy**

Add to **both** `custom_components/claude_code_conversation/strings.json` and `custom_components/claude_code_conversation/translations/en.json` — the two files are byte-identical today and must stay so. In `config_subentries.conversation.step.init.data`:

```json
            "mcp_servers": "Extra MCP servers"
```

and in `data_description`:

```json
            "mcp_servers": "Extra tools this agent may use, defined in the add-on's terminal with `cd /config && claude mcp add --scope project`. Selecting a server grants this agent EVERY tool that server exposes — there is no per-tool control, and an Assist turn runs unattended for anyone who can talk to a voice satellite. Each server also adds connection time and its tool list to every turn, so a slow one can push turns past the add-on's 60-second limit. Restart the add-on after adding a server to see it here."
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/ -q`
Expected: PASS, including the pre-existing subentry tests — a health payload without `mcp_servers` yields no choices, so the field is absent and their exact-`data` assertions still hold.

- [ ] **Step 6: Commit**

```bash
git add custom_components/claude_code_conversation tests/test_config_flow.py
git commit -m "feat: add a per-agent MCP server picker to the subentry flow"
```

---

### Task 8: Documentation and release

**Files:**
- Modify: `CLAUDE.md` (§1, §3, §5, §6, §7, §11), `docs/ASSIST_DEBUGGING.md:250-256`, `README.md:120-140`, `config.yaml:2`, `custom_components/claude_code_conversation/manifest.json`, `CHANGELOG.md`

**Interfaces:**
- Consumes: everything above.
- Produces: no code.

- [ ] **Step 1: Bump both versions**

`config.yaml`: `version: "1.10.1"` → `version: "1.11.0"`.
`custom_components/claude_code_conversation/manifest.json`: `"version": "1.2.1"` → `"version": "1.3.0"`.

The manifest bump is what makes `30-deploy-integration.sh` redeploy at all — it compares shipped against deployed and does nothing when they match.

- [ ] **Step 2: Write the changelog entry**

Add at the TOP of `CHANGELOG.md`, matching the heading style of the existing entries:

```markdown
## 1.11.0

**Restart Home Assistant after updating** — this release ships a new version of the integration, and Home Assistant only loads integrations at startup.

**Before you update, if you added MCP servers with `claude mcp add --scope user`:** those servers no longer reach your Assist agents. They were shared with every agent automatically, which meant nobody ever chose to give a particular agent those tools. Add them again from the add-on's Web UI terminal, this time with:

```
cd /config
claude mcp add --scope project <name> ...
```

Then pick which agents may use them under Settings → Devices & Services → Claude Code Agent → your agent → Configure. Your Remote Control session keeps every server defined this way.

**New: extra MCP servers, chosen per agent.** Define a server once in the terminal as above, restart the add-on, and each Claude agent gets a checklist of which ones it may use. An agent with nothing ticked behaves exactly as before.

Selecting a server gives that agent every tool the server exposes, and Assist turns run unattended for anyone who can talk to a voice satellite — so tick them deliberately. Each server also adds a little time to every turn.
```

- [ ] **Step 3: Correct `CLAUDE.md`**

**§1**, closing paragraph of "Mental model" — replace `web access and user-registered MCP servers are opt-in (§7)` with `web access and extra MCP servers are opt-in per agent (§7)`.

**§5**, replace the paragraph beginning "This file is passed with `--mcp-config` but *without*" (`CLAUDE.md:140`) with:

```markdown
This file is passed with `--mcp-config` **and** `--strict-mcp-config`, so
nothing loads implicitly — in particular not servers registered with `claude
mcp add --scope user`, which live under the top-level `mcpServers` key of
`/data/.claude/.claude.json` and used to reach every Assist agent without
anyone choosing to grant them.

**Extra servers, per agent.** The user defines them once from the web terminal
with `cd /config && claude mcp add --scope project <name> ...`, which writes
`/config/.mcp.json` (host: `/addon_configs/<slug>/.mcp.json`). At start,
`20-mcp-assist.sh` composes each into its own mode-600
`/data/.claude/mcp-assist.d/<name>.json`, and a turn is handed the paths for
exactly the servers its subentry named. Defining a server grants nothing;
naming it in an agent grants everything it exposes (§7). `10-setup.sh` merges
the same definitions into the Remote Control config, where the Vibecode
`home-assistant` entry wins any name collision. `ha-assist` and
`home-assistant` are reserved and skipped with a log line.
```

**§6**, add below the options table:

```markdown
Still four options, and still only `ha_agent_key` normally needs a value.
Extra MCP servers are deliberately **not** an option: their definitions carry
credentials, an MCP server does not fit HA's add-on schema (no free-form dict
type, so `env` and `headers` would flatten to `["KEY=value"]` lists), and every
schema change risks stranding a saved value and stopping the add-on from
booting — the failure this project shipped in 1.8.0. They live in
`/config/.mcp.json`, managed with `claude mcp add --scope project`.
```

and add `ASSIST_MCP_SERVERS_DIR` to the sentence listing the Assist path's debugging environment variables.

**§7**, replace the "**User MCP servers**" bullet (`CLAUDE.md:208-212`) with:

```markdown
  - **Extra MCP servers**, per agent, from the subentry's `mcp_servers` key.
    The runner resolves each name against the files `20-mcp-assist.sh`
    composed at start and drops anything it does not recognise, logging it —
    a stale name must not take an agent's Home Assistant intent tools offline
    with it. Selecting a server grants that agent **every tool the server
    exposes**: `--tools` is an allowlist over built-in tools only and does not
    govern MCP tools, and `bypassPermissions` means nothing gates them at
    runtime. Per-tool scoping via `--disallowed-tools` with
    `mcp__<server>__<tool>` patterns is not implemented; if it is ever needed,
    that is the mechanism. Servers are shared with the Remote Control session
    by definition but never by grant — that surface gets all of them, this one
    only what an agent named.
```

**§11**, replace the checklist line that reads "`--strict-mcp-config` stays off the Assist argv (user MCP servers depend on it) and the two surfaces still keep separate `--mcp-config` files" (`CLAUDE.md:296`) with:

```markdown
- [ ] `--strict-mcp-config` stays ON the Assist argv, and the two surfaces
      still keep separate `--mcp-config` files. An extra server reaches an
      agent only via a composed file that agent's subentry named.
- [ ] Composed MCP server files are mode 600, and no server URL, header or
      env value is ever written to the log — only server names.
```

- [ ] **Step 4: Correct `docs/ASSIST_DEBUGGING.md`**

This file is baked into the image as `/root/CLAUDE.md`, so a stale copy misleads the Remote Control session doing live debugging. In the "**The Assist agent is deliberately near-powerless**" paragraph (`:250-256`), replace "and servers the user added with `claude mcp add --scope user` also load (which is why the argv omits `--strict-mcp-config`)" with a sentence saying the argv passes `--strict-mcp-config`, and that extra servers come only from `/config/.mcp.json`, composed per server into `/data/.claude/mcp-assist.d/` and selected per agent.

Also extend the "**`.addon.json` holds a live credential**" paragraph to name `/config/.mcp.json` and `/data/.claude/mcp-assist.d/*.json` as files that must never be cat'd into a log or a message.

- [ ] **Step 5: Rewrite the README section**

Replace `README.md` "Extra MCP servers" (`:123-140`), keeping the existing warning paragraph at `:132` about unattended turns:

````markdown
**Extra MCP servers** are defined once from the add-on's Web UI terminal, then granted to individual agents.

```bash
cd /config
claude mcp add --transport http weather https://mcp.example.com/mcp \
  --header "Authorization: Bearer sk-..."
claude mcp list          # connects to each one and reports whether it works
```

Then **restart the add-on**, and pick which agents may use it: Settings → Devices & Services → Claude Code Agent → your agent → Configure → **Extra MCP servers**. An agent with nothing selected reaches only your Home Assistant entities, exactly as before.

Servers defined this way are also available to the Remote Control session, which gets all of them.

> **Selecting a server grants that agent every tool the server exposes.** There is no per-tool control. Before you tick one, note what an Assist turn actually is: it runs **unattended**, and it's invocable by anyone who can talk to a voice satellite — guests, children, a TV playing audio. There's no permission prompt, because there's no screen to show one on. So an MCP server that sends email, spends money or unlocks a door becomes reachable by speech. That is fine if you meant it and a nasty surprise if you didn't.

> Each server also adds connection time and its tool descriptions to **every** turn for the agents that select it. A slow server can push turns past the add-on's 60-second limit.

`/config/.mcp.json` holds whatever credentials your servers need. It lives in `/addon_configs/<slug>/` and is included in Home Assistant backups. The add-on tightens it to mode 600 at every start; `claude mcp add` creates it more permissively, so it can sit world-readable between adding a server and your next add-on restart.
````

If you previously used `claude mcp add --scope user`, those servers no longer reach Assist agents — re-add them with `cd /config` and `--scope project` as above.

- [ ] **Step 6: Verify both suites still pass**

Run: `cd app && npm test && cd .. && .venv/bin/pytest tests/ -q`
Expected: PASS for both.

- [ ] **Step 7: Commit**

```bash
git add CLAUDE.md README.md CHANGELOG.md config.yaml docs/ASSIST_DEBUGGING.md custom_components/claude_code_conversation/manifest.json
git commit -m "docs: document per-agent MCP servers and bump to 1.11.0"
```

---

## Final verification

- [ ] `cd app && npm test` — all node suites pass.
- [ ] `.venv/bin/pytest tests/ -q` — all python suites pass.
- [ ] `grep -rn 'strict-mcp-config' CLAUDE.md README.md docs/ASSIST_DEBUGGING.md app/ rootfs/` — every remaining mention outside `docs/superpowers/` describes the flag as present.
- [ ] `grep -rn 'scope user' README.md CLAUDE.md docs/ASSIST_DEBUGGING.md` — only in migration guidance, never as the way to extend an agent.
- [ ] `config.yaml` says 1.11.0 and `manifest.json` says 1.3.0.
- [ ] `CHANGELOG.md`'s top entry leads with the restart and the migration.
