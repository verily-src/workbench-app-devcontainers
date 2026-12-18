# workspace-executor

Starts a task executor at app start, for an orchestrator **outside** the workspace that creates the
app and hands it work through a workspace bucket. Without the metadata below, it does nothing, so
an app built with this feature behaves exactly like one without it until something asks.

The executor is not in the image. The orchestrator that creates the app uploads it to the bucket
and puts the bundle's SHA-256 in the VM's metadata; this feature downloads it, checks it, and runs
it as the app's user. That keeps orchestrator code out of this public repository, and means each
app runs exactly the executor version of the orchestrator that created it.

| File | What it is |
|---|---|
| `start-executor.sh` | Run as root by the app's start script. Reads and validates metadata, then hands off |
| `run-as-user.sh` | Downloads, verifies, unpacks and starts the executor, as the app's user |
| `install.sh` | Copies both into `/opt/workspace-executor` |

## Metadata

Set when the app is created, for example with `wb app create gcp --metadata=...`. None start with
`terra-`, which Workspace Manager reserves.

| Key | Meaning |
|---|---|
| `agent-mailbox-bucket` | The workspace bucket tasks arrive in. **Absent: the feature does nothing** |
| `agent-workspace-id` | The workspace's user-facing ID, stamped on every envelope |
| `agent-app-resource-id` | The ID envelopes are addressed to. Use something stable, such as the instance ID: not the container hostname, which changes when the container is recreated |
| `agent-executor-bundle` | The bundle, as an object in that bucket: `_code/<name>.tar.gz` |
| `agent-executor-sha256` | The bundle's SHA-256. **A bundle that does not match is never unpacked** |
| `agent-executor-handler` | Which handler to run. Default `openshell` |

Every value is checked against a strict pattern before it reaches a command line.

## Why the digest check is the whole point

In the AI Research Assistant the sandboxed agent can write every bucket the workspace owns, which
includes this one (the ai-policy README, `data.write: controlled`). This feature runs what it
downloads **outside** the sandbox, as the app's user, with the VM's credential. Without a check, an
agent that a prompt talked into overwriting the bundle would be out of the sandbox at the next
restart.

Instance metadata is set by whoever created the app and the sandbox has no route to change it, so
the digest is pinned there. A tampered bundle is logged as `REFUSED` and the executor does not
start. A verified bundle is unpacked under `releases/<sha256>` in the user's home, which the sandbox
cannot see, and reused on later starts without downloading again.

## Behaviour

- Runs on every start (`postCreateCommand` and `postStartCommand`, through `start-services.sh`), so
  the executor comes back after the app idles out and is started again.
- One executor per app: a second start replaces the running one rather than adding another.
- Never fails the app. Workbench treats a failing lifecycle command as a failed app, so every
  problem is logged and the script exits 0.
- Log: `<userHomeDir>/workspace-executor/executor.log`.

## Options

| Option | Default | Meaning |
|---|---|---|
| `username` | `root` | The user the executor runs as |
| `userHomeDir` | `/root` | That user's home. Files and log go under `workspace-executor/` |
