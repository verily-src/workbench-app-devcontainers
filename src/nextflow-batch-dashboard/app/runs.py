"""Run lifecycle: launch Nextflow (native awsbatch executor) inside this container and track it.

State lives on the app's persistent volume under RUNS_DIR/<runId>/ and is mirrored (log, trace,
reports, run.json) to the chosen output bucket at <prefix>/<outputPath>/<runId>/, the same layout
the GCP Workflows page uses.
"""
import csv
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import awsutil, config, jobdefs, registry, sources, wbcli

TRACE_FIELDS = (
    "task_id,hash,native_id,process,tag,name,status,exit,submit,duration,realtime,"
    "%cpu,peak_rss,peak_vmem,rchar,wchar,workdir"
)
REPORT_FILES = {"nf_report.html", "nf_timeline.html", "nf_trace.txt"}
MAX_ACTIVE_RUNS = int(os.environ.get("NFDASH_MAX_ACTIVE_RUNS", "5"))


class RunError(ValueError):
    pass


class _SkipDiscovery(Exception):
    pass


DEMO_SCRIPT = Path(__file__).resolve().parent / "demo" / "batch_hello.nf"
DEMO_IMAGE = "public.ecr.aws/docker/library/busybox:stable"
DEMO_GREETING_RE = re.compile(r"^[A-Za-z0-9 _.,!-]{1,80}$")


def _q(value: str) -> str:
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


def build_config(
    *,
    region: str,
    queue: str,
    task_role: str,
    workspace_uuid: str,
    run_id: str,
    profile: str,
    log_group: str = config.LOG_GROUP,
    cli_path: str = config.NF_AWS_CLI_PATH,
) -> str:
    """Nextflow config. `resourceLabels` become the WorkspaceId tag the Batch policy requires."""
    lines = [
        "process.executor = 'awsbatch'",
        f"process.queue = {_q(queue)}",
        f"process.resourceLabels = [{_q(config.WORKSPACE_TAG)}: {_q(workspace_uuid)}, 'vwb-run-id': {_q(run_id)}]",
        f"aws.region = {_q(region)}",
        f"aws.profile = {_q(profile)}",
        f"aws.batch.jobRole = {_q(task_role)}",
        f"aws.batch.executionRole = {_q(task_role)}",
        f"aws.batch.logsGroup = {_q(log_group)}",
        f"trace.fields = {_q(TRACE_FIELDS)}",
    ]
    if cli_path:
        lines.append(f"aws.batch.cliPath = {_q(cli_path)}")
    return "\n".join(lines) + "\n"


def build_nextflow_args(
    *, target: str, run_id: str, work_dir: str, git_ref: Optional[str] = None,
    main_script: Optional[str] = None, profile: Optional[str] = None,
    params_file: Optional[str] = None, resume: bool = False,
) -> list[str]:
    args = [
        "nextflow", "-log", "nextflow.log", "run", target,
        "-ansi-log", "false", "-c", "run.config", "-work-dir", work_dir,
        "-name", f"vwb-{run_id}",
        "-with-trace", "pipeline_info/nf_trace.txt",
        "-with-report", "pipeline_info/nf_report.html",
        "-with-timeline", "pipeline_info/nf_timeline.html",
    ]
    if git_ref:
        args += ["-r", git_ref]
    if main_script:
        args += ["-main-script", main_script]
    if profile:
        args += ["-profile", profile]
    if params_file:
        args += ["-params-file", params_file]
    if resume:
        args += ["-resume"]
    return args


