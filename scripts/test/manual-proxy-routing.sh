#!/usr/bin/env bash
# Real Docker smoke check for target selection and reachability. No cloud access.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=/dev/null
source "${REPO_ROOT}/startupscript/butane/container-utils.sh"
IMAGE="${PROXY_ROUTING_TEST_IMAGE:-workbench-parser-test}"
FIXTURE_DIR=$(mktemp -d)
EXTRA_NETWORK="proxy-routing-smoke-$$"
PROJECT="proxy-routing-smoke-$$"
CONTAINERS=()
CREATED_APP_NETWORK=false
cleanup() {
    for container_id in "${CONTAINERS[@]}"; do docker rm -f "${container_id}" >/dev/null; done
    docker network rm "${EXTRA_NETWORK}" >/dev/null
    if [[ "${CREATED_APP_NETWORK}" == true ]]; then docker network rm app-network >/dev/null; fi
    rm -rf "${FIXTURE_DIR}"
}
# Do not pull images or alter existing application containers.
docker image inspect "${IMAGE}" >/dev/null
if ! docker network inspect app-network >/dev/null 2>&1; then
    docker network create app-network >/dev/null
    CREATED_APP_NETWORK=true
fi
docker network create "${EXTRA_NETWORK}" >/dev/null
trap cleanup EXIT
cat > "${FIXTURE_DIR}/backends.py" <<'PY'
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        name = "MAIN" if self.server.server_port == 8080 else "DASHBOARD"
        body = f"{name} (container port {self.server.server_port})\n".encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

Thread(target=ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever,
       daemon=True).start()
ThreadingHTTPServer(("0.0.0.0", 7860), Handler).serve_forever()
PY
container_id=$(docker run --detach --rm --pull never --network app-network \
    --label "com.docker.compose.project=${PROJECT}" \
    --label com.docker.compose.service=app \
    -p '0.0.0.0::8080' -v "${FIXTURE_DIR}:/fixture:ro" \
    "${IMAGE}" python /fixture/backends.py)
CONTAINERS+=("${container_id}")
sidecar_id=$(docker run --detach --rm --pull never --network app-network \
    --label "com.docker.compose.project=${PROJECT}" \
    --label com.docker.compose.service=sidecar \
    "${IMAGE}" python -m http.server 7861 --bind 0.0.0.0)
CONTAINERS+=("${sidecar_id}")
SIDECAR_ADDRESS=$(docker inspect "${sidecar_id}" | jq -r '.[0].NetworkSettings.Networks["app-network"].IPAddress')
# Give the second network a different name/address; it must not determine routing.
docker network connect "${EXTRA_NETWORK}" "${container_id}"
TARGET=$(proxy_target_address "${container_id}" '' 127.0.0.1)
ready=false
for _ in {1..50}; do
    if curl --noproxy '*' -fsS --max-time 1 "http://${TARGET}/" >/dev/null 2>&1; then ready=true; break; fi
    sleep 0.1
done
[[ "${ready}" == true ]] || { echo 'Fixture did not become ready' >&2; exit 1; }
BODY=$(curl --noproxy '*' -fsS --max-time 5 "http://${TARGET}/")
[[ "${BODY}" == 'MAIN (container port 8080)' ]]
printf 'Private app: %s -> %s\n' "${TARGET}" "${BODY}"
TARGET=$(proxy_target_address "${container_id}" READER)
APP_ADDRESS=$(docker inspect "${container_id}" | jq -r '.[0].NetworkSettings.Networks["app-network"].IPAddress')
[[ "${TARGET}" == "${APP_ADDRESS}:8080" ]]
BODY=$(curl --noproxy '*' -fsS --max-time 5 "http://${TARGET}/")
[[ "${BODY}" == 'MAIN (container port 8080)' ]]
printf 'Shared app, multiple networks: %s -> %s\n' "${TARGET}" "${BODY}"
BODY=$(curl --noproxy '*' -fsS --max-time 5 "http://${APP_ADDRESS}:7860/")
[[ "${BODY}" == 'DASHBOARD (container port 7860)' ]]
printf 'Unpublished dashboard: %s:7860 -> %s\n' "${APP_ADDRESS}" "${BODY}"

# A service present only in the sidecar must not become an application-server route.
ready=false
for _ in {1..50}; do
    if curl --noproxy '*' -fsS --max-time 1 "http://${SIDECAR_ADDRESS}:7861/" >/dev/null 2>&1; then ready=true; break; fi
    sleep 0.1
done
[[ "${ready}" == true ]] || { echo 'Sidecar did not become ready' >&2; exit 1; }
if curl --noproxy '*' -fsS --max-time 1 "http://${APP_ADDRESS}:7861/" >/dev/null 2>&1; then
    echo 'ERROR: sidecar-only service was reachable at the application address' >&2; exit 1
fi
printf 'Sidecar allowed; its port 7861 is unavailable at the application address\n'

ambiguous_id=$(docker run --detach --rm --pull never --network app-network \
    -p '0.0.0.0::8080' -p '0.0.0.0::7860' -v "${FIXTURE_DIR}:/fixture:ro" \
    "${IMAGE}" python /fixture/backends.py)
CONTAINERS+=("${ambiguous_id}")
if proxy_target_address "${ambiguous_id}" READER; then
    echo 'ERROR: multiple published ports were accepted' >&2; exit 1
fi
printf 'Multiple published ports: rejected rather than selecting the dashboard\n'
printf 'PASS: real Docker target selection and reachability\n'
