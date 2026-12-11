"""FastAPI backend for the Nextflow-on-AWS-Batch dashboard."""
import logging
import shutil
from pathlib import Path
from typing import Optional

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import awsutil, config, jobdefs, registry, runs, sources, wbcli

log = logging.getLogger("nfdash")
app = FastAPI(title="Nextflow on AWS Batch dashboard")
STATIC = Path(__file__).resolve().parent.parent / "static"


@app.on_event("startup")
def _warm_caches():
    wbcli.warm()


@app.exception_handler(wbcli.WbError)
async def _wb_error(_, exc: wbcli.WbError):
    return JSONResponse({"detail": str(exc)}, status_code=503)


@app.exception_handler(ClientError)
async def _aws_error(_, exc: ClientError):
    err = exc.response.get("Error", {})
    status = 403 if err.get("Code") in ("AccessDenied", "AccessDeniedException") else 502
    return JSONResponse({"detail": f"AWS {err.get('Code')}: {err.get('Message')}"}, status_code=status)


@app.exception_handler(BotoCoreError)
async def _boto_error(_, exc: BotoCoreError):
    return JSONResponse({"detail": f"AWS error: {exc}"}, status_code=502)


@app.exception_handler(runs.RunError)
async def _run_error(_, exc: runs.RunError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(KeyError)
async def _not_found(_, exc: KeyError):
    return JSONResponse({"detail": f"Not found: {exc.args[0] if exc.args else ''}"}, status_code=404)


@app.get("/api/config")
def get_config(region: Optional[str] = None):
    ws = wbcli.workspace()
    info = awsutil.discover(region)
    return {"workspace": ws, "buckets": wbcli.s3_resources(), **info}


@app.get("/api/buckets")
def buckets():
    return wbcli.s3_resources()


@app.get("/api/buckets/{resource_id}/nextflow")
def bucket_nextflow(resource_id: str):
    return sources.nf_candidates(sources.list_bucket_paths(resource_id))


@app.get("/api/buckets/{resource_id}/files")
def bucket_files(resource_id: str, suffixes: str = ".json,.yaml,.yml"):
    wanted = tuple(s for s in suffixes.split(",") if s)
    return [p for p in sources.list_bucket_paths(resource_id) if p.endswith(wanted)]


@app.get("/api/git/repo")
def git_repo(url: str):
    try:
        parsed = sources.parse_repo_url(url)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    token, link_reason = wbcli.github_auth()
    gh = sources.GitHub(token)
    try:
        info = gh.repo(parsed["owner"], parsed["repo"])
    except LookupError as exc:
        hint = f" {link_reason}" if link_reason else ""
        raise HTTPException(404, f"{exc}{hint}")
    return {
        **parsed,
        "linked": bool(token),
        "linkMessage": link_reason,
        "defaultBranch": info["default_branch"],
        "branches": gh.refs(parsed["owner"], parsed["repo"], "heads"),
        "tags": gh.refs(parsed["owner"], parsed["repo"], "tags"),
    }


@app.get("/api/git/files")
def git_files(owner: str, repo: str, ref: str):
    gh = sources.GitHub(wbcli.github_token())
    try:
        return sources.nf_candidates(gh.tree_paths(owner, repo, ref))
    except LookupError as exc:
        raise HTTPException(404, str(exc))


class BucketSource(BaseModel):
    type: str = "bucket"
    bucketResourceId: str
    nfKind: str = Field("file", pattern="^(file|folder)$")
    path: str


class GitSource(BaseModel):
    type: str = "git"
    provider: str = "github"
    owner: str
    repo: str
    ref: str
    refType: str = Field("branch", pattern="^(branch|tag)$")
    nfKind: str = Field("file", pattern="^(file|folder)$")
    path: str


class CreateWorkflow(BaseModel):
    displayName: str = Field(min_length=1, max_length=120)
    description: str = ""
    bucketSource: Optional[BucketSource] = None
    gitSource: Optional[GitSource] = None


@app.get("/api/workflows")
def list_workflows():
    return {"workflows": registry.list_all()}


@app.post("/api/workflows", status_code=201)
def create_workflow(req: CreateWorkflow):
    if bool(req.bucketSource) == bool(req.gitSource):
        raise HTTPException(400, "Provide exactly one of bucketSource or gitSource.")
    source = (req.bucketSource or req.gitSource).model_dump()
    containers, registered, warning = [], [], None
    workdir = jobdefs.temp_dir()
    try:
        prepared = jobdefs.prepare(source, workdir, region=config.DEFAULT_REGION)
        containers, registered = prepared["images"], prepared["registered"]
    except Exception as exc:  # the workflow can still be added; containers are then handled at run time
        warning = f"Could not pre-register container job definitions: {exc}"
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    wf = registry.register(req.displayName.strip(), req.description.strip(), source, containers=containers)
    return {**wf, "registeredContainers": registered, "warning": warning}


@app.get("/api/workflows/{workflow_id}")
def get_workflow(workflow_id: str):
    return registry.get(workflow_id)


@app.delete("/api/workflows/{workflow_id}")
def delete_workflow(workflow_id: str):
    return {"deregistered": registry.delete(workflow_id)}


class StartRun(BaseModel):
    workflowId: Optional[str] = None
    demoGreeting: Optional[str] = None
    outputResourceId: str
    outputResourcePath: str
    displayName: Optional[str] = None
    queueType: str = "spot"
    region: Optional[str] = None
    profile: Optional[str] = None
    paramsResourceId: Optional[str] = None
    paramsPath: Optional[str] = None
    resume: bool = False


@app.post("/api/runs", status_code=202)
def start_run(req: StartRun):
    if not req.workflowId and req.demoGreeting is None:
        raise HTTPException(400, "Provide workflowId or demoGreeting.")
    return runs.start_run(
        demo_greeting=req.demoGreeting,
        workflow_id=req.workflowId,
        output_resource_id=req.outputResourceId,
        output_path=req.outputResourcePath.strip("/"),
        name=req.displayName,
        queue_type=req.queueType,
        region=req.region,
        profile=req.profile,
        params_resource_id=req.paramsResourceId,
        params_path=req.paramsPath,
        resume=req.resume,
    )


@app.get("/api/runs")
def list_runs(status: Optional[str] = None, search: Optional[str] = None):
    return {"runs": runs.list_runs(status, search)}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    return runs.get_run(run_id)


@app.post("/api/runs/{run_id}/cancel")
def cancel_run(run_id: str):
    return runs.cancel(run_id)


@app.post("/api/runs/{run_id}/delete", status_code=204)
def delete_run(run_id: str):
    runs.delete(run_id)


@app.get("/api/runs/{run_id}/logs")
def run_logs(run_id: str, offset: int = Query(0, ge=0), limit: int = Query(500, ge=1, le=5000)):
    return runs.read_log(run_id, offset, limit)


@app.get("/api/runs/{run_id}/trace")
def run_trace(run_id: str):
    return {"tasks": runs.trace(run_id)}


@app.get("/api/runs/{run_id}/tasks/{task_id}/logs")
def task_logs(run_id: str, task_id: str):
    return runs.task_log(run_id, task_id)


@app.get("/api/runs/{run_id}/files/{name}")
def run_file(run_id: str, name: str):
    return FileResponse(runs.report_path(run_id, name))


@app.get("/healthz")
def healthz():
    return {"ok": True}


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
