"""Unit tests for the pure logic and the registry/run flows (AWS and wb are faked)."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import awsutil, config, registry, runs, sources, wbcli  # noqa: E402

WS = {"uuid": "11111111-2222-3333-4444-555555555555", "id": "my-ws", "name": "My WS"}


def test_slug_and_output_path():
    assert config.slugify("Hello, World! 2") == "hello-world-2"
    assert config.slugify("!!!") == "workflow"
    assert config.valid_output_path("a/b_c-d")
    assert not config.valid_output_path("/abs") and not config.valid_output_path("a b") and not config.valid_output_path("")


def test_nf_candidates_and_entry_script():
    paths = ["main.nf", "modules/x.nf", "pipelines/a/main.nf", "pipelines/a/conf.config", "README.md"]
    c = sources.nf_candidates(paths)
    assert c["files"] == ["main.nf", "modules/x.nf", "pipelines/a/main.nf"]
    assert c["folders"] == [".", "pipelines/a"]
    assert sources.entry_script("folder", ".") == "main.nf"
    assert sources.entry_script("folder", "pipelines/a") == "pipelines/a/main.nf"
    assert sources.entry_script("file", "x/y.nf") == "x/y.nf"


def test_parse_repo_url():
    p = sources.parse_repo_url("https://github.com/nf-core/rnaseq.git")
    assert (p["owner"], p["repo"], p["refHint"]) == ("nf-core", "rnaseq", None)
    assert sources.parse_repo_url("https://github.com/o/r/tree/dev/sub/dir")["refHint"] == "dev"
    with pytest.raises(ValueError):
        sources.parse_repo_url("https://gitlab.com/o/r")


def test_parse_queue_and_s3_uri():
    assert awsutil.parse_queue_name("vwb-v0-3-nf-queue-spot-us-east-1") == {
        "prefix": "vwb-v0-3", "kind": "spot", "region": "us-east-1"}
    assert awsutil.parse_queue_name("something-else") is None
    assert wbcli.parse_s3_uri("Bucket: s3://my-bucket/some/prefix/\n") == ("my-bucket", "some/prefix")
    with pytest.raises(wbcli.WbError):
        wbcli.parse_s3_uri("nothing here")


def test_build_config_carries_workspace_tag_and_roles():
    cfg = runs.build_config(region="us-east-1", queue="q-spot", task_role="arn:aws:iam::1:role/r",
                            workspace_uuid=WS["uuid"], run_id="abc", profile="bkt")
    assert "process.executor = 'awsbatch'" in cfg
    assert f"'WorkspaceId': '{WS['uuid']}'" in cfg
    assert "aws.batch.jobRole = 'arn:aws:iam::1:role/r'" in cfg and "aws.batch.executionRole" in cfg
    assert "aws.batch.cliPath" not in cfg
    assert "aws.batch.cliPath = '/opt/aws'" in runs.build_config(
        region="r", queue="q", task_role="x", workspace_uuid="u", run_id="i", profile="p", cli_path="/opt/aws")


def test_launcher_is_valid_bash_and_syncs_logs(tmp_path):
    args = runs.build_nextflow_args(target="o/r", run_id="abc", work_dir="s3://b/w", git_ref="main",
                                    main_script="a/main.nf", profile="test", params_file="p.json", resume=True)
    assert args[:5] == ["nextflow", "-log", "nextflow.log", "run", "o/r"]
    assert "-r" in args and "-main-script" in args and "-resume" in args
    script = runs.build_launcher(run_dir=tmp_path, out_uri="s3://b/out/abc", nextflow_args=args,
                                 aws_profile="bkt", scm=True)
    assert "exit_code" in script and "aws s3 sync pipeline_info s3://b/out/abc/pipeline_info" in script
    assert "NXF_SCM_FILE" in script
    path = tmp_path / "l.sh"
    path.write_text(script)
    subprocess.run(["bash", "-n", str(path)], check=True)


def test_derive_status(tmp_path):
    rec = {}
    assert runs.derive_status(tmp_path, rec)[0] == "PENDING"
    (tmp_path / "pid").write_text("999999999")
    assert runs.derive_status(tmp_path, rec)[0] == "FAILED"          # dead pid, no exit code
    (tmp_path / "exit_code").write_text("0")
    assert runs.derive_status(tmp_path, rec)[0] == "COMPLETED"
    (tmp_path / "exit_code").write_text("1")
    assert runs.derive_status(tmp_path, rec)[0] == "FAILED"
    (tmp_path / "cancelled").write_text("x")
    assert runs.derive_status(tmp_path, rec)[0] == "CANCELLED"
    (tmp_path / "deleted").write_text("x")
    assert runs.derive_status(tmp_path, rec)[0] == "DELETED"


def test_parse_trace():
    rows = runs.parse_trace("task_id\tname\tstatus\tworkdir\n1\tFOO (1)\tCOMPLETED\ts3://b/w/ab/cd\n")
    assert rows[0]["name"] == "FOO (1)" and rows[0]["workdir"].startswith("s3://")


class FakeBatch:
    """In-memory AWS Batch job-definition registry that enforces the WorkspaceId tag like the policy does."""

    def __init__(self):
        self.defs = []  # dicts with name, revision, status, tags, parameters

    def register_job_definition(self, **kw):
        assert kw["tags"]["WorkspaceId"], "policy requires the WorkspaceId request tag"
        rev = 1 + max([d["revision"] for d in self.defs if d["jobDefinitionName"] == kw["jobDefinitionName"]] or [0])
        self.defs.append({"jobDefinitionName": kw["jobDefinitionName"], "revision": rev, "status": "ACTIVE",
                          "tags": kw["tags"], "parameters": kw["parameters"]})

    def deregister_job_definition(self, jobDefinition):
        name, rev = jobDefinition.rsplit(":", 1)
        for d in self.defs:
            if d["jobDefinitionName"] == name and d["revision"] == int(rev):
                d["status"] = "INACTIVE"

    def get_paginator(self, op):
        outer = self

        class P:
            def paginate(self, status="ACTIVE", jobDefinitionName=None):
                yield {"jobDefinitions": [d for d in outer.defs if d["status"] == status and
                                          (jobDefinitionName is None or d["jobDefinitionName"] == jobDefinitionName)]}
        return P()


@pytest.fixture
def fake_batch(monkeypatch):
    fb = FakeBatch()
    monkeypatch.setattr(awsutil, "client", lambda service, region=None, profile=None: fb)
    monkeypatch.setattr(wbcli, "workspace", lambda: WS)
    return fb


def test_registry_register_list_delete(fake_batch):
    src = {"type": "bucket", "bucketResourceId": "b", "nfKind": "file", "path": "x.nf"}
    wf = registry.register("My Flow", "desc", src)
    assert wf["id"].startswith("vwbwf-my-flow-") and wf["source"] == src
    fake_batch.defs.append({"jobDefinitionName": "vwbwf-other", "revision": 1, "status": "ACTIVE",
                            "tags": {"WorkspaceId": "someone-else"}, "parameters": {registry.PARAM_KEY: "{}"}})
    assert [w["id"] for w in registry.list_all()] == [wf["id"]]          # other workspace's def is hidden
    registry.register  # revisions: add a second revision and make sure delete deregisters all
    fake_batch.register_job_definition(jobDefinitionName=wf["id"], tags={"WorkspaceId": WS["uuid"]},
                                       parameters=fake_batch.defs[0]["parameters"])
    assert registry.delete(wf["id"]) == 2
    assert registry.list_all() == []
    with pytest.raises(KeyError):
        registry.get(wf["id"])
    with pytest.raises(KeyError):
        registry.delete("vwbwf-other")                                    # cannot delete another workspace's def


def test_start_run_writes_files_and_launches(fake_batch, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(awsutil, "discover", lambda region=None: {
        "region": "us-east-1", "account": "1", "prefix": "vwb-v0-3",
        "queues": {"spot": "q-spot", "ondemand": "q-od"}, "taskRoleArn": "arn:aws:iam::1:role/vwb-v0-3-batch-task"})
    monkeypatch.setattr(wbcli, "find_bucket", lambda rid: {"id": rid, "bucket": "bkt", "prefix": "pre"})
    monkeypatch.setattr(wbcli, "github_token", lambda: "ghp_secret")
    monkeypatch.setattr(awsutil, "batch_profile", lambda: "out")
    monkeypatch.setattr(registry, "get", lambda wid, region=None: {
        "displayName": "Flow", "source": {"type": "git", "owner": "o", "repo": "r", "ref": "main",
                                           "nfKind": "folder", "path": "pipelines/a"}})
    launched = {}

    class FakePopen:
        pid = 4242

        def __init__(self, cmd, **kw):
            launched["cmd"] = cmd

    monkeypatch.setattr(runs.subprocess, "Popen", FakePopen)
    view = runs.start_run(workflow_id="vwbwf-x", output_resource_id="out", output_path="results/a",
                          name="job1", queue_type="spot")
    run_dir = config.RUNS_DIR / view["id"]
    assert view["outputUri"] == f"s3://bkt/pre/results/a/{view['id']}"
    cfg = (run_dir / "run.config").read_text()
    assert "process.queue = 'q-spot'" in cfg and WS["uuid"] in cfg
    script = (run_dir / "launch.sh").read_text()
    assert "-main-script pipelines/a/main.nf" in script and "-r main" in script
    assert oct((run_dir / "scm").stat().st_mode & 0o777) == "0o600"
    assert (run_dir / "pid").read_text() == "4242" and launched["cmd"][0] == "bash"
    with pytest.raises(runs.RunError):
        runs.start_run(workflow_id="x", output_resource_id="out", output_path="bad path", name=None)
    monkeypatch.setattr(runs, "_pid_alive", lambda pid: True)
    assert runs.get_run(view["id"])["status"] == "STARTING"
    with pytest.raises(runs.RunError):
        runs.delete(view["id"])  # active runs must be cancelled before deletion
    killed = []
    monkeypatch.setattr(runs.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    assert runs.cancel(view["id"])["status"] == "CANCELLED" and killed
    runs.delete(view["id"])
    assert runs.list_runs() == []


def test_api_smoke(fake_batch, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    assert client.get("/healthz").json() == {"ok": True}
    r = client.post("/api/workflows", json={"displayName": "A", "bucketSource": {"bucketResourceId": "b", "path": "m.nf"}})
    assert r.status_code == 201, r.text
    wf_id = r.json()["id"]
    assert client.get("/api/workflows").json()["workflows"][0]["id"] == wf_id
    assert client.post("/api/workflows", json={"displayName": "bad"}).status_code == 400
    assert client.delete(f"/api/workflows/{wf_id}").json() == {"deregistered": 1}
    assert client.get(f"/api/workflows/{wf_id}").status_code == 404


def test_ecm_base_derived_from_current_server(monkeypatch):
    wbcli._CACHE.clear()
    monkeypatch.delenv("NFDASH_ECM_URL", raising=False)
    outputs = {
        ("status", "--format=json"): json.dumps({"server": "dev-stable", "user": {}}),
        ("server", "list", "--format=json"): json.dumps([
            {"name": "prod", "samUri": "https://workbench.verily.com/api/sam"},
            {"name": "dev-stable", "samUri": "https://workbench-dev.verily.com/api/sam"}]),
    }
    monkeypatch.setattr(wbcli, "run", lambda args, timeout=60: outputs[tuple(args)])
    assert wbcli.ecm_base() == "https://workbench-dev.verily.com/api/ecm"


def test_github_auth_reports_expired_link_instead_of_crashing(monkeypatch):
    wbcli._CACHE.clear()
    monkeypatch.delenv("NFDASH_GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("NFDASH_ECM_URL", "https://ecm.example/api/ecm")
    monkeypatch.setattr(wbcli, "access_token", lambda: "t")

    class Resp:
        def __init__(self, code, body):
            self.status_code, self._body, self.text = code, body, json.dumps(body)

        def json(self):
            return self._body

    monkeypatch.setattr(wbcli.httpx, "get", lambda *a, **k: Resp(403, {"message": "linked account has expired"}))
    assert wbcli.github_auth() == (None, "linked account has expired")
    monkeypatch.setattr(wbcli.httpx, "get", lambda *a, **k: Resp(200, {"accessToken": "gho_x"}))
    assert wbcli.github_auth() == ("gho_x", None)

    def boom(*a, **k):
        raise wbcli.httpx.ConnectError("no route")
    monkeypatch.setattr(wbcli.httpx, "get", boom)
    token, reason = wbcli.github_auth()
    assert token is None and "credentials service" in reason


def test_jobdefs_names_and_overrides():
    from app import jobdefs

    assert jobdefs.def_name("quay.io/nextflow/bash") == "vwbnf-quay-io-nextflow-bash"
    long = "registry.example.com/" + "a" * 150
    name = jobdefs.def_name(long)
    assert len(name) <= 128 and name.startswith("vwbnf-")

    procs = jobdefs.parse_inspect('{"processes":[{"name":"A","container":"ubuntu:22.04"},{"name":"B","container":null}]}')
    assert procs == [{"name": "A", "image": "ubuntu:22.04"}]
    flat = (
        "process.container = 'quay.io/nextflow/bash'\n"
        "process.'withName:FOO'.container = 'biocontainers/foo:1'\n"
        "process.cpus = 2\n"
        "process.'withName:BAR'.container = 'job-definition://already'\n"
    )
    cfg = jobdefs.parse_config_flat(flat)
    assert [c["key"] for c in cfg] == ["process.container", "process.'withName:FOO'.container"]
    found = {"processes": procs, "configured": cfg}
    names = {i: jobdefs.def_name(i) for i in ("ubuntu:22.04", "quay.io/nextflow/bash", "biocontainers/foo:1")}
    text = jobdefs.override_config(found, names)
    assert "process.container = 'job-definition://vwbnf-quay-io-nextflow-bash'" in text
    assert "process { withName: 'A' { container = 'job-definition://vwbnf-ubuntu-22-04' } }" in text


def test_parse_inspect_ignores_launcher_banner():
    from app import jobdefs

    out = 'Downloading nextflow dependencies. It may require a few seconds, please wait .. \x1b[K{"processes": [{"name": "A", "container": "x:1"}]}\n'
    assert jobdefs.parse_inspect(out) == [{"name": "A", "image": "x:1"}]


def test_batch_profile_skips_external_bucket(monkeypatch):
    from app import awsutil, wbcli

    monkeypatch.delenv("NFDASH_BATCH_PROFILE", raising=False)
    res = [
        {"id": "ext", "type": "AWS_S3_EXTERNAL_BUCKET", "bucket": "b", "prefix": ""},
        {"id": "folder", "type": "AWS_S3_STORAGE_FOLDER", "bucket": "c", "prefix": ""},
    ]
    monkeypatch.setattr(wbcli, "s3_resources", lambda: res)
    assert awsutil.batch_profile() == "folder"
    monkeypatch.setattr(wbcli, "s3_resources", lambda: res[:1])
    assert awsutil.batch_profile() == "ext"
