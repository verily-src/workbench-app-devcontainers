"""Workflow registry backed by AWS Batch job definitions.

Adding a workflow registers a job definition (`vwbwf-<slug>-<id>`) tagged with the workspace UUID;
the workflow's source (bucket or git) is stored in the definition's `parameters`. Deleting a
workflow deregisters every active revision. The definition is a registry record only: Nextflow
registers its own per-container job definitions at run time.
"""
import json
import time
import uuid
from typing import Optional

from botocore.exceptions import ClientError

from . import awsutil, config, wbcli

PARAM_KEY = "vwb_workflow"
DELETED_TAG = "vwb-deleted"
_PLACEHOLDER_IMAGE = "public.ecr.aws/docker/library/busybox:stable"


def new_workflow_id(display_name: str) -> str:
    return f"{config.WF_PREFIX}{config.slugify(display_name, 40)}-{uuid.uuid4().hex[:8]}"


def encode(display_name: str, description: str, source: dict, containers: Optional[list] = None) -> str:
    return json.dumps(
        {
            "displayName": display_name,
            "description": description or "",
            "type": "NEXTFLOW",
            "source": source,
            "containers": containers or [],
            "created": int(time.time()),
        },
        separators=(",", ":"),
    )


def decode(job_def: dict) -> Optional[dict]:
    raw = (job_def.get("parameters") or {}).get(PARAM_KEY)
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    data["id"] = job_def["jobDefinitionName"]
    data["revision"] = job_def.get("revision")
    return data


def register(display_name: str, description: str, source: dict, region: Optional[str] = None, containers: Optional[list] = None) -> dict:
    ws = wbcli.workspace()
    wf_id = new_workflow_id(display_name)
    batch = awsutil.client("batch", region)
    batch.register_job_definition(
        jobDefinitionName=wf_id,
        type="container",
        platformCapabilities=["EC2"],
        parameters={PARAM_KEY: encode(display_name, description, source, containers)},
        containerProperties={
            "image": _PLACEHOLDER_IMAGE,
            "command": ["true"],
            "resourceRequirements": [
                {"type": "VCPU", "value": "1"},
                {"type": "MEMORY", "value": "512"},
            ],
        },
        tags={config.WORKSPACE_TAG: ws["uuid"], config.APP_TAG_KEY: config.APP_TAG_VALUE},
    )
    return get(wf_id, region)


def _active_definitions(region: Optional[str], name: Optional[str] = None) -> list[dict]:
    batch = awsutil.client("batch", region)
    kwargs = {"status": "ACTIVE"}
    if name:
        kwargs["jobDefinitionName"] = name
    out = []
    for page in batch.get_paginator("describe_job_definitions").paginate(**kwargs):
        out.extend(page["jobDefinitions"])
    return out


def _mine(job_defs: list[dict]) -> list[dict]:
    ws_uuid = wbcli.workspace()["uuid"]
    return [
        jd
        for jd in job_defs
        if jd["jobDefinitionName"].startswith(config.WF_PREFIX)
        and (jd.get("tags") or {}).get(config.WORKSPACE_TAG) == ws_uuid
        and (jd.get("tags") or {}).get(DELETED_TAG) != "true"
    ]


def list_all(region: Optional[str] = None) -> list[dict]:
    latest: dict[str, dict] = {}
    for jd in _mine(_active_definitions(region)):
        name = jd["jobDefinitionName"]
        if name not in latest or jd["revision"] > latest[name]["revision"]:
            latest[name] = jd
    workflows = [w for w in (decode(jd) for jd in latest.values()) if w]
    return sorted(workflows, key=lambda w: w["displayName"].lower())


def get(wf_id: str, region: Optional[str] = None) -> dict:
    defs = _mine(_active_definitions(region, wf_id))
    if not defs:
        raise KeyError(wf_id)
    wf = decode(max(defs, key=lambda jd: jd["revision"]))
    if not wf:
        raise KeyError(wf_id)
    return wf


def delete(wf_id: str, region: Optional[str] = None) -> int:
    """Deregister every active revision. Returns the number removed.

    If the workspace-user policy denies DeregisterJobDefinition, fall back to tagging the revision
    `vwb-deleted=true` (TagResource is allowed with the WorkspaceId tag); deleted entries are hidden
    from the list, though the definition itself stays ACTIVE in Batch."""
    defs = _mine(_active_definitions(region, wf_id))
    if not defs:
        raise KeyError(wf_id)
    batch = awsutil.client("batch", region)
    ws_uuid = wbcli.workspace()["uuid"]
    for jd in defs:
        try:
            batch.deregister_job_definition(jobDefinition=f"{jd['jobDefinitionName']}:{jd['revision']}")
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") not in ("AccessDeniedException", "AccessDenied"):
                raise
            batch.tag_resource(
                resourceArn=jd["jobDefinitionArn"], tags={config.WORKSPACE_TAG: ws_uuid, DELETED_TAG: "true"}
            )
    return len(defs)
