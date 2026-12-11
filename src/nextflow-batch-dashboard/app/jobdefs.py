"""Pre-registered, tagged Batch job definitions for the containers a Nextflow workflow uses.

The Workbench Batch policy only allows RegisterJobDefinition when the request carries the
WorkspaceId tag, but Nextflow registers its own per-container definitions untagged. So the app
registers tagged definitions itself (`vwbnf-<image>`) when a workflow is added, and again at run
time for any container not seen before. The run config then points each container at its definition
with `job-definition://<name>`, which makes Nextflow use it as is and never register anything.

Containers are discovered statically: `nextflow inspect` (containers set by process directives)
plus `nextflow config -flat` (containers set in config). Containers computed per task at run time
cannot be found this way.
"""
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from . import awsutil, config, sources, wbcli

NF_PREFIX = "vwbnf-"
JOB_DEF_URI = "job-definition://"
_NAME_RE = re.compile(r"[^a-zA-Z0-9\-_]+")
_CONFIG_LINE = re.compile(r"^(?P<key>process\..*\bcontainer)\s*=\s*(?P<q>['\"])(?P<image>.+)(?P=q)\s*$")
PLACEHOLDER_COMMAND = ["true"]


class DiscoveryError(RuntimeError):
    pass


def def_name(image: str) -> str:
    """Same normalisation Nextflow applies to image names, under our own prefix."""
    name = _NAME_RE.sub("-", image)
    if len(name) > 100:
        name = name[:40] + "-" + hashlib.md5(image.encode()).hexdigest()
    return NF_PREFIX + name


# ---- discovery ---------------------------------------------------------------------------------


def parse_inspect(output: str) -> list[dict]:
    """[{'name': process, 'image': container}] from `nextflow inspect -format json`."""
    # The first Nextflow call in a fresh container prints "Downloading nextflow dependencies..." to
    # stdout before the JSON, so decode from the first brace.
    start = output.find("{")
    try:
        if start < 0:
            raise ValueError("no JSON object in output")
        data, _ = json.JSONDecoder().raw_decode(output[start:])
    except ValueError as exc:
        raise DiscoveryError(f"Could not parse `nextflow inspect` output: {exc}")
    return [
        {"name": p["name"], "image": p["container"]}
        for p in data.get("processes", [])
        if p.get("name") and p.get("container")
    ]


def parse_config_flat(output: str) -> list[dict]:
    """[{'key': 'process.container', 'image': ...}] from `nextflow config -flat`."""
    out = []
    for line in output.splitlines():
        m = _CONFIG_LINE.match(line.strip())
        if m and not m.group("image").startswith(JOB_DEF_URI):
            out.append({"key": m.group("key"), "image": m.group("image")})
    return out


