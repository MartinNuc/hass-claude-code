"use strict";

const fs = require("node:fs");

// Waits for the ha-mcp server before the Remote Control session starts, and
// says in the add-on log what is wrong when it cannot be used.
//
// Claude connects to ha-mcp directly over HTTP. After a host reboot this
// add-on can be up before ha-mcp is, and the session is long-lived, so
// starting too early could leave it without Home Assistant tools.
//
// The URL is a credential (its path is the secret). Never log it, nor any
// error message that might quote it: only status and error codes.

const INITIALIZE = JSON.stringify({
  jsonrpc: "2.0",
  id: 1,
  method: "initialize",
  params: {
    protocolVersion: "2025-03-26",
    capabilities: {},
    clientInfo: { name: "claude-code-agent-init", version: "1" },
  },
});

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// The config 10-setup.sh wrote. Null when it has no HTTP home-assistant entry.
function readUrl(configPath) {
  try {
    const config = JSON.parse(fs.readFileSync(configPath, "utf8"));
    return config.mcpServers["home-assistant"].url || null;
  } catch {
    return null;
  }
}

async function probe(url, timeoutMs) {
  try {
    const res = await fetch(url, {
      method: "POST",
      redirect: "manual",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json, text/event-stream",
      },
      body: INITIALIZE,
      signal: AbortSignal.timeout(timeoutMs),
    });
    // May be an event stream that stays open; only the status matters.
    res.body?.cancel().catch(() => {});
    return { status: res.status };
  } catch (err) {
    return { error: err.cause?.code || err.code || err.name };
  }
}

const REASONS = {
  ECONNREFUSED:
    "the connection was refused. HA-MCP is not running yet, or its 'Network access' is not 'Local network'",
  ENOTFOUND: "the host name in the URL was not found",
  EAI_AGAIN: "the host name in the URL could not be looked up",
  EHOSTUNREACH: "the address in the URL cannot be reached",
};
const NO_REPLY = new Set(["TimeoutError", "ETIMEDOUT", "UND_ERR_CONNECT_TIMEOUT"]);

function describe({ status, error }) {
  if (status) return `it answered HTTP ${status}, so it may still be starting`;
  if (NO_REPLY.has(error)) return `there was no reply; check the address in the URL (${error})`;
  return REASONS[error] ? `${REASONS[error]} (${error})` : error;
}

function isMdnsName(url) {
  try {
    return new URL(url).hostname.endsWith(".local");
  } catch {
    return false;
  }
}

// Resolves to a short outcome; never rejects. The session starts either way.
async function waitForHaMcp(url, options = {}) {
  const { timeoutMs = 120000, intervalMs = 3000, log = console.log } = options;
  const deadline = Date.now() + timeoutMs;
  const seen = new Set();
  let last;

  for (;;) {
    const remaining = Math.max(deadline - Date.now(), 1);
    last = await probe(url, Math.min(10000, remaining));

    if (last.status >= 200 && last.status < 300) {
      log("[daemon] ha-mcp is reachable; Remote Control has Home Assistant tools.");
      return "ok";
    }
    if (last.status === 404) {
      log("[daemon] WARNING: ha-mcp answered HTTP 404, so the secret part of the URL is wrong or was regenerated.");
      log("[daemon] Copy the URL again from HA-MCP into this add-on's 'HA-MCP server URL' option, then restart the add-on.");
      return "wrong-path";
    }
    if (last.status && last.status < 500) {
      log(`[daemon] WARNING: the 'HA-MCP server URL' answered HTTP ${last.status} instead of accepting the connection.`);
      log("[daemon] Check that it is the '(direct access)' URL from HA-MCP, copied whole.");
      return "refused";
    }

    // Say why at once, and again only when the reason changes.
    const reason = describe(last);
    if (!seen.has(reason)) {
      log(`[daemon] ha-mcp is not answering: ${reason}.`);
      if (seen.size === 0) {
        if (isMdnsName(url)) {
          log("[daemon] The URL uses a '.local' name, which usually does not work inside an add-on. Use your Home Assistant's IP address instead.");
        }
        log(`[daemon] Retrying for up to ${Math.round(timeoutMs / 1000)} s before starting Remote Control...`);
      }
      seen.add(reason);
    }

    if (Date.now() + intervalMs >= deadline) break;
    await sleep(intervalMs);
  }

  log(`[daemon] WARNING: ha-mcp did not answer (${last.status ? `HTTP ${last.status}` : last.error}). Starting Remote Control anyway; Home Assistant tools may be missing.`);
  log("[daemon] Check that HA-MCP is running, that its 'Network access' is set to 'Local network', and that you pasted the '(direct access)' URL.");
  log("[daemon] Then restart this add-on.");
  return "timeout";
}

module.exports = { readUrl, waitForHaMcp };
