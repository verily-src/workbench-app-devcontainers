"""boto3 sessions using the workspace's AWS profiles, plus Batch discovery."""
import os
import re
import time
from typing import Optional

import boto3

from . import config, wbcli

_sessions: dict[str, tuple[float, boto3.Session]] = {}


def session(profile: Optional[str] = None) -> boto3.Session:
    profile = profile or batch_profile()
    hit = _sessions.get(profile)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    sess = boto3.Session(profile_name=profile, region_name=config.DEFAULT_REGION)
    _sessions[profile] = (time.time(), sess)
    return sess


def batch_profile() -> str:
    """Profile for Batch API calls and the Nextflow process: one that carries the workspace-user role."""
    if os.environ.get("NFDASH_BATCH_PROFILE"):
        return os.environ["NFDASH_BATCH_PROFILE"]
    buckets = wbcli.s3_resources()
    if not buckets:
        raise wbcli.WbError("No S3 bucket resources in this workspace to take AWS credentials from.")
    # An external-bucket profile resolves to the external-access role, which has no Batch permissions;
    # controlled buckets/folders resolve to workspace-user, which does.
    for res in buckets:
        if res["type"] != "AWS_S3_EXTERNAL_BUCKET":
            return res["id"]
    return buckets[0]["id"]


def client(service: str, region: Optional[str] = None, profile: Optional[str] = None):
    return session(profile).client(service, region_name=region or config.DEFAULT_REGION)


_QUEUE_RE = re.compile(r"^(?P<prefix>.+)-nf-queue-(?P<kind>spot|ondemand)-(?P<region>[a-z0-9-]+)$")


def parse_queue_name(name: str) -> Optional[dict]:
    match = _QUEUE_RE.match(name)
    return match.groupdict() if match else None


def discover(region: Optional[str] = None) -> dict:
    """Find the Nextflow queues and derive the static task role for a region."""
    region = region or config.DEFAULT_REGION
    batch = client("batch", region)
    queues: dict[str, str] = {}
    prefix = None
    paginator = batch.get_paginator("describe_job_queues")
    for page in paginator.paginate():
        for queue in page["jobQueues"]:
            parsed = parse_queue_name(queue["jobQueueName"])
            if parsed and parsed["region"] == region and queue["state"] == "ENABLED":
                queues[parsed["kind"]] = queue["jobQueueName"]
                prefix = parsed["prefix"]
    account = client("sts", region).get_caller_identity()["Account"]
    role = os.environ.get("NFDASH_TASK_ROLE_ARN") or (
        f"arn:aws:iam::{account}:role/{prefix}-batch-task" if prefix else None
    )
    return {"region": region, "account": account, "queues": queues, "taskRoleArn": role, "prefix": prefix}
