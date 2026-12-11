"""Thin wrappers around the `wb` CLI (workspace, resources, access token) and ECM."""
import json
import os
import re
import subprocess
import time
from typing import Any, Optional

import httpx

_CACHE: dict[str, tuple[float, Any]] = {}


class WbError(RuntimeError):
    pass


def _cached(key: str, ttl: float, fn):
    now = time.time()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    value = fn()
    _CACHE[key] = (now, value)
    return value


def run(args: list[str], timeout: int = 60) -> str:
    try:
        proc = subprocess.run(
            ["wb", *args], capture_output=True, text=True, timeout=timeout, check=False
        )
    except FileNotFoundError as exc:
        raise WbError("The Workbench CLI (wb) is not installed yet; startup may still be running.") from exc
    if proc.returncode != 0:
        raise WbError(f"wb {' '.join(args)} failed: {(proc.stderr or proc.stdout).strip()[:500]}")
    return proc.stdout


def workspace() -> dict:
    """Return {uuid, id, name}. `uuid` is what the Batch tag policy and the AWS session use."""

    def load():
        env_uuid = os.environ.get("WORKBENCH_WORKSPACE_UUID")
        info: dict = {}
        try:
            info = json.loads(run(["workspace", "describe", "--format=json"]))
        except WbError:
            if not env_uuid:
                raise
        return {
            "uuid": info.get("uuid") or env_uuid,
            "id": info.get("id", ""),
            "name": info.get("name") or info.get("displayName") or info.get("id", ""),
        }

    return _cached("workspace", 300, load)


def s3_resources() -> list[dict]:
    """Workspace S3 buckets/folders: [{id, type, bucket, prefix}]. `id` doubles as the AWS profile name."""

    def load():
        raw = json.loads(run(["resource", "list", "--format=json"]))
        out = []
        for res in raw:
            rtype = res.get("resourceType", "")
            if not rtype.startswith("AWS_S3"):
                continue
            ref = res.get("referencedResource") or {}
            bucket = ref.get("bucketName") or ref.get("bucket") or ""
            prefix = ref.get("prefix") or ref.get("folderPrefix") or ""
            if not bucket:
                bucket, prefix = resolve_s3(res["id"])
            out.append({"id": res["id"], "type": rtype, "bucket": bucket, "prefix": prefix.strip("/")})
        return out

    return _cached("s3_resources", 60, load)


_S3_URI_RE = re.compile(r"s3://([^/\s]+)/?(\S*)")


def parse_s3_uri(text: str) -> tuple[str, str]:
    match = _S3_URI_RE.search(text)
    if not match:
        raise WbError(f"Could not find an s3:// URI in: {text.strip()[:200]}")
    return match.group(1), match.group(2).strip("/")


def resolve_s3(resource_id: str) -> tuple[str, str]:
    return parse_s3_uri(run(["resource", "resolve", f"--id={resource_id}"]))


def find_bucket(resource_id: str) -> dict:
    for res in s3_resources():
        if res["id"] == resource_id:
            return res
    raise WbError(f"Unknown workspace bucket resource: {resource_id}")


def access_token() -> str:
    return run(["auth", "print-access-token"]).strip()


def ecm_base() -> str:
    if os.environ.get("NFDASH_ECM_URL"):
        return os.environ["NFDASH_ECM_URL"].rstrip("/")

    def load():
        status = json.loads(run(["server", "status", "--format=json"]))
        url = status.get("externalCredsUri") or status.get("ecmUri")
        if not url:
            raise WbError("Could not determine the ECM URL; set NFDASH_ECM_URL.")
        return url.rstrip("/")

    return _cached("ecm", 3600, load)


def github_token() -> Optional[str]:
    """The user's linked GitHub OAuth token from ECM, same source as the Workflows page.

    Returns None when the account is not linked (ECM 403/404).
    """
    if os.environ.get("NFDASH_GITHUB_TOKEN"):
        return os.environ["NFDASH_GITHUB_TOKEN"]
    url = f"{ecm_base()}/api/oauth/v1/github/access-token"
    resp = httpx.get(url, headers={"Authorization": f"Bearer {access_token()}"}, timeout=20)
    if resp.status_code in (403, 404):
        return None
    resp.raise_for_status()
    body = resp.text.strip()
    try:
        parsed = resp.json()
        if isinstance(parsed, dict):
            return parsed.get("accessToken") or parsed.get("token")
        return str(parsed)
    except ValueError:
        return body.strip('"')
