#!/usr/bin/with-contenv bashio
# shellcheck shell=bash
set -euo pipefail

# ── Keep Claude Code's self-updates across restarts ──────────────────────────
# Claude Code updates itself in the background. Left alone, it writes the new
# version into the container's writable layer, which Supervisor throws away on
# every add-on restart and host reboot — so the CLI updated, then silently
# reverted to whatever the image was built with, over and over.
#
# The Dockerfile points XDG_DATA_HOME / XDG_STATE_HOME / XDG_CACHE_HOME at
# /data/claude-cli, which the installer honours, so new versions now land on
# the persistent volume. The launcher, /root/.local/bin/claude, is not covered
# by XDG and is rebuilt from the image every start, so this script re-points
# it at the newest version that actually runs. It must stay a plain symlink
# into the versions directory: anything else is a "custom launcher", and
# Claude Code then downloads updates but never switches to them.
#
# The image's own version is the seed and the floor: it is copied in when it
# is newer than anything persisted (a fresh volume, or an add-on update that
# shipped a newer CLI), and remains the launcher target if anything here
# fails. Like every cont-init script, this degrades and never exits non-zero
# (CLAUDE.md §3.5) — the worst case is the old revert-on-restart behaviour.

LAUNCHER="/root/.local/bin/claude"
# Where the build-time install put it: the Dockerfile sets XDG_* only after.
IMAGE_VERSIONS="/root/.local/share/claude/versions"
VERSIONS="${XDG_DATA_HOME:-/data/claude-cli/share}/claude/versions"

is_version() { [[ "$1" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; }

# True when $1 is a strictly higher x.y.z than $2.
version_gt() {
  local IFS=.
  local -a a=($1) b=($2)
  local i
  for i in 0 1 2; do
    (( 10#${a[i]} > 10#${b[i]} )) && return 0
    (( 10#${a[i]} < 10#${b[i]} )) && return 1
  done
  return 1
}

# Highest runnable x.y.z in directory $1, skipping any listed after it.
newest_in() {
  local dir="$1" best="" entry name skip
  shift
  for entry in "${dir}"/*; do
    name="${entry##*/}"
    is_version "${name}" || continue
    [[ -f "${entry}" && -x "${entry}" ]] || continue
    for skip in "$@"; do
      [[ "${name}" == "${skip}" ]] && continue 2
    done
    if [[ -z "${best}" ]] || version_gt "${name}" "${best}"; then
      best="${name}"
    fi
  done
  echo "${best}"
}

IMAGE_VER="$(newest_in "${IMAGE_VERSIONS}")"
if [[ -z "${IMAGE_VER}" ]]; then
  bashio::log.warning "No Claude Code found where the image installs it (${IMAGE_VERSIONS}); leaving ${LAUNCHER} alone."
  exit 0
fi
IMAGE_BIN="${IMAGE_VERSIONS}/${IMAGE_VER}"

if ! mkdir -p "${VERSIONS}"; then
  bashio::log.warning "Cannot create ${VERSIONS}; Claude Code ${IMAGE_VER} from the image will run, and its updates will not survive a restart."
  exit 0
fi

NEWEST="$(newest_in "${VERSIONS}")"
if [[ -z "${NEWEST}" ]] || version_gt "${IMAGE_VER}" "${NEWEST}"; then
  # Copy under a temporary name so a half-written file is never a candidate.
  TMP="${VERSIONS}/.${IMAGE_VER}.tmp"
  if cp "${IMAGE_BIN}" "${TMP}" && chmod 755 "${TMP}" && mv -f "${TMP}" "${VERSIONS}/${IMAGE_VER}"; then
    bashio::log.info "Claude Code ${IMAGE_VER} from the image copied to the persistent volume."
  else
    rm -f "${TMP}"
    # Falling through would pick an older persisted version over the image's.
    bashio::log.warning "Could not copy Claude Code ${IMAGE_VER} to ${VERSIONS} (disk full?); the image's copy will run, and its updates will not survive a restart."
    exit 0
  fi
fi

# Pick the newest version that answers --version. A binary that does not run
# is skipped, not deleted — removing versions is Claude Code's own business.
BROKEN=()
while CANDIDATE="$(newest_in "${VERSIONS}" "${BROKEN[@]+"${BROKEN[@]}"}")"; [[ -n "${CANDIDATE}" ]]; do
  if timeout 30 "${VERSIONS}/${CANDIDATE}" --version >/dev/null 2>&1; then
    if ln -sfn "${VERSIONS}/${CANDIDATE}" "${LAUNCHER}"; then
      if [[ "${CANDIDATE}" == "${IMAGE_VER}" ]]; then
        bashio::log.info "Claude Code ${CANDIDATE} (the image's version); updates are kept across restarts."
      else
        bashio::log.info "Claude Code ${CANDIDATE} (self-updated; the image ships ${IMAGE_VER})."
      fi
    else
      bashio::log.warning "Could not re-point ${LAUNCHER} at Claude Code ${CANDIDATE}; it is left as it was."
    fi
    exit 0
  fi
  bashio::log.warning "Claude Code ${CANDIDATE} in ${VERSIONS} does not run; skipping it."
  BROKEN+=("${CANDIDATE}")
done

bashio::log.warning "No working Claude Code on the persistent volume; Claude Code ${IMAGE_VER} from the image will run, and its updates will not survive a restart."
exit 0
