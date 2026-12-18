#!/bin/bash

# start-executor.sh <username> <user-home-dir>
#
# Starts the workspace executor if, and only if, the VM's metadata asks for one. Runs as root from
# the app's start script and drops to the user. Never fails the app: any problem is logged and the
# script exits 0, because Workbench treats a failing lifecycle command as a failed app.
#
# Metadata it reads (all set by whoever created the app; see README.md):
#   agent-mailbox-bucket     the workspace bucket tasks arrive in. Absent: do nothing.
#   agent-workspace-id       the workspace's user-facing ID, stamped on every envelope
#   agent-app-resource-id    the ID envelopes are addressed to
#   agent-executor-bundle    object in that bucket: _code/<name>.tar.gz
#   agent-executor-sha256    the bundle's SHA-256. A bundle that does not match is never run.
#   agent-executor-handler   which handler to run (default: openshell)

set -o nounset
set -o pipefail

readonly USER_NAME="${1:?Usage: start-executor.sh <username> <user-home-dir>}"
readonly USER_HOME_DIR="${2:?Usage: start-executor.sh <username> <user-home-dir>}"
readonly METADATA="http://metadata.google.internal/computeMetadata/v1/instance/attributes"
readonly BASE="${USER_HOME_DIR}/workspace-executor"
readonly LOG="${BASE}/executor.log"

say() { echo "workspace-executor: $*" >&2; }

meta() {
  curl -q -sS -m 5 -f -H 'Metadata-Flavor: Google' "${METADATA}/$1" 2> /dev/null
}

BUCKET="$(meta agent-mailbox-bucket || true)"
if [[ -z "${BUCKET}" ]]; then
  say "no agent-mailbox-bucket in the VM's metadata; not starting an executor."
  exit 0
fi
WORKSPACE_ID="$(meta agent-workspace-id || true)"
APP_RESOURCE_ID="$(meta agent-app-resource-id || true)"
BUNDLE="$(meta agent-executor-bundle || true)"
SHA256="$(meta agent-executor-sha256 || true)"
HANDLER="$(meta agent-executor-handler || true)"
HANDLER="${HANDLER:-openshell}"

# Validate everything before any of it reaches a command line.
fail() { say "$*; not starting."; exit 0; }
[[ "${BUCKET}" =~ ^[a-z0-9][a-z0-9._-]{1,220}[a-z0-9]$ ]] || fail "bad bucket name '${BUCKET}'"
[[ "${BUNDLE}" =~ ^_code/[A-Za-z0-9._-]+\.tar\.gz$ ]] || fail "bad bundle path '${BUNDLE}'"
[[ "${SHA256}" =~ ^[0-9a-f]{64}$ ]] || fail "bad or missing agent-executor-sha256"
[[ "${HANDLER}" =~ ^[a-z_]+$ ]] || fail "bad handler '${HANDLER}'"
[[ -n "${WORKSPACE_ID}" && -n "${APP_RESOURCE_ID}" ]] || fail "agent-workspace-id and agent-app-resource-id are required"

mkdir -p "${BASE}"
chown "${USER_NAME}:" "${BASE}"

# Everything from here runs as the user: the download uses the VM's credential, as any
# gcloud call in the app does, and the executor must never run as root.
sudo -H -u "${USER_NAME}" env \
  BASE="${BASE}" LOG="${LOG}" BUCKET="${BUCKET}" BUNDLE="${BUNDLE}" SHA256="${SHA256}" \
  HANDLER="${HANDLER}" WORKSPACE_ID="${WORKSPACE_ID}" APP_RESOURCE_ID="${APP_RESOURCE_ID}" \
  "$(dirname "${BASH_SOURCE[0]}")/run-as-user.sh" < /dev/null
exit 0
