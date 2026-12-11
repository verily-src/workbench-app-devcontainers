"""Workflow source discovery: workspace S3 folders and GitHub, mirroring the Add Workflow stepper."""
import re
from pathlib import Path, PurePosixPath
from typing import Optional
from urllib.parse import urlparse

import httpx

from . import awsutil, wbcli

MAX_KEYS = 5000


def nf_candidates(paths: list[str]) -> dict:
    """Split a list of file paths into Nextflow files and folders that contain a main.nf."""
    files = sorted(p for p in paths if p.endswith(".nf"))
    folders = sorted(
        {str(PurePosixPath(p).parent) if "/" in p else "." for p in files if PurePosixPath(p).name == "main.nf"}
    )
    return {"files": files, "folders": folders}


def entry_script(kind: str, path: str) -> str:
    """Path of the script to run. A folder source resolves to <folder>/main.nf."""
    if kind == "folder":
        return "main.nf" if path in ("", ".") else f"{path.rstrip('/')}/main.nf"
    return path


# ---- workspace buckets -------------------------------------------------------------------------


def _key(bucket: dict, relative: str) -> str:
    parts = [p for p in (bucket["prefix"], relative.strip("/")) if p]
    return "/".join(parts)


def list_bucket_paths(resource_id: str) -> list[str]:
    """Object paths (relative to the resource prefix) under a workspace bucket resource."""
    bucket = wbcli.find_bucket(resource_id)
    s3 = awsutil.client("s3", profile=resource_id)
    base = f"{bucket['prefix']}/" if bucket["prefix"] else ""
    out: list[str] = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket["bucket"], Prefix=base):
        for obj in page.get("Contents", []):
            out.append(obj["Key"][len(base):])
            if len(out) >= MAX_KEYS:
                return out
    return out


def download_bucket_source(resource_id: str, kind: str, path: str, dest: Path) -> Path:
    """Copy a .nf file, or a whole folder containing main.nf, into `dest`. Returns the entry script."""
    bucket = wbcli.find_bucket(resource_id)
    s3 = awsutil.client("s3", profile=resource_id)
    dest.mkdir(parents=True, exist_ok=True)
    if kind == "folder":
        folder = "" if path in ("", ".") else path.strip("/")
        base = _key(bucket, folder)
        prefix = f"{base}/" if base else ""
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket["bucket"], Prefix=prefix):
            for obj in page.get("Contents", []):
                rel = obj["Key"][len(prefix):]
                if not rel or rel.endswith("/"):
                    continue
                target = dest / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                s3.download_file(bucket["bucket"], obj["Key"], str(target))
        return dest / "main.nf"
    target = dest / PurePosixPath(path).name
    s3.download_file(bucket["bucket"], _key(bucket, path), str(target))
    return target


def download_object(resource_id: str, path: str, dest: Path) -> Path:
    bucket = wbcli.find_bucket(resource_id)
    s3 = awsutil.client("s3", profile=resource_id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    s3.download_file(bucket["bucket"], _key(bucket, path), str(dest))
    return dest


# ---- GitHub ------------------------------------------------------------------------------------

_GH_RE = re.compile(r"^/(?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?(?:/(?:tree|blob)/(?P<rest>.+))?/?$")


def parse_repo_url(url: str) -> dict:
    parsed = urlparse(url.strip())
    if parsed.netloc.lower() not in ("github.com", "www.github.com"):
        raise ValueError("Only github.com repositories are supported.")
    match = _GH_RE.match(parsed.path)
    if not match:
        raise ValueError("Expected a URL like https://github.com/<owner>/<repo>")
    return {
        "provider": "github",
        "owner": match.group("owner"),
        "repo": match.group("repo"),
        "refHint": (match.group("rest") or "").split("/")[0] or None,
    }


class GitHub:
    API = "https://api.github.com"

    def __init__(self, token: Optional[str]):
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.http = httpx.Client(base_url=self.API, headers=headers, timeout=30)

    def _get(self, path: str, **params):
        resp = self.http.get(path, params=params)
        if resp.status_code == 404:
            raise LookupError("Repository or ref not found (private repositories need a linked GitHub account).")
        resp.raise_for_status()
        return resp

    def repo(self, owner: str, repo: str) -> dict:
        return self._get(f"/repos/{owner}/{repo}").json()

    def refs(self, owner: str, repo: str, kind: str) -> list[str]:
        """kind: 'heads' (branches) or 'tags'. Follows the Link header like the Workflows page."""
        names: list[str] = []
        url: Optional[str] = f"/repos/{owner}/{repo}/git/refs/{kind}"
        params: dict = {"per_page": 100}
        while url:
            resp = self.http.get(url, params=params)
            if resp.status_code == 404:
                return names
            resp.raise_for_status()
            prefix = f"refs/{kind}/"
            names.extend(r["ref"][len(prefix):] for r in resp.json())
            url = resp.links.get("next", {}).get("url")
            params = {}
        return names

    def tree_paths(self, owner: str, repo: str, ref: str) -> list[str]:
        data = self._get(f"/repos/{owner}/{repo}/git/trees/{ref}", recursive="1").json()
        return [e["path"] for e in data.get("tree", []) if e.get("type") == "blob"]
