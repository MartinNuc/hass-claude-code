"use strict";
// Spawns `claude -p` for one Assist turn and normalises the result.
//
// The Assist session is deliberately narrow: --tools "" removes every built-in
// tool, so by default the whole capability surface is Home Assistant's own
// intents. There is no deny-list to keep in sync as Claude Code grows new
// tools — an empty allow-list is closed by construction.
//
// Two capabilities can be added on top, both off unless asked for:
//   * web access, per agent, via WEB_TOOLS below;
//   * extra MCP servers, per agent, selected by name from the set the add-on
//     composed at start from /config/.mcp.json. --strict-mcp-config means
//     nothing else can load.
//
// Everything here runs unattended: an Assist turn has no human to answer a
// permission prompt, and it is invocable by anyone who can speak to a voice
// satellite. That is why the code-running tools stay out permanently.

const fs = require("node:fs");
const path = require("node:path");
const { spawn } = require("child_process");
const { sessionIdFor, SessionTracker } = require("./session-map.js");

// Hardcoded, never assembled from caller input: a bug or a bad request upstream
// must not be able to turn "web access" into Bash. Adding a code-running tool
// here would mean running it unattended at the request of anyone who can talk
// to a voice satellite — see the header.
const WEB_TOOLS = "WebSearch,WebFetch";

// Accepted by `claude --effort`. An unrecognised value only makes claude warn
// and fall back, so this list exists to keep junk out of the argv rather than
// to prevent a failure. Anything not in it means the flag is omitted entirely,
// which leaves claude's own default in charge — the behaviour every agent had
// before this option existed.
const EFFORT_LEVELS = new Set(["low", "medium", "high", "xhigh", "max"]);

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
    if (!SERVER_NAME_RE.test(name) || name.startsWith("-")) continue;
    files.set(name, path.join(dir, entry));
  }
  return files;
}

const RESUME_MISSING_RE = /No conversation found with session ID/i;
const SESSION_IN_USE_RE = /Session ID .* is already in use/i;

function isResultEnvelope(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value)
    && value.type === "result";
}

// The text to speak back. `result` is not always a usable string: on a budget
// stop claude reports subtype "error_max_budget_usd" with `result: null`, and
// answering an Assist turn with silence tells the user nothing. Synthesise a
// short line carrying the subtype so they get something they can act on.
function resultText(envelope) {
  if (typeof envelope.result === "string" && envelope.result.trim()) {
    return envelope.result;
  }
  if (envelope.is_error) {
    return `Claude stopped: ${envelope.subtype || "unknown error"}`;
  }
  return "";
}

class ClaudeError extends Error {
  constructor(code, message) {
    super(message);
    this.name = "ClaudeError";
    this.code = code; // "timeout" | "resume_missing" | "session_in_use" | "failed"
  }
}

