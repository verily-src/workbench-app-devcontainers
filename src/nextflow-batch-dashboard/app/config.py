"""Static configuration and small shared helpers."""
import os
import re
from pathlib import Path

DATA_DIR = Path(os.environ.get("NFDASH_DATA_DIR", "/root/work/nextflow-dashboard"))
RUNS_DIR = DATA_DIR / "runs"

# The workspace tag key the Batch policy conditions on (aws:RequestTag/WorkspaceId must equal the
# session's WorkspaceId principal tag, which is the workspace UUID, not the user-facing id).
WORKSPACE_TAG = "WorkspaceId"
APP_TAG_KEY = "vwb-app"
APP_TAG_VALUE = "nextflow-dashboard"

# Registry entries are AWS Batch job definitions with this name prefix.
WF_PREFIX = "vwbwf-"

DEFAULT_REGION = os.environ.get("NFDASH_REGION", "us-east-1")
LOG_GROUP = os.environ.get("NFDASH_LOG_GROUP", "/aws/batch/nextflow")
# Path of the AWS CLI on the Batch *host* AMI, mounted into task containers by Nextflow. Leave
# unset when the task images ship their own `aws` CLI. See README (risks).
NF_AWS_CLI_PATH = os.environ.get("NFDASH_AWS_CLI_PATH", "")

TERMINAL_STATUSES = {"COMPLETED", "FAILED", "CANCELLED", "DELETED"}

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_PATH_RE = re.compile(r"^[\w-]+(?:/[\w-]+)*$")  # same rule as the Workflows page output path


def slugify(text: str, max_len: int = 40) -> str:
    slug = _SLUG_RE.sub("-", text.lower()).strip("-")
    return (slug or "workflow")[:max_len].strip("-") or "workflow"


def valid_output_path(path: str) -> bool:
    return bool(_PATH_RE.match(path))
