"""Thin wrappers around the `wb` CLI (workspace, resources, access token) and ECM."""
import json
import os
import re
import subprocess
import threading
import time
from typing import Any, Optional

import httpx

_CACHE: dict[str, tuple[float, Any]] = {}


class WbError(RuntimeError):
    pass


_LOCK = threading.Lock()
_REFRESHING: set[str] = set()


def _cached(key: str, ttl: float, fn):
    """Cache with stale-while-revalidate: `wb` calls can take 15s+, so once a value exists it is
    always returned immediately and refreshed in the background after `ttl` seconds."""
    now = time.time()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    if hit:
        with _LOCK:
            start = key not in _REFRESHING
            if start:
                _REFRESHING.add(key)
        if start:
            def refresh():
                try:
                    _CACHE[key] = (time.time(), fn())
                except Exception:  # keep serving the stale value; the next call retries
                    pass
                finally:
                    with _LOCK:
                        _REFRESHING.discard(key)

            threading.Thread(target=refresh, daemon=True).start()
        return hit[1]
    value = fn()
    _CACHE[key] = (time.time(), value)
    return value


def warm() -> None:
    """Prime the slow `wb` lookups in the background at app start."""
    for fn in (workspace, s3_resources):
        threading.Thread(target=lambda f=fn: _safe(f), daemon=True).start()


def _safe(fn) -> None:
    try:
        fn()
    except Exception:
        pass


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

    return _cached("workspace", 3600, load)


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

    return _cached("s3_resources", 600, load)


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
    """ECM base URL for the current Workbench server.

    `wb server status` only reports health ("OKAY"), and `wb server list` has no ECM field, so
    derive it from the current server's SAM URI: <host>/api/sam -> <host>/api/ecm.
    """
    if os.environ.get("NFDASH_ECM_URL"):
        return os.environ["NFDASH_ECM_URL"].rstrip("/")

    def load():
        current = json.loads(run(["status", "--format=json"])).get("server")
        name = current.get("name") if isinstance(current, dict) else current
        servers = json.loads(run(["server", "list", "--format=json"]))
        server = next((s for s in servers if s.get("name") == name), None)
        sam = (server or {}).get("samUri", "")
        if not sam.endswith("/api/sam"):
            raise WbError(f"Could not determine the ECM URL for server {name!r}; set NFDASH_ECM_URL.")
        return sam[: -len("/api/sam")] + "/api/ecm"

    return _cached("ecm", 3600, load)


def github_auth() -> tuple[Optional[str], Optional[str]]:
    """(token, reason): the user's linked GitHub OAuth token from ECM, same source as the Workflows page.

    When no usable token is available, token is None and reason says why, so public repositories
    can still be used.
    """
    if os.environ.get("NFDASH_GITHUB_TOKEN"):
        return os.environ["NFDASH_GITHUB_TOKEN"], None
    try:
        url = f"{ecm_base()}/api/oauth/v1/github/access-token"
        resp = httpx.get(url, headers={"Authorization": f"Bearer {access_token()}"}, timeout=20)
    except (WbError, httpx.HTTPError) as exc:
        return None, f"Could not reach the Workbench credentials service: {exc}"
    if resp.status_code in (403, 404):
        try:
            detail = resp.json().get("message") or ""
        except ValueError:
            detail = ""
        return None, detail or "Your GitHub account is not linked in Workbench."
    if resp.status_code >= 400:
        return None, f"Workbench credentials service returned HTTP {resp.status_code}."
    try:
        parsed = resp.json()
        token = (parsed.get("accessToken") or parsed.get("token")) if isinstance(parsed, dict) else str(parsed)
    except ValueError:
        token = resp.text.strip().strip('"')
    return (token or None), (None if token else "The credentials service returned no token.")


def github_token() -> Optional[str]:
    return github_auth()[0]
