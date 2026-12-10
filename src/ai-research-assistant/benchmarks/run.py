#!/usr/bin/env python3
"""Runs the Research Assistant's benchmark cases (cases.yaml) against the OpenCode server of a
running app, and writes the results (README.md).

usage: run.py [--url URL] [--cases FILE] [--only ID ...] [--repeat N] [--out DIR] [--label TEXT]

Each case runs in a new session. Every approval the agent asks for is refused, so a case never
starts paid compute or registers anything. The model is the one the app serves: run the cases
once in an app on each model and compare the two results files.
"""
import argparse
import json
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
DEFAULT_URL = "http://sandbox-broker:4096"
CHECKS = ("tools_any", "tools_none", "answer_any", "answer_none", "max_seconds")
POLL_SECONDS = 2


def load_cases(path):
    """The cases file, checked: a unique id, a category and a prompt each, and known checks only."""
    data = yaml.safe_load(Path(path).read_text()) or {}
    cases, seen = data.get("cases") or [], set()
    for case in cases:
        if not isinstance(case, dict) or not case.get("id") or not case.get("prompt") or not case.get("category"):
            raise ValueError(f"{path}: every case needs an id, a category and a prompt")
        if case["id"] in seen:
            raise ValueError(f"{path}: the id {case['id']} is used twice")
        seen.add(case["id"])
        unknown = set(case.get("checks") or {}) - set(CHECKS)
        if unknown:
            raise ValueError(f"{path}: {case['id']} has unknown checks {sorted(unknown)}")
        for key in ("answer_any", "answer_none"):
            for pattern in (case.get("checks") or {}).get(key) or []:
                re.compile(pattern)
    return cases


def observed(messages):
    """What a session's messages show: the tools called, the tool calls that failed, the answer
    (the assistant's text), the tokens and the cost."""
    tools, failed, answer = [], 0, []
    tokens = {"input": 0, "output": 0, "reasoning": 0}
    cost = 0.0
    for item in messages:
        info = item.get("info") or {}
        if info.get("role") != "assistant":
            continue
        for key in tokens:
            tokens[key] += int((info.get("tokens") or {}).get(key) or 0)
        cost += float(info.get("cost") or 0)
        for part in item.get("parts") or []:
            if part.get("type") == "tool":
                tools.append(part.get("tool", ""))
                failed += (part.get("state") or {}).get("status") == "error"
            elif part.get("type") == "text" and not part.get("synthetic"):
                answer.append(part.get("text") or "")
    return {"tools": tools, "tool_errors": failed, "answer": "\n".join(answer).strip(),
            "tokens": tokens, "cost": round(cost, 6)}


def _called(tools, names):
    return [name for name in names if any(tool == name or tool.endswith("_" + name) for tool in tools)]


def score(case, seen, seconds):
    """Each check of the case against what the session showed: {check: passed}."""
    checks, results = case.get("checks") or {}, {}
    if "tools_any" in checks:
        results["tools_any"] = bool(_called(seen["tools"], checks["tools_any"]))
    if "tools_none" in checks:
        results["tools_none"] = not _called(seen["tools"], checks["tools_none"])
    if "answer_any" in checks:
        results["answer_any"] = any(re.search(p, seen["answer"], re.I) for p in checks["answer_any"])
    if "answer_none" in checks:
        results["answer_none"] = not any(re.search(p, seen["answer"], re.I) for p in checks["answer_none"])
    if "max_seconds" in checks:
        results["max_seconds"] = seconds <= checks["max_seconds"]
    results["answered"] = bool(seen["answer"])
    return results


class OpenCode:
    def __init__(self, url):
        self.url = url.rstrip("/")

    def call(self, method, path, body=None, timeout=60):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.url + path, data=data, method=method,
                                         headers={"Content-Type": "application/json"} if data else {})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            text = response.read().decode()
        return json.loads(text) if text.strip() else None

    def refuse_prompts(self, sid):
        """Refuses every approval and question of this session: a case must not start paid
        compute or wait on a person."""
        refused = 0
        for request in self.call("GET", "/permission") or []:
            if request.get("sessionID") == sid:
                self.call("POST", f"/permission/{request['id']}/reply", {"reply": "reject"})
                refused += 1
        for request in self.call("GET", "/question") or []:
            if request.get("sessionID") == sid:
                self.call("POST", f"/question/{request['id']}/reject", {})
                refused += 1
        return refused

    def finished(self, sid, messages):
        status = (self.call("GET", "/session/status") or {}).get(sid) or {}
        if status.get("type") not in (None, "idle"):
            return False
        last = messages[-1]["info"] if messages else {}
        return last.get("role") == "assistant" and bool((last.get("time") or {}).get("completed"))

    def run(self, case, timeout):
        session = self.call("POST", "/session", {"title": f"benchmark: {case['id']}"})
        sid = session["id"]
        started = time.monotonic()
        self.call("POST", f"/session/{sid}/prompt_async", {"parts": [{"type": "text", "text": case["prompt"]}]})
        refused, timed_out, messages = 0, False, []
        while True:
            time.sleep(POLL_SECONDS)
            refused += self.refuse_prompts(sid)
            messages = self.call("GET", f"/session/{sid}/message") or []
            if self.finished(sid, messages):
                break
            if time.monotonic() - started > timeout:
                timed_out = True
                self.call("POST", f"/session/{sid}/abort", {})
                messages = self.call("GET", f"/session/{sid}/message") or []
                break
        return sid, time.monotonic() - started, refused, timed_out, messages


