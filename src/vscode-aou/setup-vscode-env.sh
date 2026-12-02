#!/bin/bash
# setup-vscode-env.sh — Make the AoU environment variables available to VS Code.
#
# load-env.sh only exports the variables into bash sessions that source
# ~/.bashrc, such as the integrated terminal. code-server itself is started by
# s6, not by a login shell, so extensions, tasks and debug sessions would not
# see them. This script runs load-env.sh once, copies the variables into s6's
# container environment (which the code-server service reads through
# with-contenv), and restarts the service if they changed.
#
# Runs after post-startup.sh (or remount-on-restart.sh).
#
# Usage: setup-vscode-env.sh <user> <home dir>

set -o errexit
set -o nounset
set -o pipefail

readonly USER_NAME="${1}"
readonly HOME_DIR="${2}"
readonly ENV_DIR="/run/s6/container_environment"
readonly SERVICE_DIR="/run/service/svc-code-server"

# $HOME is meant to expand in the inner shell, so the single quotes are intentional.
# shellcheck disable=SC2016
runuser -u "${USER_NAME}" -- env HOME="${HOME_DIR}" \
  bash -c 'source "$HOME/load-env.sh"' || true

if [[ ! -f "${HOME_DIR}/.aou-env" ]]; then
  echo "No ${HOME_DIR}/.aou-env; skipping VS Code environment setup."
  exit 0
fi

before="$(cat "${ENV_DIR}"/* 2>/dev/null | md5sum)"

# .aou-env holds lines of the form "export KEY=value".
while IFS= read -r line; do
  line="${line#export }"
  key="${line%%=*}"
  value="${line#*=}"
  if [[ "${line}" == *=* && "${key}" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
    printf '%s' "${value}" > "${ENV_DIR}/${key}"
  fi
done < "${HOME_DIR}/.aou-env"

after="$(cat "${ENV_DIR}"/* 2>/dev/null | md5sum)"

if [[ "${before}" != "${after}" ]]; then
  # -r restarts the service so it picks up the new environment.
  /command/s6-svc -r "${SERVICE_DIR}"
fi