def _nextflow(args: list[str], cwd: Path, env: Optional[dict] = None, timeout: int = 180) -> str:
    full_env = {**os.environ, "NXF_ANSI_LOG": "false", **(env or {})}
    try:
        proc = subprocess.run(
            ["nextflow", "-log", os.devnull, *args], cwd=cwd, env=full_env, capture_output=True,
            text=True, timeout=timeout, stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise DiscoveryError(f"`nextflow {args[0]}` timed out after {timeout}s.")
    if proc.returncode != 0:
        raise DiscoveryError((proc.stderr or proc.stdout).strip()[-600:] or f"`nextflow {args[0]}` failed")
    return proc.stdout


def discover(script: Path, *, profile: Optional[str] = None, params_file: Optional[str] = None) -> dict:
    """Containers used by the workflow at `script` (a local file inside its project directory)."""
    cwd = script.parent
    flags = []
    if profile:
        flags += ["-profile", profile]
    inspect_flags = list(flags) + (["-params-file", params_file] if params_file else [])
    processes = parse_inspect(_nextflow(["inspect", str(script), "-format", "json", *inspect_flags], cwd))
    # `config` reads the project's nextflow.config in cwd; a failure here only loses config-level containers
    try:
        configured = parse_config_flat(_nextflow(["config", "-flat", *flags, str(script.parent)], cwd))
    except DiscoveryError:
        configured = []
    images = sorted({p["image"] for p in processes} | {c["image"] for c in configured})
    return {"processes": processes, "configured": configured, "images": images}


def clone_git(owner: str, repo: str, ref: str, dest: Path, token: Optional[str] = None) -> Path:
    """Shallow clone for static inspection (the run itself lets Nextflow pull the repo)."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    if token:
        import base64

        auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.extraHeader",
                   GIT_CONFIG_VALUE_0=f"Authorization: Basic {auth}")
    proc = subprocess.run(
        ["git", "clone", "--depth", "1", "--branch", ref, f"https://github.com/{owner}/{repo}.git", str(dest)],
        env=env, capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        raise DiscoveryError(f"Could not clone {owner}/{repo}@{ref}: {proc.stderr.strip()[-300:]}")
    return dest


# ---- registration ------------------------------------------------------------------------------


def _spec(image: str, *, task_role: str, log_group: str, cli_path: str) -> dict:
    props = {
        "image": image,
        "command": PLACEHOLDER_COMMAND,
        "resourceRequirements": [{"type": "VCPU", "value": "1"}, {"type": "MEMORY", "value": "1024"}],
        "jobRoleArn": task_role,
        "executionRoleArn": task_role,
    }
    if log_group:
        props["logConfiguration"] = {
            "logDriver": "awslogs",
            "options": {"awslogs-region": config.DEFAULT_REGION, "awslogs-group": log_group},
        }
    if cli_path:  # same read-only mount Nextflow adds for `aws.batch.cliPath`
        host = str(Path(cli_path).parent.parent)
        props["mountPoints"] = [{"sourceVolume": "aws-cli", "containerPath": host, "readOnly": True}]
        props["volumes"] = [{"name": "aws-cli", "host": {"sourcePath": host}}]
    return props


def _matches(existing: dict, props: dict) -> bool:
    got = existing.get("containerProperties") or {}
    return (
        got.get("image") == props["image"]
        and got.get("jobRoleArn") == props["jobRoleArn"]
        and got.get("executionRoleArn") == props["executionRoleArn"]
        and (got.get("logConfiguration") or {}).get("options", {}).get("awslogs-group")
        == (props.get("logConfiguration") or {}).get("options", {}).get("awslogs-group")
        and bool(got.get("mountPoints")) == bool(props.get("mountPoints"))
    )


def ensure(
    images: list[str], *, region: str, workspace_uuid: str, task_role: str,
    log_group: str = config.LOG_GROUP, cli_path: str = config.NF_AWS_CLI_PATH,
) -> dict:
    """Make sure a tagged job definition exists for each image. Returns {image: def name} plus
    the images that had to be newly registered under 'registered'."""
    batch = awsutil.client("batch", region)
    names: dict[str, str] = {}
    registered: list[str] = []
    for image in images:
        name = def_name(image)
        props = _spec(image, task_role=task_role, log_group=log_group, cli_path=cli_path)
        existing = []
        for page in batch.get_paginator("describe_job_definitions").paginate(jobDefinitionName=name, status="ACTIVE"):
            existing.extend(page["jobDefinitions"])
        current = [
            jd for jd in existing
            if (jd.get("tags") or {}).get(config.WORKSPACE_TAG) == workspace_uuid
        ]
        if not any(_matches(jd, props) for jd in current):
            batch.register_job_definition(
                jobDefinitionName=name, type="container", platformCapabilities=["EC2"],
                containerProperties=props,
                tags={config.WORKSPACE_TAG: workspace_uuid, config.APP_TAG_KEY: config.APP_TAG_VALUE},
            )
            registered.append(image)
        names[image] = name
    return {"names": names, "registered": registered}


def override_config(found: dict, names: dict[str, str]) -> str:
    """Nextflow config pointing every discovered container at its pre-registered definition."""
    def q(v: str) -> str:
        return "'" + v.replace("\\", "\\\\").replace("'", "\\'") + "'"

    lines = [f"{c['key']} = {q(JOB_DEF_URI + names[c['image']])}" for c in found["configured"] if c["image"] in names]
    for p in found["processes"]:
        if p["image"] in names:
            lines.append(f"process {{ withName: {q(p['name'])} {{ container = {q(JOB_DEF_URI + names[p['image']])} }} }}")
    return "\n".join(lines) + ("\n" if lines else "")


def temp_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="nfdash-inspect-"))


def prepare(
    source: dict, workdir: Path, *, region: str, profile: Optional[str] = None,
    params_file: Optional[str] = None,
) -> dict:
    """Discover a workflow's containers and make sure tagged job definitions exist for them.

    Returns {'found', 'names', 'registered', 'images', 'overrides'}; raises DiscoveryError."""
    workdir.mkdir(parents=True, exist_ok=True)
    if source["type"] == "git":
        repo = clone_git(source["owner"], source["repo"], source["ref"], workdir / "repo", wbcli.github_token())
        script = repo / sources.entry_script(source.get("nfKind", "file"), source["path"])
    elif source["type"] == "bucket":
        script = sources.download_bucket_source(
            source["bucketResourceId"], source.get("nfKind", "file"), source["path"], workdir / "src"
        )
    else:
        raise DiscoveryError(f"Unsupported workflow source type: {source['type']}")
    if not script.exists():
        raise DiscoveryError(f"Workflow script not found: {script.name}")
    found = discover(script, profile=profile, params_file=params_file)
    info = awsutil.discover(region)
    if not info["taskRoleArn"]:
        raise DiscoveryError("Could not determine the Batch task role.")
    done = ensure(found["images"], region=region, workspace_uuid=wbcli.workspace()["uuid"], task_role=info["taskRoleArn"])
    return {
        "found": found, "images": found["images"], "names": done["names"], "registered": done["registered"],
        "overrides": override_config(found, done["names"]),
    }
