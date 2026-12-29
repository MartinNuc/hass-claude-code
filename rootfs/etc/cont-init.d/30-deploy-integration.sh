#!/usr/bin/with-contenv bashio
# shellcheck shell=bash
set -euo pipefail

# Deploy the custom integration into the user's HA config directory.
#
# The integration and the prompt API are two halves of one contract, so
# shipping them together removes any chance of version skew. It also lets us
# hand the config flow a discovery file containing this add-on's Supervisor
# hostname — which the integration running inside HA Core cannot otherwise
# guess.
#
# This is also why the integration is not published to the Home Assistant
# Marketplace (HACS's successor since 2026.11): the Marketplace refuses
# repositories that contain an app, and a Marketplace install could neither
# match the add-on's version nor write the discovery file. The integration
# folder still follows the Marketplace layout — translations/en.json with no
# strings.json, local brand/ icons — so HA renders it like any other.

SRC="/app/custom_components/claude_code_conversation"
DEST_DIR="/homeassistant/custom_components"
DEST="${DEST_DIR}/claude_code_conversation"

# DEST is about to be rm -rf'd. It is built from two hardcoded literals above,
# so it cannot legitimately come out empty or equal to DEST_DIR itself — but
# this guards against exactly that class of mistake (a future edit, a typo)
# before it can turn into deleting the user's whole custom_components tree.
if [[ -z "${DEST}" || "${DEST}" == "${DEST_DIR}" || "${DEST}" != "${DEST_DIR}/"* ]]; then
  bashio::log.error "Refusing to deploy: unexpected destination path (${DEST})."
  exit 1
fi

TOKEN_FILE="/data/prompt-api-token"
if [[ ! -f "${TOKEN_FILE}" ]]; then
  # install -m sets the mode at creation, before any content is written, so
  # the token never sits behind a umask-derived (typically world-readable)
  # mode even for an instant.
  install -m 600 /dev/null "${TOKEN_FILE}"
  head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "${TOKEN_FILE}"
  bashio::log.info "Generated a prompt API token."
fi
TOKEN="$(cat "${TOKEN_FILE}")"

SRC_VERSION="$(jq -r '.version' "${SRC}/manifest.json")"
DEST_VERSION="$(jq -r '.version' "${DEST}/manifest.json" 2>/dev/null || echo "none")"

if [[ "${SRC_VERSION}" != "${DEST_VERSION}" ]]; then
  bashio::log.info "Deploying claude_code_conversation ${DEST_VERSION} -> ${SRC_VERSION}"
  mkdir -p "${DEST_DIR}"
  rm -rf "${DEST}"
  cp -r "${SRC}" "${DEST}"
  bashio::log.warning "════════════════════════════════════════════════════"
  bashio::log.warning "Restart Home Assistant to load the Claude Assist"
  bashio::log.warning "integration, then add it under Settings → Devices."
  bashio::log.warning "════════════════════════════════════════════════════"
else
  bashio::log.info "claude_code_conversation ${SRC_VERSION} already deployed."
  bashio::log.info "If 'Claude Code Agent' is missing under Settings → Devices & Services, restart Home Assistant."
fi

# Always refresh discovery: the hostname is stable but the token may have just
# been generated, and the config flow reads this file to pre-fill its form.
#
# ${DEST} lives on the shared homeassistant_config mount, not the add-on's
# private /data volume — other installed add-ons commonly mount it too, and
# it was just laid down world-readable by cp -r from the image. So the file
# is created at 600 *before* the token is written into it (install -m sets
# the mode at creation; > on an existing file preserves that mode rather than
# reapplying the umask) — there must be no window where this ever sits
# world-readable, even for one cont-init pass.
install -m 600 /dev/null "${DEST}/.addon.json"
jq -n \
  --arg url "http://$(hostname):8098" \
  --arg token "${TOKEN}" \
  '{base_url: $url, token: $token}' \
  > "${DEST}/.addon.json"

# Announce the same details through Supervisor discovery. Home Assistant hands
# them to the integration's async_step_hassio straight away (and again on every
# Core start), which repoints an existing entry at this add-on without a Core
# restart, or offers a fresh install under "Discovered". .addon.json above stays
# as the fallback for when this is unavailable.
#
# The payload carries the token, so it is built with jq and never logged; only
# the outcome is. A failure here must not halt the container (CLAUDE.md §3.5).
DISCOVERY_CONFIG="$(jq -n \
  --arg host "$(hostname)" \
  --arg token "${TOKEN}" \
  '{host: $host, port: 8098, token: $token}')"
if bashio::discovery "claude_code_conversation" "${DISCOVERY_CONFIG}" > /dev/null; then
  bashio::log.info "Announced the prompt API to Home Assistant as $(hostname):8098."
else
  bashio::log.warning "Could not announce the prompt API through Supervisor discovery."
  bashio::log.warning "The integration falls back to .addon.json; restart Home Assistant if it cannot connect."
fi