function buildArgs({ text, sessionId, model, systemPrompt, resume, mcpConfig, maxBudgetUsd, webAccess = false, effort = "", mcpServerFiles = [] }) {
  return [
    ...(EFFORT_LEVELS.has(effort) ? ["--effort", effort] : []),
    "-p", text,
    "--output-format", "json",
    "--model", model,
    resume ? "--resume" : "--session-id", sessionId,
    "--system-prompt", systemPrompt,
    // Record the prompt once per conversation and reuse it on resume: cheaper,
    // and keeps every turn of one conversation on identical instructions.
    //
    // Real consequence, per `claude --help`: an existing snapshot record is
    // reused *verbatim* on resume. Home Assistant regenerates the system
    // prompt every turn — it carries "Current time is ..." and the current
    // exposed-entity list — but from turn 2 onward claude keeps turn 1's copy.
    // Bounded by HA's ~5 minute conversation TTL (a new conversation_id means
    // a new session and a fresh snapshot), so a stale clock or a just-exposed
    // entity self-corrects within minutes. Acceptable, but not obvious.
    "--system-prompt-snapshot", "on",
    "--tools", webAccess ? WEB_TOOLS : "",
    "--permission-mode", "bypassPermissions",
    "--setting-sources", "",
    "--disable-slash-commands",
    "--max-budget-usd", String(maxBudgetUsd),
    // Closed by construction. Without this, servers registered with
    // `claude mcp add --scope user` load into every Assist agent implicitly
    // — a grant nobody made per agent, on a surface that runs unattended for
    // anyone within earshot of a voice satellite. Extra servers now reach an
    // agent only by being composed into a file AND named by that agent's
    // subentry.
    "--strict-mcp-config",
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
}

function createRunner({
  tracker = new SessionTracker(),
  spawnFn = spawn,
  timeoutMs = Number(process.env.ASSIST_TIMEOUT_MS || 60000),
  claudeBin = process.env.CLAUDE_BIN || "claude",
  workspace = process.env.ASSIST_WORKSPACE || "/data/assist-workspace",
  mcpConfig = process.env.ASSIST_MCP_CONFIG || "/data/.claude/mcp-assist.json",
  maxBudgetUsd = process.env.ASSIST_MAX_BUDGET_USD || "0.50",
  env = {},
  mcpServersDir = SERVERS_DIR,
} = {}) {
  const extraEnv = () => (typeof env === "function" ? env() : env);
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

  function spawnOnce(args) {
    return new Promise((resolve, reject) => {
      const child = spawnFn(claudeBin, args, {
        cwd: workspace,
        env: {
          ...process.env,
          HOME: "/root",
          // Claude Code refuses --permission-mode bypassPermissions when it is
          // running as root: "cannot be used with root/sudo privileges for
          // security reasons", the same guard that blocks
          // --dangerously-skip-permissions. The add-on container is uid 0 and
          // that is not ours to change, so without this every Assist turn dies
          // before it starts. Observed on claude 2.1.261; older builds did not
          // apply the guard to bypassPermissions, which is why this surfaced
          // as a sudden regression rather than at first run.
          //
          // Declaring the sandbox is accurate here, not a way around the
          // check. buildArgs spawns this process with --tools "" and
          // --strict-mcp-config: no shell, no file access, no web, nothing but
          // HA's own intent tools. The capability the guard exists to protect
          // is already absent. The Remote Control session, which does have a
          // shell, runs --permission-mode auto in a different process and
          // never sees this variable.
          IS_SANDBOX: "1",
          ...extraEnv(),
        },
        // Own process group, so the timeout can kill claude *and* the MCP
        // subprocesses it started rather than orphaning them.
        detached: true,
        stdio: ["ignore", "pipe", "pipe"],
      });

      let stdout = "";
      let stderr = "";
      let settled = false;

      const timer = setTimeout(() => {
        settled = true;
        try { process.kill(-child.pid, "SIGKILL"); } catch { /* already gone */ }
        reject(new ClaudeError("timeout", `claude exceeded ${timeoutMs}ms`));
      }, timeoutMs);

      child.stdout.on("data", (d) => { stdout += d; });
      child.stderr.on("data", (d) => { stderr += d; });

      child.on("error", (err) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        reject(new ClaudeError("failed", `could not start claude: ${err.message}`));
      });

      child.on("close", (code) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);

        let envelope = null;
        let parsed = false;
        try {
          envelope = JSON.parse(stdout);
          parsed = true;
        } catch { /* not JSON — handled per exit code below */ }

        if (code === 0) {
          if (parsed) return resolve(envelope);
          return reject(new ClaudeError("failed", `unparseable claude output: ${stdout.slice(0, 200)}`));
        }

        // Non-zero exit. Session recovery is decided from stderr *first*: those
        // two conditions are retryable with the opposite session flag, and a
        // result envelope on stdout must not mask them.
        if (RESUME_MISSING_RE.test(stderr)) {
          return reject(new ClaudeError("resume_missing", stderr.trim()));
        }
        if (SESSION_IN_USE_RE.test(stderr)) {
          return reject(new ClaudeError("session_in_use", stderr.trim()));
        }

        // Otherwise a well-formed result envelope on stdout is the most
        // informative thing we have, and claude emits one on several non-zero
        // exits: budget exhaustion (exit 1, *empty stderr*, subtype
        // "error_max_budget_usd") and an unrecognized --model (exit 1, valid
        // envelope, a one-line stderr diagnostic). Rejecting those turned an
        // answerable failure into a 502 -> "the add-on isn't responding",
        // which is both wrong and unactionable — the add-on is fine.
        if (parsed && isResultEnvelope(envelope)) return resolve(envelope);

        return reject(new ClaudeError("failed", stderr.trim() || `claude exited ${code}`));
      });
    });
  }

  async function runTurn({ text, conversationId, model, systemPrompt, webAccess = false, effort = "", mcpServers = [] }) {
    const sessionId = sessionIdFor(conversationId);
    const base = { text, sessionId, model, systemPrompt, mcpConfig, maxBudgetUsd, webAccess, effort, mcpServerFiles: resolveServerFiles(mcpServers) };
    let resume = tracker.isKnown(sessionId);

    let envelope;
    try {
      envelope = await spawnOnce(buildArgs({ ...base, resume }));
    } catch (err) {
      // Our idea of whether this session exists can be wrong in both
      // directions: the add-on may have restarted (we forgot a live session),
      // or /data may have been cleared (we remember a dead one). Both are
      // recoverable by flipping the flag exactly once.
      if (!(err instanceof ClaudeError)) throw err;
      if (err.code !== "resume_missing" && err.code !== "session_in_use") throw err;
      resume = !resume;
      envelope = await spawnOnce(buildArgs({ ...base, resume }));
    }

    tracker.mark(sessionId);
    return {
      text: resultText(envelope),
      sessionId: envelope.session_id || sessionId,
      durationMs: envelope.duration_ms ?? null,
      costUsd: envelope.total_cost_usd ?? null,
      isError: Boolean(envelope.is_error),
    };
  }

  return { runTurn, availableMcpServers: [...serverFiles.keys()].sort() };
}

module.exports = { buildArgs, createRunner, ClaudeError, EFFORT_LEVELS };
