#!/bin/bash

# start-proxy-agent.sh starts the proxy agent on the VM.
# Note: This script requires agent-specific environment to be set in /home/core/agent.env on the VM and
# metadata-utils.sh script to be present in /home/core to get guest attributes for GCE and tag for EC2.

set -o errexit
set -o nounset
set -o pipefail
set -o xtrace

if [[ $# -ne 2 ]]; then
    echo "usage: $0 <proxyImage> <GCP/EC2>"
    exit 1
fi

readonly PROXY_IMAGE="$1"
readonly COMPUTE_PLATFORM="$2"
# shellcheck source=/dev/null
source "$(dirname "${BASH_SOURCE[0]}")/container-utils.sh"
# This is a required systemd step even when devcontainer up failures are ignored.
# Fail before starting the proxy so incomplete airlock provisioning is retried.
validate_airlock_snapshot
PROXY_CONTAINER=$(find_proxy_container)
# Missing sharing scope preserves private-app routing. Metadata failures must not
# silently switch a share-enabled VM back to a host address.
# shellcheck source=/dev/null
source /home/core/metadata-utils.sh
# shellcheck source=/dev/null
source /home/core/agent.env
SHARED_APP_ACCESS_SCOPE=""
if [[ "${COMPUTE_PLATFORM^^}" == "GCP" ]]; then
    SHARED_APP_ACCESS_SCOPE="$(get_metadata_value_checked "wb-shared-app-access-scope" "")"
fi
readonly SHARED_APP_ACCESS_SCOPE
case "${SHARED_APP_ACCESS_SCOPE}" in
    READER)
        # Sidecars are allowed, but both owner and shared routes use this container.
        TARGET_CONTAINER_NAME=$(docker inspect --format '{{.Name}}' "${PROXY_CONTAINER}")
        if [[ "${TARGET_CONTAINER_NAME}" != /application-server ]]; then
            echo 'Error: Shared apps require owner and shared services in application-server. Separate proxy frontend containers are unsupported.' >&2
            exit 1
        fi
        PROXY_CONTAINER=application-server
        ;;
    "") ;;
    *) echo "Error: invalid shared-app access scope: ${SHARED_APP_ACCESS_SCOPE}" >&2; exit 1 ;;
esac
# Private apps may start an existing frontend before reading its published port.
if [[ "${PROXY_CONTAINER}" != application-server ]]; then
    docker start "${PROXY_CONTAINER}"
fi
TARGET="$(proxy_target_address "${PROXY_CONTAINER}" "${SHARED_APP_ACCESS_SCOPE}" "${HOSTNAME}")"
readonly TARGET

echo "Proxy agent target is ${TARGET}"

OPTIONS=()
if [[ "${COMPUTE_PLATFORM^^}" == "GCP" ]]; then
    OPTIONS+=("--backend=${BACKEND}")
fi

TERRA_SERVER="$(get_metadata_value "terra-cli-server" "")"
readonly TERRA_SERVER
if [[ "${TERRA_SERVER}" == "dev-stable" ]]; then
    OPTIONS+=("--debug=true")
fi
readonly OPTIONS

# Pull the latest proxy agent. Without internet access, such as an airlocked
# restart, fall back to the local image.
if ! docker pull "${PROXY_IMAGE}"; then
    if ! docker image inspect "${PROXY_IMAGE}" >/dev/null 2>&1; then
        echo "Error: could not pull ${PROXY_IMAGE} and no local image exists."
        exit 1
    fi
    echo "WARNING: could not pull ${PROXY_IMAGE}; using the local image"
fi

# Remove any existing proxy agent container
docker rm -f "proxy-agent" 2>/dev/null || true

# Switches the filter to restricted before the proxy (the only thing reachable from outside)
# starts, so there's no window where the workspace is live but the filter is still open. Also
# persists the mode for future boots: dns-filter-setup.sh only initializes this file to "open" if
# it doesn't exist yet, so once this succeeds, every later boot starts the filter already restricted.
if [[ -f /home/core/airlock-enabled ]]; then
    docker kill -s SIGUSR1 dns-filter
    echo "START_MODE=restricted" > /home/core/dns-filter.env
fi

docker run \
  --detach \
  --log-opt max-size=10m \
  --log-opt max-file=3 \
  --name "proxy-agent" \
  --restart=unless-stopped \
  --net=host "${PROXY_IMAGE}" \
  --proxy="${PROXY}" \
  --host="${TARGET}" \
  --compute-platform="${COMPUTE_PLATFORM^^}" \
  --shim-path="${SHIM_PATH}" \
  --rewrite-websocket-host="${REWRITE_WEBSOCKET_HOST}" \
  --enable-monitoring-script=true \
  --websocket-transport=true \
  "${OPTIONS[@]}"