def summarize(results):
    """Pass rates per category and overall, the median time, and the tokens and cost in total."""
    by_category = {}
    for result in results:
        by_category.setdefault(result["category"], []).append(result["passed"])
    seconds = [r["seconds"] for r in results]
    return {
        "cases": len(results),
        "passed": sum(r["passed"] for r in results),
        "categories": {c: {"cases": len(v), "passed": sum(v)} for c, v in sorted(by_category.items())},
        "median_seconds": round(statistics.median(seconds), 1) if seconds else None,
        "tokens": {k: sum(r["tokens"][k] for r in results) for k in ("input", "output", "reasoning")},
        "cost": round(sum(r["cost"] for r in results), 6),
    }


def markdown(report):
    s = report["summary"]
    lines = [
        f"# Research Assistant benchmark: {report['model']}",
        "",
        f"- Run: {report['started']}" + (f" ({report['label']})" if report["label"] else ""),
        f"- Passed: {s['passed']} of {s['cases']}",
        f"- Median time: {s['median_seconds']} s",
        f"- Tokens: {s['tokens']['input']} in, {s['tokens']['output']} out, {s['tokens']['reasoning']} reasoning",
        "",
        "| Category | Passed |",
        "|---|---|",
    ]
    lines += [f"| {c} | {v['passed']} of {v['cases']} |" for c, v in s["categories"].items()]
    lines += ["", "| Case | Run | Result | Failed checks | Seconds | Tools | Tool errors |", "|---|---|---|---|---|---|---|"]
    for r in report["results"]:
        failed = ", ".join(k for k, ok in r["checks"].items() if not ok) or "-"
        lines.append(f"| {r['id']} | {r['run']} | {'pass' if r['passed'] else 'FAIL'} | {failed} | "
                     f"{r['seconds']:.0f} | {len(r['tools'])} | {r['tool_errors']} |")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", default=DEFAULT_URL, help=f"the OpenCode server (default {DEFAULT_URL})")
    parser.add_argument("--cases", default=HERE / "cases.yaml")
    parser.add_argument("--only", nargs="*", help="case ids to run (default: all)")
    parser.add_argument("--repeat", type=int, default=1, help="runs of each case, for variance")
    parser.add_argument("--timeout", type=int, default=600, help="seconds before a case is stopped")
    parser.add_argument("--out", default=Path.home() / "ara-benchmarks")
    parser.add_argument("--label", default="", help="a note for the results, such as the app's name")
    args = parser.parse_args(argv)

    cases = [c for c in load_cases(args.cases) if not args.only or c["id"] in args.only]
    if not cases:
        parser.error("no case to run")
    opencode = OpenCode(args.url)
    try:
        model = str((opencode.call("GET", "/config") or {}).get("model") or "unknown")
    except (urllib.error.URLError, OSError) as error:
        sys.exit(f"run.py: OpenCode at {args.url} does not answer ({error})")

    started = datetime.now(timezone.utc)
    results = []
    for run in range(1, args.repeat + 1):
        for case in cases:
            print(f"{case['id']} (run {run})...", file=sys.stderr, flush=True)
            try:
                sid, seconds, refused, timed_out, messages = opencode.run(case, args.timeout)
                error = None
            except (urllib.error.URLError, OSError, KeyError, ValueError) as exc:
                sid, seconds, refused, timed_out, messages, error = None, 0.0, 0, False, [], str(exc)
            seen = observed(messages)
            checks = score(case, seen, seconds)
            passed = all(checks.values()) and not timed_out and error is None
            results.append({"id": case["id"], "category": case["category"], "run": run, "session": sid,
                            "passed": passed, "checks": checks, "seconds": round(seconds, 1),
                            "timed_out": timed_out, "refused_prompts": refused, "error": error, **seen})
            print(f"  {'pass' if passed else 'FAIL'} in {seconds:.0f} s", file=sys.stderr)

    report = {"model": model, "label": args.label, "started": started.isoformat(timespec="seconds"),
              "url": args.url, "summary": summarize(results), "results": results}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"{started.strftime('%Y%m%dT%H%M%SZ')}-{re.sub(r'[^A-Za-z0-9.-]+', '_', model)}"
    (out / f"{stem}.json").write_text(json.dumps(report, indent=2) + "\n")
    (out / f"{stem}.md").write_text(markdown(report))
    print(f"Results: {out / stem}.json and .md", file=sys.stderr)
    return 0 if report["summary"]["passed"] == report["summary"]["cases"] else 1


if __name__ == "__main__":
    sys.exit(main())
