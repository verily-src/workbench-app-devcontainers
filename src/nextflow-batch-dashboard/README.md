# nextflow-batch-dashboard

A Workbench custom app that re-creates the **Workflows** page for AWS workspaces, running Nextflow on
**AWS Batch** with Nextflow's native `awsbatch` executor.

- **Setup tab** – add a Nextflow workflow from a **GitHub repository** (branch/tag, single `.nf` file or
  a folder with `main.nf`, using your Workbench-linked GitHub account for private repos) or from a
  **workspace S3 bucket**; run it; delete it.
- **Job status tab** – run table with live status, run detail with task table (from the Nextflow
  trace), run-level log (`nextflow.log`), per-task `.command.log`/`.command.err`, Nextflow
  report/timeline, abort and delete.

## How it works

| Workflows page behaviour | This app |
|---|---|
| Add workflow stores a flexible resource in the workspace | Registers an **AWS Batch job definition** `vwbwf-<name>-<id>` tagged `WorkspaceId=<workspace uuid>`; the source (bucket or git) is stored in the definition's `parameters`. Registry record only: it is never submitted. |
| Delete workflow | **Deregisters** every active revision of that job definition. Past runs are unaffected. |
| Run: output bucket + folder | Same dropdown of the workspace's S3 bucket resources and a folder; output goes to `<bucket>/<prefix>/<folder>/<runId>/` (`nextflow.log`, `pipeline_info/`, `work/`). |
| GCP head job + `google-batch` | Nextflow runs **inside this container** (no head job) with `process.executor = 'awsbatch'`; Nextflow submits one Batch job per task to the Spot or On-Demand queue and registers its own per-image job definitions. |
| Logs from the output bucket | The launcher mirrors `nextflow.log`, `pipeline_info/` and `run.json` to the run's output folder every 30 s and at exit; the Status page reads the local file and falls back to the bucket copy. Task logs are read from the task work dir in S3. |

Run state is kept on the app's persistent volume (`/root/work/nextflow-dashboard/runs/<id>/`).

### Identity and isolation

The app uses the user's own workspace AWS profiles (`AWS_CONFIG_FILE=/root/.workbench/workspace.conf`;
each bucket resource id is a profile name), i.e. the `…-workspace-user` role. That role may only
register job definitions and submit jobs **tagged with the workspace's own `WorkspaceId`**, and may
pass only the static `…-batch-task` role. Nextflow adds the tag via `process.resourceLabels`.
No broader identity is introduced.

## Requirements in the AWS account

- The Batch feature enabled in `vwb-analysis-plane` (`features.batch.enabled = true`), which creates
  the queues `<prefix>-nf-queue-spot-<region>` / `<prefix>-nf-queue-ondemand-<region>` and the role
  `<prefix>-batch-task`. The app discovers both automatically (override with `NFDASH_TASK_ROLE_ARN`).

## Configuration (environment variables)

| Variable | Default | Purpose |
|---|---|---|
| `NFDASH_REGION` | `us-east-1` | Region whose queues are used |
| `NFDASH_BATCH_PROFILE` | first bucket resource | AWS profile for Batch API calls |
| `NFDASH_TASK_ROLE_ARN` | derived from the queue prefix | Job/execution role for Batch tasks |
| `NFDASH_LOG_GROUP` | `/aws/batch/nextflow` | CloudWatch log group set on Nextflow's job definitions |
| `NFDASH_AWS_CLI_PATH` | unset | `aws.batch.cliPath` (AWS CLI location on the Batch host AMI) |
| `NFDASH_MAX_ACTIVE_RUNS` | `5` | Concurrent Nextflow head processes allowed in this container |
| `NFDASH_ECM_URL`, `NFDASH_GITHUB_TOKEN` | derived / unset | Override the ECM URL or supply a GitHub token directly |

## Known limitations and things to verify on a real pod

These could not be exercised outside a Workbench pod and need a first run to confirm:

1. **Deregistering may be denied.** The workspace-user policy lists `batch:DeregisterJobDefinition`
   under a `aws:RequestTag/WorkspaceId` condition, but a deregister request carries no tags, so AWS
   will likely deny it. If workflow **delete** fails with `AccessDenied`, the infra policy needs a
   separate statement for `DeregisterJobDefinition` conditioned on `aws:ResourceTag/WorkspaceId`.
2. **AWS CLI inside task containers.** Nextflow's `awsbatch` executor needs the `aws` CLI in each
   task container, or `aws.batch.cliPath` pointing at one on the host AMI. The compute environments
   use the default ECS AMI; if tasks fail on `aws: command not found`, set `NFDASH_AWS_CLI_PATH`
   (requires an AMI with the CLI) or use task images that include it.
3. **Tag propagation.** The app relies on Nextflow's `process.resourceLabels` producing the
   `WorkspaceId` tag on `RegisterJobDefinition` and `SubmitJob`. If those calls are denied, check how
   Nextflow 25.10 applies labels on AWS Batch.
4. **Log group.** `aws.batch.logsGroup` points at `/aws/batch/nextflow`. The task role can create
   log streams but not the group, so the group must already exist.
5. **S3 resource field names.** Bucket/prefix come from `wb resource list --format=json`
   (`referencedResource.bucketName`/`prefix`) with `wb resource resolve` as a fallback.
6. **Runs live in the app container.** If the container stops, the Nextflow head process dies;
   already-submitted Batch jobs continue, and the run shows `FAILED` ("process ended unexpectedly").
   Re-run with **Resume** to continue from the cached work directory.
7. **Abort** sends SIGTERM to Nextflow, which cancels its Batch jobs; verify no jobs linger.
8. No cost governance beyond the compute environment's `max_vcpus` and the per-container run limit.

## Develop and test

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt pytest
python -m pytest tests          # unit tests; AWS and wb are faked
docker build -t nextflow-batch-dashboard .
```

Port `8080`. Create the app in Workbench from this folder (see the repository README).
