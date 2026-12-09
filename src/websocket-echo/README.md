# websocket-echo

Integration test-only custom Workbench application. Runs a WebSocket server that echoes every message back in the order received, used to test message ordering through app-proxy.

## Configuration

- **Image**: built from `Dockerfile` (pinned node image + `ws`)
- **Port**: 8080
- **User**: root

## Local testing

1. Create Docker network: `docker network create app-network`
2. Run the app: `devcontainer up --workspace-folder .`
3. Connect a WebSocket client to `ws://localhost:8080`; each message you send is echoed back.
