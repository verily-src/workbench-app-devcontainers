# Benchmarks

A fixed set of prompts that checks the Research Assistant's general behavior: finding the
workspace's data, BigQuery, workflows, the Workbench docs and the *All of Us* data rules. Run
it on each model the app serves, at each release, and compare the results.

| File | What it is |
|---|---|
| `cases.yaml` | The cases: a prompt and its checks each. Its header lists the checks |
| `run.py` | The runner: one new session per case, through OpenCode's API |

## Running

In a code-server terminal of a running app (`/ide/`):

```sh
python3 /workspace/benchmarks/run.py --label "<app name>"          # every case
python3 /workspace/benchmarks/run.py --only bq-count --repeat 3   # one case, three times
```

The compose file mounts this folder read-only at `/workspace/benchmarks`. The runner talks to `http://sandbox-broker:4096`, the OpenCode
server the assistant UI uses (`--url` to change it). It writes two files to `~/ara-benchmarks/`:
`<time>-<model>.json` (every result, with the answers and tools) and `<time>-<model>.md` (the
summary tables, without answers). It exits 1 when a case fails.

**The model is the app's.** To compare the two models, run the cases in two apps:

- **Nemotron on vLLM**: an app on a machine with two H100 80 GB GPUs.
- **Gemini on Vertex AI**: an app on a smaller machine, for a person in the alpha group
  (the `vertex_model` feature; README, "Access").

## What a run does

- **It runs real calls in the workspace.** The BigQuery cases run small queries, which BigQuery
  bills. The cases name no dataset, so they run in any workspace.
- **It refuses every approval.** A case never runs a workflow or registers one.
- **It stops a case** after `--timeout` seconds (600 by default) and counts it as failed.
- **Its sessions stay** in the assistant's session list, titled `benchmark: <case>`.
- **The JSON file may hold workspace data** in the answers. Keep it in Workbench. The `.md`
  summary holds no answers.

## Reading the results

A case passes when every check passes and the agent answered. The summary gives the pass rate
per category, the median time, and the tokens. Each failed case names its failed checks. The
checks look at which tools the agent called and at the answer's words, not at whether the answer
is correct, so read the answer of a failed case in the JSON file before you call it a regression.

A case with `requires:` needs a change that may not be in the app yet. Its failure on an older
app is a gap, not a regression.

Tests: `python3 -m unittest discover -s tests/ai-research-assistant` (`test_benchmarks.py`).
