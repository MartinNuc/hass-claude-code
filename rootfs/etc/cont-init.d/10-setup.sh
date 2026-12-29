#!/usr/bin/with-contenv bashio
# shellcheck shell=bash
set -euo pipefail

bashio::log.info "Claude Code Agent — running init..."

# ── Directory structure ──────────────────────────────────────────────────────
mkdir -p /data/.claude/sessions
chmod 700 /data/.claude /data/.claude/sessions

# ── Default settings ─────────────────────────────────────────────────────────
if [[ ! -f "/data/.claude/settings.json" ]]; then
  bashio::log.info "Creating default Claude settings..."
  jq -n '{
    theme: "dark",
    colorTheme: "dark",
    preferredTheme: "dark",
    trustedDirectories: ["/root", "/"]
  }' > /data/.claude/settings.json
fi

# ── Skip the first-run wizards ───────────────────────────────────────────────
# Onboarding state lives in .claude.json, NOT settings.json. Without this the
# daemon starts, claude renders its theme picker, and it waits for a keypress
# that never comes — and because claude-daemon.js suppresses PTY output, the
# add-on log shows a perfectly healthy startup while nothing works.
#
# The file accumulates real state across restarts (userID, machineID,
# numStartups), so merge into it rather than overwriting.
export PATH="/root/.local/bin:${PATH}"
CLAUDE_JSON="/data/.claude/.claude.json"
CLAUDE_VERSION="$(claude --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true)"

SEED_FILE="$(mktemp)"
jq -n --arg ver "${CLAUDE_VERSION}" '
  {
    hasCompletedOnboarding: true,
    projects: { "/root": { hasTrustDialogAccepted: true, allowedTools: [] } }
  }
  + (if $ver == "" then {} else { lastOnboardingVersion: $ver } end)
' > "${SEED_FILE}"

if [[ -f "${CLAUDE_JSON}" ]] && jq -e . "${CLAUDE_JSON}" >/dev/null 2>&1; then
  MERGED="$(mktemp)"
  # `*` merges recursively with the right side winning, so other projects and
  # unrelated top-level keys survive untouched.
  jq -s '.[0] * .[1]' "${CLAUDE_JSON}" "${SEED_FILE}" > "${MERGED}"
  mv "${MERGED}" "${CLAUDE_JSON}"
  bashio::log.info "Onboarding state merged into .claude.json."
else
  if [[ -f "${CLAUDE_JSON}" ]]; then
    bashio::log.warning ".claude.json was unreadable; replacing it."
  fi
  cp "${SEED_FILE}" "${CLAUDE_JSON}"
  bashio::log.info "Onboarding state seeded (claude ${CLAUDE_VERSION:-unknown})."
fi
rm -f "${SEED_FILE}"

# ── Home Assistant tools for Remote Control (ha-mcp) ────────────────────────
#
# https://github.com/homeassistant-ai/ha-mcp, installed separately by the user
# and reached directly over HTTP. The URL is a credential: its path is the
# secret. Never log it, not even when rejecting it.
HA_MCP_URL=""
if bashio::config.has_value 'ha_mcp_url'; then
  # Whitespace is never valid in a URL and easily comes along with a paste.
  HA_MCP_URL="$(bashio::config 'ha_mcp_url' | tr -d '[:space:]')"
  # HA-MCP shows "<url> (direct access)" on one line, so the label gets copied.
  HA_MCP_URL="${HA_MCP_URL%"(directaccess)"}"
fi

# Not fatal, whatever the user typed. A failing cont-init script halts the
# whole container under s6-overlay, taking Assist and the web terminal with it.
# claude-daemon.js passes --mcp-config /data/.claude/mcp.json unconditionally,
# so a valid file is written below in every case.
HA_MCP_SERVER='{}'
if [[ -z "${HA_MCP_URL}" ]]; then
  bashio::log.warning "════════════════════════════════════════════════════"
  bashio::log.warning "HA-MCP server URL is not set, so Remote Control will"
  bashio::log.warning "start WITHOUT Home Assistant tools."
  bashio::log.warning ""
  bashio::log.warning "To add them, install the HA-MCP integration, copy its"
  bashio::log.warning "'(direct access)' URL into this add-on's"
  bashio::log.warning "Configuration tab, and restart the add-on. Full steps"
  bashio::log.warning "are in the Documentation tab."
  bashio::log.warning "(The Assist conversation agent does not need this.)"
  bashio::log.warning "════════════════════════════════════════════════════"
