#!/bin/bash

# run-as-user.sh: the half of start-executor.sh that runs as the app's user. Takes everything from
# the environment, which start-executor.sh has already validated. Not meant to be run by hand.

set -o nounset
set -o pipefail
say() { echo "workspace-executor: $*" >&2; echo "$(date -u +%FT%TZ) $*" >> "${LOG}"; }

release="${BASE}/releases/${SHA256}"
pidfile="${BASE}/executor.pid"

if [[ ! -f "${release}/.verified" ]]; then
  tmp="$(mktemp -d "${BASE}/download.XXXXXX")"
  trap 'rm -rf "${tmp}"' EXIT
  if ! gcloud storage cp --quiet "gs://${BUCKET}/${BUNDLE}" "${tmp}/bundle.tar.gz" 2>> "${LOG}"; then
    say "could not download gs://${BUCKET}/${BUNDLE}; not starting."
    exit 0
  fi
  # The check that matters. The bucket is writable from inside the sandbox; metadata is not.
  # A bundle that does not hash to what the app was created with is never extracted.
  actual="$(sha256sum "${tmp}/bundle.tar.gz" | cut -d' ' -f1)"
  if [[ "${actual}" != "${SHA256}" ]]; then
    say "REFUSED gs://${BUCKET}/${BUNDLE}: sha256 ${actual}, expected ${SHA256}. Not starting."
    exit 0
  fi
  rm -rf "${release}" && mkdir -p "${release}"
  tar -xzf "${tmp}/bundle.tar.gz" -C "${release}" --no-same-owner --no-same-permissions
  touch "${release}/.verified"
  say "verified and unpacked bundle ${SHA256:0:16}"
fi

if ! python3 -c 'import google.cloud.storage' 2> /dev/null; then
  python3 -m pip install --user --quiet --break-system-packages google-cloud-storage >> "${LOG}" 2>&1 ||
    { say "could not install google-cloud-storage; not starting."; exit 0; }
fi

# One executor per app. A restart of the lifecycle command replaces it rather than adding one.
if [[ -f "${pidfile}" ]] && kill -0 "$(cat "${pidfile}")" 2> /dev/null; then
  kill "$(cat "${pidfile}")" 2> /dev/null || true
  sleep 2
fi

cd "${release}" || exit 0
MAILBOX_BUCKET="${BUCKET}" WORKSPACE_ID="${WORKSPACE_ID}" APP_RESOURCE_ID="${APP_RESOURCE_ID}" \
  setsid nohup python3 -m workspace_executor.run_executor --handler "${HANDLER}" --poll-interval 2 \
  >> "${LOG}" 2>&1 < /dev/null &
echo $! > "${pidfile}"
say "started executor pid $! (handler=${HANDLER} workspace=${WORKSPACE_ID} app=${APP_RESOURCE_ID})"
