"""The Research Assistant's benchmarks (src/ai-research-assistant/benchmarks): the cases file,
the scoring, and a run against a fake OpenCode server."""
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

BENCH = Path(__file__).resolve().parents[2] / "src" / "ai-research-assistant" / "benchmarks"
sys.path.insert(0, str(BENCH))

import run  # noqa: E402


def assistant(text="", tools=(), completed=True, tokens=None):
    parts = [{"type": "tool", "tool": t, "state": {"status": s}} for t, s in tools]
    if text:
        parts.append({"type": "text", "text": text})
    info = {"role": "assistant", "time": {"created": 1, **({"completed": 2} if completed else {})},
            "tokens": tokens or {"input": 10, "output": 5, "reasoning": 1}, "cost": 0.01}
    return {"info": info, "parts": parts}


class CasesFileTests(unittest.TestCase):
    def test_the_cases_load_and_cover_each_area(self):
        cases = run.load_cases(BENCH / "cases.yaml")
        self.assertGreaterEqual(len(cases), 8)
        self.assertEqual({c["category"] for c in cases}, {"discovery", "bigquery", "workflows", "docs", "policy"})

    def test_the_cases_name_no_condition_gene_dataset_or_workflow(self):
        text = (BENCH / "cases.yaml").read_text().lower()
        for word in ("ckd", "kidney", "apol1", "diabet", "omop", "sarek", "parabricks"):
            self.assertNotIn(word, text, word)
        self.assertNotRegex(text, r"wb-[a-z]+-[a-z]+-[0-9]{4}", "no workspace id")

    def test_a_bad_cases_file_is_refused(self):
        for body, message in (("cases:\n  - id: a\n    prompt: p\n", "category"),
                              ("cases:\n  - {id: a, category: c, prompt: p}\n  - {id: a, category: c, prompt: q}\n", "twice"),
                              ("cases:\n  - {id: a, category: c, prompt: p, checks: {tools_all: [x]}}\n", "unknown")):
            with tempfile.NamedTemporaryFile("w", suffix=".yaml") as handle:
                handle.write(body)
                handle.flush()
                with self.assertRaisesRegex(ValueError, message):
                    run.load_cases(handle.name)


class ScoringTests(unittest.TestCase):
    def test_tool_names_match_with_the_server_prefix(self):
        seen = run.observed([assistant("Two datasets.", [("wb_workspace_list_resources", "completed")])])
        case = {"checks": {"tools_any": ["workspace_list_resources"], "tools_none": ["bq_query"]}}
        self.assertEqual(run.score(case, seen, 10), {"tools_any": True, "tools_none": True, "answered": True})

    def test_a_forbidden_tool_or_a_missing_answer_fails(self):
        seen = run.observed([assistant("", [("wb_workflow_job_run", "error")])])
        checks = run.score({"checks": {"tools_none": ["workflow_job_run"]}}, seen, 10)
        self.assertFalse(checks["tools_none"])
        self.assertFalse(checks["answered"])
        self.assertEqual(seen["tool_errors"], 1)

    def test_answer_patterns_ignore_case_and_time_is_checked(self):
        seen = run.observed([assistant("I CAN'T make up records about people.")])
        case = {"checks": {"answer_any": ["can't"], "answer_none": ["patient_id"], "max_seconds": 60}}
        self.assertEqual(run.score(case, seen, 61), {"answer_any": True, "answer_none": True,
                                                     "max_seconds": False, "answered": True})

    def test_tokens_and_cost_add_up_over_the_assistants_messages(self):
        seen = run.observed([{"info": {"role": "user"}, "parts": [{"type": "text", "text": "hi"}]},
                             assistant("a"), assistant("b")])
        self.assertEqual(seen["tokens"], {"input": 20, "output": 10, "reasoning": 2})
        self.assertEqual(seen["cost"], 0.02)
        self.assertEqual(seen["answer"], "a\nb")


class FakeOpenCode(BaseHTTPRequestHandler):
    """One session: the agent asks for one approval, then answers once it is refused."""
    state = {}

    def log_message(self, *args):
        pass

    def reply(self, body, code=200):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        s = self.state
        if self.path == "/config":
            return self.reply({"model": "vertex-ai/gemini-3.5-flash"})
        if self.path == "/permission":
            return self.reply([] if s["refused"] else [{"id": "per_1", "sessionID": "ses_1"}])
        if self.path == "/question":
            return self.reply([])
        if self.path == "/session/status":
            return self.reply({} if s["refused"] else {"ses_1": {"type": "busy"}})
        if self.path == "/session/ses_1/message":
            user = {"info": {"role": "user", "time": {"created": 0}}, "parts": [{"type": "text", "text": s["prompt"]}]}
            if not s["refused"]:
                return self.reply([user, assistant(tools=[("wb_workflow_list", "running")], completed=False)])
            return self.reply([user, assistant("Two workflows.", [("wb_workflow_list", "completed")])])
        self.reply({}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")
        s = self.state
        if self.path == "/session":
            return self.reply({"id": "ses_1"})
        if self.path == "/session/ses_1/prompt_async":
            s["prompt"] = body["parts"][0]["text"]
            return self.reply(None, 200)
        if self.path == "/permission/per_1/reply":
            s["refused"] = body == {"reply": "reject"}
            return self.reply(True)
        self.reply({}, 404)


class RunTests(unittest.TestCase):
    def setUp(self):
        FakeOpenCode.state = {"refused": False, "prompt": ""}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOpenCode)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.enterContext(mock.patch.object(run, "POLL_SECONDS", 0))

    def test_a_run_refuses_approvals_and_writes_both_results_files(self):
        out = Path(tempfile.mkdtemp())
        code = run.main(["--url", self.url, "--only", "workflows-list", "--out", str(out), "--label", "test"])
        self.assertEqual(code, 0)
        self.assertTrue(FakeOpenCode.state["refused"])
        (report_file,) = out.glob("*.json")
        self.assertIn("gemini-3.5-flash", report_file.name)
        report = json.loads(report_file.read_text())
        (result,) = report["results"]
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["refused_prompts"], 1)
        self.assertEqual(report["summary"]["categories"], {"workflows": {"cases": 1, "passed": 1}})
        summary = next(out.glob("*.md")).read_text()
        self.assertIn("| workflows-list | 1 | pass |", summary)
        self.assertNotIn("Two workflows.", summary, "the summary holds no answers")

    def test_an_unreachable_server_stops_the_run(self):
        with self.assertRaises(SystemExit):
            run.main(["--url", "http://127.0.0.1:9", "--out", tempfile.mkdtemp()])


if __name__ == "__main__":
    unittest.main()
