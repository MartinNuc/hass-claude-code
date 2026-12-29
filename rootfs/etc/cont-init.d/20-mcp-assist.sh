#!/usr/bin/with-contenv bashio
# shellcheck shell=bash
set -euo pipefail

# MCP config for the Assist conversation agent ONLY.
#
# Deliberately separate from /data/.claude/mcp.json: the Assist agent gets
# Home Assistant's own intent tools, scoped to entities exposed to Assist,
# while the interactive Remote Control session keeps the full ha-mcp
# surface. Neither inherits the other's tools.

mkdir -p /data/assist-workspace
# 10-setup.sh happens to create /data/.claude first today, but relying on the
# ordering of a *different* script under `set -euo pipefail` means a future
# renumber turns into a container-halting failure. Make it explicit.
mkdir -p /data/.claude
chmod 700 /data/.claude

# The Supervisor's Core API proxy is the documented path for an add-on with
# homeassistant_api: true, and it is the only one offered.
#
# Reaching Core directly was tried and removed. It does not work on a real HAOS
# install — `homeassistant` resolves to the Supervisor network gateway and 8123
# is refused outright — and the port is not 8123 everywhere anyway. Exposing
# that as configuration produced exactly one outcome in practice: a user pointed
# it at an unrelated MCP add-on (port 8099), got a confident 404 from a
# service that never served this path, and lost the Assist agent's tools while
# the working default sat unused. The proxy needs no configuration and no
# long-lived token to keep alive, so there is nothing left for an override to
# buy. If some install ever genuinely cannot use the proxy, add the option back
# deliberately — do not reintroduce it as a just-in-case escape hatch.
MCP_URL="http://supervisor/core/api/mcp/assist"
MCP_TOKEN="${SUPERVISOR_TOKEN}"

# `install -m 600` creates the file at its final restrictive mode before any
# content lands in it, so the token never sits behind a default (umask-derived,
# typically world-readable) mode even for an instant. `>` on an already-
# existing file preserves that mode rather than reapplying the umask.
install -m 600 /dev/null /data/.claude/mcp-assist.json
jq -n \
  --arg url "${MCP_URL}" \
  --arg auth "Bearer ${MCP_TOKEN}" \
  '{mcpServers: {"ha-assist": {type: "http", url: $url, headers: {Authorization: $auth}}}}' \
  > /data/.claude/mcp-assist.json

bashio::log.info "Assist MCP config written (${MCP_URL})."

# ── Probe the MCP endpoint ───────────────────────────────────────────────────
#
# Without this, the single most likely real-world failure is silent: if the
# user never installs Home Assistant's "Model Context Protocol Server"
# integration, /api/mcp/assist 404s, `claude` starts with zero tools, and the
# Assist agent answers conversationally ("I don't have access to...") with
# is_error false. Nothing anywhere reports it. /health only knows the Claude
# version. So probe once at start and say so loudly in the log.
#
# Deliberately NOT fatal: the add-on must still come up so the user can read
# this log and fix it. --max-time bounds a hung endpoint so it cannot stall
# container start, and `|| probe_status=...` keeps a curl failure or a non-2xx
# from tripping `set -euo pipefail`.
MCP_PROBE_BODY='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"claude-code-agent-init","version":"1"}}}'

probe_status="$(curl -s -o /dev/null -w '%{http_code}' \
  --max-time 10 \
  -X POST \
  -H "Authorization: Bearer ${MCP_TOKEN}" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d "${MCP_PROBE_BODY}" \
  "${MCP_URL}" 2>/dev/null)" || probe_status="000"

if [[ "${probe_status}" == 2* ]]; then
  bashio::log.info "HA MCP server reachable (HTTP ${probe_status}) — the Assist agent has tools."
else
  bashio::log.error "════════════════════════════════════════════════════"
  if [[ "${probe_status}" == "000" ]]; then
    bashio::log.error "Could not reach the HA MCP server at ${MCP_URL}"
    bashio::log.error "(connection failed or timed out)."
  else
    bashio::log.error "HA MCP server returned HTTP ${probe_status} for"
    bashio::log.error "${MCP_URL}"
  fi
  bashio::log.error "This only matters if you use Claude in Assist (the Home"
  bashio::log.error "Assistant chat panel or voice). Remote Control is not"
  bashio::log.error "affected. If you don't use Assist, ignore this message."
  bashio::log.error "The Assist conversation agent will start with NO tools:"
  bashio::log.error "it will chat, but it will not control anything."
  bashio::log.error "The likely cause: the 'Model Context Protocol Server'"
  bashio::log.error "integration is not installed in Home Assistant. Add it"
  bashio::log.error "under Settings -> Devices & Services, keeping the"
  bashio::log.error "default Assist API, then restart this add-on."
  bashio::log.error "It is part of Home Assistant and is not HA-MCP."
  bashio::log.error "The add-on is starting anyway so you can fix this."
  bashio::log.error "════════════════════════════════════════════════════"
fi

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
      # `claude mcp add` always writes an object, but /config/.mcp.json is
      # user-editable, and a scalar value here (e.g. {"x":"nope"}) makes the
      # composition jq below fail with "Cannot index string with string" and
      # exit non-zero under set -euo pipefail — which halts the whole
      # container. Skip it instead of letting jq discover that for us.
      if ! jq -e --arg n "${name}" '.mcpServers[$n] | type == "object"' \
          "${SHARED_MCP}" >/dev/null 2>&1; then
        bashio::log.warning "Ignoring MCP server '${name}': its definition is not a JSON object."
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
  # Composition above already rejects a non-object server value, but this
  # loop re-reads ${SHARED_MCP} independently — guard it the same way the
  # ha-assist probe guards curl: an unguarded jq failure here would be a
  # bare command-substitution assignment under set -euo pipefail and would
  # halt the whole container, exactly like the composition-loop bug this
  # mirrors.
  server_url="$(jq -r --arg n "${name}" '.mcpServers[$n].url // empty' "${SHARED_MCP}" 2>/dev/null)" \
    || server_url=""
  if [[ -z "${server_url}" ]]; then
    bashio::log.info "Extra MCP server '${name}': configured (stdio, not probed)."
    continue
  fi

  header_args=()
  # Same guard as above, applied to the process substitution: `|| true`
  # keeps a jq failure from propagating and killing the container.
  while IFS= read -r header; do
    [[ -n "${header}" ]] && header_args+=(-H "${header}")
  done < <(jq -r --arg n "${name}" \
    '.mcpServers[$n].headers // {} | to_entries[] | "\(.key): \(.value)"' \
    "${SHARED_MCP}" 2>/dev/null || true)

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