def build_launcher(*, run_dir: Path, out_uri: str, nextflow_args: list[str], aws_profile: str, scm: bool) -> str:
    """Bash wrapper: runs Nextflow, mirrors logs to the output bucket every 30s, records exit code."""
    cmd = " ".join(shlex.quote(a) for a in nextflow_args)
    out = shlex.quote(out_uri.rstrip("/"))
    return f"""#!/bin/bash
cd {shlex.quote(str(run_dir))} || exit 1
mkdir -p pipeline_info
export AWS_CONFIG_FILE="${{AWS_CONFIG_FILE:-/root/.workbench/workspace.conf}}"
export AWS_PROFILE={shlex.quote(aws_profile)}
export AWS_VAULT_BACKEND=file AWS_VAULT_FILE_PASSPHRASE=
export NXF_ANSI_LOG=false
{"export NXF_SCM_FILE=" + shlex.quote(str(run_dir / "scm")) if scm else ":"}
sync_logs() {{
  aws s3 cp nextflow.log {out}/nextflow.log --only-show-errors
  aws s3 sync pipeline_info {out}/pipeline_info --only-show-errors
  aws s3 cp run.json {out}/run.json --only-show-errors
}}
( while true; do sleep 30; sync_logs; done ) &
SYNC_PID=$!
{cmd} &
NXF_PID=$!
trap 'kill -TERM $NXF_PID 2>/dev/null' TERM INT
wait $NXF_PID
rc=$?
trap - TERM INT
wait $NXF_PID 2>/dev/null
echo $rc > exit_code
kill $SYNC_PID 2>/dev/null
rm -f scm
sync_logs
exit $rc
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run_dir(run_id: str) -> Path:
    if not run_id.isalnum():
        raise KeyError(run_id)
    return config.RUNS_DIR / run_id


def _read_record(run_dir: Path) -> dict:
    return json.loads((run_dir / "run.json").read_text())


def _write_record(run_dir: Path, record: dict) -> None:
    (run_dir / "run.json").write_text(json.dumps(record, indent=1))


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def derive_status(run_dir: Path, record: dict) -> tuple[str, str]:
    """(status, message) from files on disk. The launcher writes exit_code when Nextflow ends."""
    if (run_dir / "deleted").exists():
        return "DELETED", ""
    exit_file = run_dir / "exit_code"
    if (run_dir / "cancelled").exists():
        return "CANCELLED", "Cancelled by user."
    if exit_file.exists():
        rc = exit_file.read_text().strip()
        return ("COMPLETED", "") if rc == "0" else ("FAILED", f"Nextflow exited with code {rc}. See the run log.")
    pid_file = run_dir / "pid"
    if not pid_file.exists():
        return "PENDING", ""
    if _pid_alive(int(pid_file.read_text().strip() or 0)):
        return ("RUNNING" if (run_dir / "nextflow.log").exists() else "STARTING"), ""
    return "FAILED", "The run process ended unexpectedly (the app or its container may have restarted)."


def _view(run_dir: Path) -> dict:
    record = _read_record(run_dir)
    status, message = derive_status(run_dir, record)
    return {**record, "status": status, "statusMessage": message}


def list_runs(status: Optional[str] = None, search: Optional[str] = None) -> list[dict]:
    if not config.RUNS_DIR.exists():
        return []
    out = []
    for d in config.RUNS_DIR.iterdir():
        if (d / "run.json").exists():
            view = _view(d)
            if view["status"] == "DELETED":
                continue
            if status and view["status"] != status:
                continue
            if search and search.lower() not in (view["name"] + view["workflowName"]).lower():
                continue
            out.append(view)
    return sorted(out, key=lambda r: r["created"], reverse=True)


def get_run(run_id: str) -> dict:
    run_dir = _run_dir(run_id)
    if not (run_dir / "run.json").exists():
        raise KeyError(run_id)
    return _view(run_dir)


def start_run(
    *, workflow_id: str, output_resource_id: str, output_path: str, name: Optional[str],
    queue_type: str = "spot", region: Optional[str] = None, profile: Optional[str] = None,
    params_resource_id: Optional[str] = None, params_path: Optional[str] = None, resume: bool = False,
    demo_greeting: Optional[str] = None,
) -> dict:
    """Start a run. With `demo_greeting`, run the bundled local-executor demo instead of a workflow."""
    if queue_type not in ("spot", "ondemand"):
        raise RunError("queueType must be 'spot' or 'ondemand'.")
    if not config.valid_output_path(output_path):
        raise RunError("Output path may contain only letters, numbers, '_', '-' and '/' separators.")
    active = [r for r in list_runs() if r["status"] in ("PENDING", "STARTING", "RUNNING")]
    if len(active) >= MAX_ACTIVE_RUNS:
        raise RunError(f"This app already has {len(active)} active runs (limit {MAX_ACTIVE_RUNS}).")

    region = region or config.DEFAULT_REGION
    info = awsutil.discover(region)
    queue = info["queues"].get(queue_type)
    if not queue:
        raise RunError(f"No enabled {queue_type} Nextflow queue found in {region}.")
    if not info["taskRoleArn"]:
        raise RunError("Could not determine the Batch task role; set NFDASH_TASK_ROLE_ARN.")

    demo = demo_greeting is not None
    if demo:
        if not DEMO_GREETING_RE.match(demo_greeting):
            raise RunError("The greeting may contain only letters, numbers, spaces and . , ! _ -")
        workflow = {"displayName": "Batch hello demo (local executor)", "containers": []}
        workflow_id = "builtin-batch-hello"
    else:
        workflow = registry.get(workflow_id, region)
    bucket = wbcli.find_bucket(output_resource_id)
    ws = wbcli.workspace()

    run_id = uuid.uuid4().hex[:12]
    run_dir = _run_dir(run_id)
    run_dir.mkdir(parents=True)
    key_prefix = "/".join(p for p in (bucket["prefix"], output_path.strip("/"), run_id) if p)
    out_uri = f"s3://{bucket['bucket']}/{key_prefix}"
    work_dir = f"{out_uri}/work"

    src = workflow.get("source") or {"type": "builtin"}
    git_ref = main_script = None
    scm = False
    if demo:
        work_dir = str(run_dir / "work")
        script = run_dir / "src" / "batch_hello.nf"
        script.parent.mkdir(parents=True)
        shutil.copy(DEMO_SCRIPT, script)
        target = str(script)
    elif src["type"] == "git":
        target = f"{src['owner']}/{src['repo']}"
        git_ref = src["ref"]
        main_script = sources.entry_script(src.get("nfKind", "file"), src["path"])
        token = wbcli.github_token()
        if token:
            scm_file = run_dir / "scm"
            scm_file.write_text(
                f"providers {{\n  github {{\n    user = 'x-access-token'\n    password = {_q(token)}\n  }}\n}}\n"
            )
            scm_file.chmod(0o600)
            scm = True
    elif src["type"] == "bucket":
        script = sources.download_bucket_source(
            src["bucketResourceId"], src.get("nfKind", "file"), src["path"], run_dir / "src"
        )
        target = str(script)
    else:
        raise RunError(f"Unsupported workflow source type: {src['type']}")

    params_file = None
    if params_resource_id and params_path:
        pf = sources.download_object(params_resource_id, params_path, run_dir / "params" / Path(params_path).name)
        params_file = str(pf)

    run_config = build_config(
        region=region, queue=queue, task_role=info["taskRoleArn"],
        workspace_uuid=ws["uuid"], run_id=run_id, profile=output_resource_id,
    )
    if demo:
        # Local executor: tasks run on this VM; only the demo's own `aws batch` calls reach Batch.
        run_config = "process.executor = 'local'\n" + f"trace.fields = {_q(TRACE_FIELDS)}\n"
        image = DEMO_IMAGE
        done = jobdefs.ensure(
            [image], region=region, workspace_uuid=ws["uuid"], task_role=info["taskRoleArn"]
        )
        pf = run_dir / "params.json"
        pf.write_text(json.dumps({
            "queue": queue, "jobdef": done["names"][image], "workspace": ws["uuid"],
            "region": region, "greeting": demo_greeting,
        }))
        params_file = str(pf)
        profile = None
    # Nextflow cannot register job definitions here (the policy needs the WorkspaceId tag), so make
    # sure tagged definitions exist for every container this run uses -- including ones that differ
    # from those found when the workflow was added (other profile/params) -- and point Nextflow at them.
    known = set(workflow.get("containers") or [])
    containers, registered_now, discovery_error = [], [], None
    try:
        if demo:
            raise _SkipDiscovery()
        prepared = jobdefs.prepare(
            src, run_dir / "inspect", region=region, profile=profile, params_file=params_file
        )
        containers, registered_now = prepared["images"], prepared["registered"]
        run_config += prepared["overrides"]
    except _SkipDiscovery:
        pass
    except Exception as exc:
        discovery_error = str(exc)
        with open(run_dir / "launcher.log", "a") as log:
            log.write(f"[nfdash] container job-definition setup failed: {exc}\n")
    finally:
        shutil.rmtree(run_dir / "inspect", ignore_errors=True)
    (run_dir / "run.config").write_text(run_config)
    record = {
        "id": run_id,
        "name": name or f"{workflow['displayName']}_job_{now_iso()}",
        "workflowId": workflow_id,
        "workflowName": workflow["displayName"],
        "created": now_iso(),
        "region": region,
        "queue": queue,
        "queueType": queue_type,
        "outputResourceId": output_resource_id,
        "outputUri": out_uri,
        "workDir": work_dir,
        "nextflowProfile": profile,
        "paramsFile": f"{params_resource_id}:{params_path}" if params_file else None,
        "containers": containers,
        "containersNotSeenAtAdd": sorted(set(containers) - known),
        "containersRegisteredAtRun": registered_now,
        "containerSetupError": discovery_error,
    }
    _write_record(run_dir, record)

    args = build_nextflow_args(
        target=target, run_id=run_id, work_dir=work_dir, git_ref=git_ref, main_script=main_script,
        profile=profile, params_file=params_file, resume=resume,
    )
    launcher = run_dir / "launch.sh"
    launcher.write_text(
        build_launcher(run_dir=run_dir, out_uri=out_uri, nextflow_args=args, aws_profile=output_resource_id, scm=scm)
    )
    launcher.chmod(0o700)
    with open(run_dir / "launcher.log", "ab") as log:
        proc = subprocess.Popen(
            ["bash", str(launcher)], stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True
        )
    (run_dir / "pid").write_text(str(proc.pid))
    return _view(run_dir)


def cancel(run_id: str) -> dict:
    run_dir = _run_dir(run_id)
    view = get_run(run_id)
    if view["status"] in config.TERMINAL_STATUSES:
        raise RunError(f"Run is already {view['status']}.")
    (run_dir / "cancelled").write_text(now_iso())
    pid = int((run_dir / "pid").read_text())
    try:
        os.kill(pid, signal.SIGTERM)  # the launcher forwards TERM to Nextflow, which cancels its Batch jobs
    except OSError:
        pass
    return get_run(run_id)


def delete(run_id: str) -> None:
    run_dir = _run_dir(run_id)
    view = get_run(run_id)
    if view["status"] not in config.TERMINAL_STATUSES:
        raise RunError("Cancel the run before deleting it.")
    (run_dir / "deleted").write_text(now_iso())


# ---- logs, trace, reports ---------------------------------------------------------------------


def _s3_text(resource_id: str, uri: str, max_bytes: int = 5_000_000) -> str:
    bucket, key = wbcli.parse_s3_uri(uri)
    body = awsutil.client("s3", profile=resource_id).get_object(Bucket=bucket, Key=key, Range=f"bytes=0-{max_bytes}")
    return body["Body"].read().decode("utf-8", "replace")


def read_log(run_id: str, offset: int = 0, limit: int = 500) -> dict:
    """Run-level log (nextflow.log): local file, falling back to the output bucket copy."""
    run_dir = _run_dir(run_id)
    view = get_run(run_id)
    local = run_dir / "nextflow.log"
    if local.exists():
        text = local.read_text(errors="replace")
    else:
        try:
            text = _s3_text(view["outputResourceId"], f"{view['outputUri']}/nextflow.log")
        except Exception:
            text = ""
    lines = text.splitlines()
    chunk = lines[offset: offset + limit]
    return {
        "messages": [{"message": line} for line in chunk],
        "next": offset + len(chunk) if offset + len(chunk) < len(lines) else None,
        "total": len(lines),
    }


def parse_trace(text: str) -> list[dict]:
    rows = list(csv.DictReader(io.StringIO(text), delimiter="\t"))
    return rows


def trace(run_id: str) -> list[dict]:
    run_dir = _run_dir(run_id)
    view = get_run(run_id)
    local = run_dir / "pipeline_info" / "nf_trace.txt"
    if local.exists():
        return parse_trace(local.read_text(errors="replace"))
    try:
        return parse_trace(_s3_text(view["outputResourceId"], f"{view['outputUri']}/pipeline_info/nf_trace.txt"))
    except Exception:
        return []


def task_log(run_id: str, task_id: str, limit_bytes: int = 200_000) -> dict:
    """Task .command.log/.command.err from the task's S3 work dir (the trace `workdir` column)."""
    view = get_run(run_id)
    row = next((r for r in trace(run_id) if r.get("task_id") == task_id), None)
    if not row or not str(row.get("workdir", "")).startswith("s3://"):
        raise KeyError(task_id)
    workdir = row["workdir"].rstrip("/")
    out = {}
    for name in (".command.log", ".command.err"):
        try:
            out[name] = _s3_text(view["outputResourceId"], f"{workdir}/{name}", limit_bytes)
        except Exception as exc:  # missing file is normal for cached/failed-early tasks
            out[name] = f"(unavailable: {exc.__class__.__name__})"
    return {"task": row, "stdout": out[".command.log"], "stderr": out[".command.err"]}


def report_path(run_id: str, name: str) -> Path:
    if name not in REPORT_FILES:
        raise KeyError(name)
    path = _run_dir(run_id) / "pipeline_info" / name
    if not path.exists():
        raise KeyError(name)
    return path