elif [[ ! "${HA_MCP_URL}" =~ ^https?://[^/\<\>]+/[^\<\>]+$ ]]; then
  # The angle brackets catch the '<home-assistant-ip>' placeholder that the
  # ha-mcp app prints when it cannot determine its own address.
  bashio::log.error "════════════════════════════════════════════════════"
  bashio::log.error "The HA-MCP server URL option is not a complete URL, so"
  bashio::log.error "Remote Control will start WITHOUT Home Assistant tools."
  bashio::log.error "It must look like:"
  bashio::log.error "  http://192.168.1.10:9584/private_xxxx"
  bashio::log.error "Copy the whole '(direct access)' URL from HA-MCP. If it"
  bashio::log.error "contains <home-assistant-ip>, replace that with your"
  bashio::log.error "Home Assistant's IP address."
  bashio::log.error "════════════════════════════════════════════════════"
elif [[ "${HA_MCP_URL}" =~ ^https?://(127\.[0-9.]+|0\.0\.0\.0|localhost|\[::1\])[:/] ]]; then
  # Loopback is this container, never the host ha-mcp runs on.
  bashio::log.error "════════════════════════════════════════════════════"
  bashio::log.error "The HA-MCP server URL points to ${BASH_REMATCH[1]}. Inside an"
  bashio::log.error "add-on that is the add-on itself, not Home Assistant, so"
  bashio::log.error "Remote Control will start WITHOUT Home Assistant tools."
  bashio::log.error "In HA-MCP Server -> Configure, set Network access to"
  bashio::log.error "'Local network' and save. Then open Configure again, copy"
  bashio::log.error "the '(direct access)' URL into this add-on and restart it."
  bashio::log.error "If it still shows this address, replace the address with"
  bashio::log.error "your Home Assistant's IP address."
  bashio::log.error "════════════════════════════════════════════════════"
else
  if [[ "${HA_MCP_URL}" == */api/webhook/* ]]; then
    bashio::log.warning "The HA-MCP server URL is a webhook URL, which often does"
    bashio::log.warning "not work from inside an add-on. If the tools are missing,"
    bashio::log.warning "use the URL marked '(direct access)' instead."
  fi
  HA_MCP_SERVER="$(jq -n --arg url "${HA_MCP_URL}" \
    '{"home-assistant": {type: "http", url: $url}}')"
  bashio::log.info "HA-MCP configured for Remote Control."
fi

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
      # Only shadowed when the add-on has an entry of its own to do it with.
      if [[ "${HA_MCP_SERVER}" != '{}' ]]; then
        bashio::log.warning "A server named 'home-assistant' in ${SHARED_MCP} is shadowed by the add-on's own HA-MCP entry."
      else
        bashio::log.info "Using the 'home-assistant' MCP server defined in ${SHARED_MCP} as-is (the add-on has no HA-MCP entry of its own)."
      fi
    fi
  else
    bashio::log.error "${SHARED_MCP} is not valid MCP config JSON — no shared servers for Remote Control."
  fi
fi

# `install -m 600` creates the file at its final restrictive mode *before* any
# content lands in it, so the secret URL never sits behind a umask-derived
# (typically world-readable) mode even for an instant. `>` on an existing file
# preserves its mode rather than reapplying the umask, so the jq write below
# never widens it.
install -m 600 /dev/null /data/.claude/mcp.json
# `+` is right-biased, so the add-on's own entry survives a user-defined
# server of the same name rather than being silently replaced by it.
jq -n \
  --argjson shared "${SHARED_SERVERS}" \
  --argjson ha_mcp "${HA_MCP_SERVER}" \
  '{mcpServers: ($shared + $ha_mcp)}' \
  > /data/.claude/mcp.json

bashio::log.info "Init complete."
