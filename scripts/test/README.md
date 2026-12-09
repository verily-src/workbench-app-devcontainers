# Script tests

Run from the repository root. Requires Bats, Node.js and jq; integration tests
also require Docker with Compose.

```bash
npm ci --prefix startupscript/butane
bats scripts/test/parse-devcontainer.bats scripts/test/devcontainer.bats scripts/test/container-utils.bats scripts/test/proxy-target.bats scripts/test/gcp-metadata.bats

docker pull python:3.12-alpine
docker build -t workbench-parser-test -f scripts/test/integration/parse-devcontainer.Dockerfile scripts/test/integration
bats scripts/test/integration
```

- `parse-devcontainer.bats`: missing state keys, exact key matching, in-place
  memory limit updates, and failed Docker operations preserving saved state until
  a successful retry.
- `devcontainer.bats`: stale setup markers, failed startup/snapshot/restore retries,
  and ordinary apps ignoring snapshots and creating no Airlock state in either
  supported config location.
- `container-utils.bats`: default routing, project-scoped proxy overrides, invalid
  lookups, readiness requiring both the app and frontend, and metadata errors/overrides.
- `integration/devcontainer.bats`: repeated offline restoration of the same initial
  snapshot, preserving setup-time files, the running browser, home data, and
  startup hooks while discarding later writable-layer changes; named home volume
  initialization, ownership, and exclusion from snapshots;
  read-only completion markers, restoration leaving a renamed and stopped browser intact,
  and standard-app startup/recreation with other devcontainers on the host. The
  same lifecycle verifies that similar names and proxy labels in another Compose
  project do not interfere with app lookup.
- `integration/parse-devcontainer.bats`: runs the complete parser in Linux against
  the Jupyter, RStudio, and regular R templates. Covers first creation, unchanged
  restarts, independent hardware changes, in-place memory updates, GPU removal,
  invalid and fallback shared memory, unset memory limits, workspace path normalization, and skipping prefetch
  only for airlocked snapshots. Also validates first-boot Compose overrides and
  runtime mounts/images. Docker and cloud metadata are mocked; the parser runs
  without network access.
- `integration/startup-validation.bats`: mandatory proxy-start and readiness checks
  reject incomplete airlock setup or missing snapshots despite healthy containers;
  proxy startup starts the selected frontend before inspecting its port and stops
  on startup failure; ordinary apps retain their existing startup behavior.

Integration tests use isolated container/image names and clean up their own
resources. Missing feature sources and a broken build file catch accidental
feature installation or rebuilding during restore. Physical GPU transitions
still require a GPU VM.

Scaffolding tests create and remove `src/test-app`; run them in a disposable
checkout:

```bash
bats scripts/test/create-custom-app.bats
```

Use Bats `--filter` to run a single case. CI runs all unit and integration tests.
The workflow also runs `tests/update-flatcar.bats` and the Linux-only
`tests/test-codeartifact.bats` suite.

## Verify proxy targets with real Docker networking

On a Linux Docker host, use the existing `workbench-parser-test` image built above:

```bash
./scripts/test/manual-proxy-routing.sh
```

The smoke check starts temporary containers, uses the production
`proxy_target_address` helper, and curls the selected destinations. It verifies:

- Private apps use the VM-published port, even when it differs from container port 8080.
- Shared apps reach port 8080 directly on `app-network`, even with a second network attached.
- An unpublished dashboard on container port 7860 is reachable through that same address.
- A sidecar in the same Compose project is allowed, but its port 7861 is not reachable
  at the application container's address.
- Publishing both ports causes shared-app target selection to fail rather than guess.

The script uses an existing image without pulling, and removes its own containers,
networks, and fixture files on exit. Set `PROXY_ROUTING_TEST_IMAGE` to another local
image with Python 3 if needed. It reuses `app-network` if present. Docker Desktop's
VM network is not generally reachable through container IPs from the desktop host;
run this check on Linux, matching the Workbench VM and the agent's host networking.
This checks Docker target selection/reachability, not cloud metadata publication,
Workbench authorization, or agent forwarding.

The normal repository app-development instructions are in the root README under
"Debugging and Local Development": create `app-network`, disable cloud-specific
post-create/post-start hooks in a disposable app configuration, then run
`devcontainer up --workspace-folder .` from that app directory. Running the full
proxy-start script directly on a workstation is not supported; it expects the
Workbench `/home/core` layout and cloud metadata helpers. The startup-validation
Bats tests simulate those dependencies in an isolated Docker container.
