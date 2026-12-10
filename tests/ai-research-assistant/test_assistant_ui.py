"""The assistant's own UI (src/ai-research-assistant/assistant-ui): what its server lets the
page reach, its chips file, and how the app's compose file and front door put it at the root."""
import json
import os
import re
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

import yaml

APP = Path(__file__).resolve().parents[2] / "src" / "ai-research-assistant"
UI = APP / "assistant-ui"
sys.path.insert(0, str(UI))

import settings  # noqa: E402


class AllowedCallsTests(unittest.TestCase):
    def test_the_page_can_make_the_calls_it_uses(self):
        for method, path in (("GET", "session"), ("POST", "session"), ("GET", "mcp"), ("GET", "config"),
                             ("GET", "session/ses_1aB/message"), ("POST", "session/ses_1aB/prompt_async"),
                             ("POST", "session/ses_1aB/abort"), ("POST", "permission/per_9/reply"),
                             ("POST", "question/que_9/reply"), ("POST", "question/que_9/reject")):
            self.assertTrue(settings.allowed(method, path), f"{method} {path}")

    def test_the_rest_of_opencode_is_not_reachable(self):
        for method, path in (("GET", "pty"), ("POST", "pty"), ("POST", "session/ses_1/shell"),
                             ("POST", "session/ses_1/command"), ("GET", "file/content"), ("POST", "mcp"),
                             ("POST", "config"), ("GET", "event"), ("GET", "session/ses_1/../../pty"),
                             ("POST", "session/ses_1/prompt_async/extra"), ("GET", "")):
            self.assertFalse(settings.allowed(method, path), f"{method} {path}")

    def test_every_call_the_page_makes_is_allowed(self):
        # The page's calls are oc("<path>"...) in app.js; ids are joined in with +.
        script = (UI / "static" / "app.js").read_text()
        import re
        calls = re.findall(r'\boc\("([a-z_/]+)"(?: \+ [\w.]+ \+ "([a-z_/]+)")?(, )?', script)
        self.assertGreater(len(calls), 8)
        for head, tail, has_body in calls:
            path = head + ("x1" + tail if tail else "")
            self.assertTrue(settings.allowed("POST" if has_body else "GET", path), path)


class ChipsFileTests(unittest.TestCase):
    def test_the_chips_file_loads_with_starters_and_next_steps(self):
        chips = settings.load_chips(UI / "chips.yaml")
        self.assertGreaterEqual(len(chips["starters"]), 3)
        self.assertGreaterEqual(len(chips["next_steps"]), 3)
        for chip in chips["starters"] + chips["next_steps"]:
            self.assertTrue(chip["label"] and chip["prompt"])
            self.assertNotIn("\n", chip["prompt"])

    def test_the_default_chips_name_no_condition_gene_dataset_or_workflow(self):
        import re
        text = (UI / "chips.yaml").read_text().lower()
        for word in ("ckd", "kidney", "apol1", "pcsk9", "diabet", "ldl", "omop", "sarek", "parabricks", "genome"):
            self.assertNotIn(word, text, word)
        self.assertIsNone(re.search(r"wb-[a-z]+-[a-z]+-[0-9]{4}", text))

    def test_a_chip_without_a_prompt_is_refused(self):
        with tempfile.NamedTemporaryFile("w", suffix=".yaml") as handle:
            handle.write("starters:\n  - label: No prompt\n")
            handle.flush()
            with self.assertRaisesRegex(ValueError, "label and a prompt"):
                settings.load_chips(handle.name)

    def test_the_text_box_can_be_turned_off_and_a_typo_is_refused(self):
        env = {"ASSISTANT_CHIPS": str(UI / "chips.yaml")}
        self.assertEqual(settings.page_config(env)["input"], "free")
        self.assertEqual(settings.page_config({**env, "ASSISTANT_INPUT": "chips"})["input"], "chips")
        with self.assertRaisesRegex(ValueError, "ASSISTANT_INPUT"):
            settings.page_config({**env, "ASSISTANT_INPUT": "off"})


class AccessTests(unittest.TestCase):
    """The page for a person the app does not let in, and chips tied to features."""

    def page(self, state):
        env = {"ASSISTANT_CHIPS": str(UI / "chips.yaml")}
        if state is None:
            return settings.page_config(env)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "access.json"
            if state != "missing":
                path.write_text(json.dumps(state))
            return settings.page_config({**env, "ASSISTANT_ACCESS": str(path)})

    def labels(self, config):
        return {c["label"] for c in config["starters"] + config["next_steps"]}

    def test_the_word_open_turns_the_gate_off_and_shows_every_chip(self):
        config = settings.page_config({"ASSISTANT_CHIPS": str(UI / "chips.yaml"), "ASSISTANT_ACCESS": "open"})
        self.assertEqual(config["access"]["state"], "open")
        self.assertIn("Which workflows can I run?", self.labels(config))

    def test_an_unset_or_empty_access_state_keeps_the_gate_shut(self):
        for value in (None, ""):
            with self.subTest(value=value):
                self.assertEqual(self.page(None)["access"]["state"], "checking")
                self.assertEqual(settings.access_view(value)["state"], "checking")
        self.assertEqual(settings.access_view("open")["state"], "open")

    def test_the_app_sets_the_access_state_to_a_file_path_not_the_open_word(self):
        compose = yaml.safe_load((APP / "docker-compose.yaml").read_text())["services"]["assistant-ui"]
        self.assertTrue(compose["environment"]["ASSISTANT_ACCESS"].startswith("/"))

    def test_each_state_has_its_page(self):
        for state, expected, text in (
                ("missing", "checking", "checking your access"),
                ({"status": "error", "tier": None, "message": "We couldn't verify your access. Retrying."}, "error", "Retrying"),
                ({"status": "error", "tier": None, "title": "Unavailable", "message": "Please try again later."},
                 "error", "try again later"),
                ({"status": "ok", "tier": None, "message": "The AI Research Assistant is in beta."}, "denied", "in beta"),
                ({"status": "ok", "tier": "beta", "features": {}, "model": {"backend": None, "message": "needs the GPU setup"}},
                 "no_model", "GPU setup")):
            with self.subTest(expected):
                access = self.page(state)["access"]
                self.assertEqual(access["state"], expected)
                self.assertIn(text, access["message"])
                self.assertTrue(access["title"])

    def test_an_error_state_may_name_its_page_title(self):
        self.assertEqual(self.page({"status": "error", "title": "Unavailable"})["access"]["title"], "Unavailable")
        self.assertEqual(self.page({"status": "error"})["access"]["title"], "Checking your access")

    def test_an_admitted_person_sees_only_the_chips_of_their_features(self):
        features = {"workflow_runs": False, "vertex_model": False}
        config = self.page({"status": "ok", "tier": "beta", "features": features, "model": {"backend": "vllm"}})
        self.assertEqual(config["access"]["state"], "ok")
        self.assertNotIn("Which workflows can I run?", self.labels(config))
        self.assertIn("What data is here?", self.labels(config), "a chip with no feature is always shown")

    def test_every_chip_feature_is_one_features_yaml_defines(self):
        features = yaml.safe_load((APP.parents[1] / "features" / "src" / "agent-sandbox" / "config" / "features.yaml")
                                  .read_text())["features"]
        chips = settings.load_chips(UI / "chips.yaml")
        for chip in chips["starters"] + chips["next_steps"]:
            if chip["feature"]:
                self.assertIn(chip["feature"], features, chip["label"])

    def test_the_page_has_the_gate_and_the_compose_file_mounts_the_state_read_only(self):
        html = (UI / "static" / "index.html").read_text()
        for id_ in ("gate", "gate-title", "gate-message", "layout"):
            self.assertIn(f'id="{id_}"', html)
        compose = yaml.safe_load((APP / "docker-compose.yaml").read_text())["services"]
        ui = compose["assistant-ui"]
        self.assertIn("ara-access:/ara:ro", ui["volumes"])
        self.assertEqual(ui["environment"]["ASSISTANT_ACCESS"], "/ara/access.json")

    def test_the_assistant_stays_hidden_until_the_settings_let_the_person_in(self):
        # Otherwise a person who is not let in sees the assistant flash before the gate page.
        html = (UI / "static" / "index.html").read_text()
        for id_ in ("layout", "new-session", "conn-pill", "model-pill"):
            tag = re.search(rf'<[^>]*id="{id_}"[^>]*>', html).group(0)
            self.assertIn(" hidden", tag, id_)
        self.assertRegex(html, r'<section class="gate" id="gate" hidden>')
        js = (UI / "static" / "app.js").read_text()
        body = js[js.index("function start(config) {"):]
        shown = body.index('["layout", "new-session", "conn-pill", "model-pill"].forEach(function (id) { $(id).hidden = false; });')
        self.assertLess(body.index("gate(config); return;"), shown)
        # A failed settings load is shown on the gate page, the one thing visible.
        tail = js[js.rindex('fetch("api/config")'):]
        self.assertIn('$("gate").hidden = false;', tail)

    def test_the_chat_shows_the_ai_disclaimer_and_links_the_all_of_us_policies(self):
        html = (UI / "static" / "index.html").read_text()
        chat = html[html.index('<main class="chat">'):html.index('<div class="scroll"')]
        self.assertIn('id="policy-banner"', chat, "above the scrolling chat, so it stays in view")
        self.assertIn("Answers come from an AI model and can be wrong.", chat)
        links = re.findall(r'<a href="([^"]+)"([^>]*)>', chat)
        self.assertEqual({href.rsplit("/", 1)[1] for href, _ in links}, {
            "22346176432532-Data-User-Code-of-Conduct",
            "22346276580372-Data-and-Statistics-Dissemination-Policy",
            "22346942074132-Data-Access-Framework"})
        for href, attrs in links:
            self.assertTrue(href.startswith("https://support.researchallofus.org/hc/en-us/articles/"), href)
            self.assertIn('target="_blank" rel="noopener noreferrer"', attrs, href)


class EventStreamTests(unittest.TestCase):
    def test_each_event_is_its_data_and_comments_are_dropped(self):
        lines = ["data: {\"type\":\"a\"}", "", ": ping", "", "event: x", "data: {\"type\":", "data: \"b\"}", ""]
        self.assertEqual(list(settings.sse_events(lines)), ['{"type":"a"}', '{"type":\n"b"}'])


class WiringTests(unittest.TestCase):
    def setUp(self):
        self.compose = yaml.safe_load((APP / "docker-compose.yaml").read_text())
        self.caddyfile = (APP / "caddy" / "Caddyfile").read_text()

    def test_the_front_door_serves_the_assistant_and_keeps_code_server(self):
        web = self.compose["services"]["opencode-web"]
        self.assertNotIn("command", web, "Caddy reads /etc/caddy/Caddyfile, the assistant's door")
        self.assertNotIn("opencode-web-events", self.compose["services"])
        ui = self.compose["services"]["assistant-ui"]
        self.assertEqual(ui["network_mode"], "service:app")
        self.assertEqual(ui["environment"]["HOST"], "127.0.0.1", "Caddy is the only way in")
        self.assertIn(f"reverse_proxy 127.0.0.1:{ui['environment']['PORT']}", self.caddyfile)
        self.assertIn("handle_path /ide/*", self.caddyfile)
        self.assertIn("reverse_proxy 127.0.0.1:8443", self.caddyfile)
        self.assertIn(":8080 {", self.caddyfile)

    def test_the_ui_reaches_opencode_where_the_broker_forwards_it(self):
        ui = self.compose["services"]["assistant-ui"]
        self.assertEqual(ui["environment"]["OPENCODE_URL"], "http://sandbox-broker:4096")
        harness = yaml.safe_load((APP.parents[1] / "features" / "src" / "opencode-harness" / "harnesses" / "opencode.yaml").read_text())
        self.assertEqual(harness["serve"]["port"], 4096)

    def test_the_image_holds_every_file_the_server_reads(self):
        dockerfile = (UI / "Dockerfile").read_text()
        for name in ("server.py", "settings.py", "transcript.py", "chips.yaml", "static"):
            self.assertIn(name, dockerfile)

    def test_the_page_uses_relative_paths_only(self):
        # Workbench serves the app under a proxy path; a leading slash leaves it.
        page = (UI / "static" / "index.html").read_text()
        script = (UI / "static" / "app.js").read_text()
        self.assertNotRegex(page, r'(href|src)="/')
        self.assertNotRegex(script, r'fetch\("/|new URL\("/')


if __name__ == "__main__":
    unittest.main()


try:
    from fastapi.testclient import TestClient
except ImportError:  # CI installs only pyyaml.
    TestClient = None


@unittest.skipIf(TestClient is None, "needs fastapi and httpx")
class AccessGateTests(unittest.TestCase):
    """The server refuses OpenCode to a person the access state does not let in, not only the page."""

    def client(self, state):
        import os
        import server
        folder = tempfile.mkdtemp()
        path = Path(folder) / "access.json"
        path.write_text(json.dumps(state))
        old = os.environ.get("ASSISTANT_ACCESS")
        os.environ["ASSISTANT_ACCESS"] = str(path)
        self.addCleanup(lambda: os.environ.pop("ASSISTANT_ACCESS") if old is None
                        else os.environ.__setitem__("ASSISTANT_ACCESS", old))
        return TestClient(server.app)

    def test_a_denied_person_gets_no_opencode(self):
        denied = {"status": "ok", "tier": None, "message": "not in a group"}
        with self.client(denied) as client:
            self.assertEqual(client.get("/oc/session").status_code, 403)
            with self.assertRaises(Exception):
                with client.websocket_connect("/events") as ws:
                    ws.receive_text()

    def test_an_error_state_gets_no_opencode(self):
        with self.client({"status": "error", "tier": None}) as client:
            self.assertEqual(client.post("/oc/session", json={}).status_code, 403)

    def test_an_admitted_person_reaches_opencode(self):
        admitted = {"status": "ok", "tier": "beta", "features": {}, "model": {"backend": "vllm"}}
        with self.client(admitted) as client:
            # Nothing listens on OPENCODE_URL here: past the gate, the proxy answers 503.
            self.assertEqual(client.get("/oc/session").status_code, 503)

class MarkdownSanitizerTests(unittest.TestCase):
    """Model and tool text is untrusted: the page keeps an allow list and the CSP backs it up."""

    def setUp(self):
        self.script = (UI / "static" / "app.js").read_text()
        self.page = (UI / "static" / "index.html").read_text()

    def list_in_script(self, name):
        match = re.search(r"var " + name + r" = \[(.*?)\];", self.script, re.S)
        self.assertIsNotNone(match, name)
        return re.findall(r'"([^"]+)"', match.group(1))

    def test_the_sanitizer_uses_allow_lists_for_tags_and_attributes(self):
        call = re.search(r"DOMPurify\.sanitize\(html, \{(.*?)\}\)", self.script, re.S).group(1)
        self.assertIn("ALLOWED_TAGS: MARKDOWN_TAGS", call)
        self.assertIn("ALLOWED_ATTR: MARKDOWN_ATTRS", call)
        self.assertIn("ALLOW_DATA_ATTR: false", call)
        self.assertNotIn("FORBID_TAGS", call)
        tags = set(self.list_in_script("MARKDOWN_TAGS"))
        attrs = set(self.list_in_script("MARKDOWN_ATTRS"))
        self.assertTrue({"p", "a", "pre", "code", "table", "li"} <= tags)
        for tag in ("img", "video", "audio", "source", "svg", "image", "picture", "iframe",
                    "object", "embed", "form", "input", "style", "script", "link", "meta", "math"):
            self.assertNotIn(tag, tags)
        for attr in ("style", "src", "srcset", "poster", "background", "action", "formaction", "xlink:href"):
            self.assertNotIn(attr, attrs)

    def test_every_html_string_the_page_assigns_is_sanitized_or_constant(self):
        for line in self.script.splitlines():
            if re.search(r"innerHTML|insertAdjacentHTML|outerHTML|document\.write", line):
                self.assertRegex(line, r'DOMPurify\.sanitize\(|innerHTML = ""', line)

    def test_the_page_has_no_inline_script_or_style(self):
        # The CSP allows scripts and styles from the page's own origin only.
        self.assertNotRegex(self.page, r"<script(?![^>]*\bsrc=)")
        self.assertNotRegex(self.page, r"<style\b")
        self.assertNotRegex(self.page, r'\sstyle="')
        self.assertNotRegex(self.page, r'\son[a-z]+="')


@unittest.skipIf(TestClient is None, "needs fastapi and httpx")
class SecurityHeaderTests(unittest.TestCase):
    def test_the_page_and_static_files_carry_the_policy(self):
        import server
        with TestClient(server.app) as client:
            for path in ("/", "/static/app.js", "/static/style.css", "/healthz", "/nothing"):
                headers = client.get(path).headers
                policy = headers["content-security-policy"]
                self.assertIn("default-src 'self'", policy, path)
                self.assertIn("media-src 'none'", policy, path)
                script_src = re.search(r"script-src ([^;]*)", policy).group(1)
                self.assertNotIn("unsafe-inline", script_src, path)
                self.assertNotIn("unsafe-inline", policy, path)
                self.assertNotIn("frame-ancestors", policy, path)
                self.assertEqual(headers["x-content-type-options"], "nosniff", path)
                self.assertEqual(headers["referrer-policy"], "no-referrer", path)
                self.assertNotIn("x-frame-options", headers, path)

    def test_opencode_answers_keep_only_json_or_event_stream_types(self):
        import asyncio
        import httpx
        import server
        self.enterContext(mock.patch.dict(os.environ, {"ASSISTANT_ACCESS": "open"}))

        def upstream(kind):
            def handler(request):
                return httpx.Response(200, content=b"<script>1</script>", headers={"content-type": kind})
            return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://up")

        with TestClient(server.app) as client:
            for kind, kept in (("text/html; charset=utf-8", "application/json"),
                               ("application/json", "application/json"),
                               ("text/event-stream", "text/event-stream")):
                server.app.state.client = upstream(kind)
                response = client.get("/oc/session")
                self.assertEqual(response.headers["content-type"].split(";")[0], kept, kind)
                self.assertIn("content-security-policy", response.headers)


@unittest.skipIf(TestClient is None, "needs fastapi and httpx")
class RequestGuardTests(unittest.TestCase):
    """What /oc and /events refuse from another site, and what is not passed on to OpenCode."""

    def setUp(self):
        import httpx
        import server
        self.server = server
        self.enterContext(mock.patch.dict(os.environ, {"ASSISTANT_ACCESS": "open"}))
        self.seen = []

        def handler(request):
            self.seen.append(request)
            return httpx.Response(200, json={"ok": True})
        self.client = self.enterContext(TestClient(server.app))
        server.app.state.client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://up")

    def post(self, path, content=None, **headers):
        return self.client.post(path, content=content, headers=headers)

    def test_a_post_with_a_body_must_be_json(self):
        for kind in ("text/plain", "application/x-www-form-urlencoded", "text/plain;charset=UTF-8"):
            self.assertEqual(self.post("/oc/session", '{"title":"x"}', **{"Content-Type": kind}).status_code, 415, kind)
        self.assertEqual(self.seen, [])
        self.assertEqual(self.post("/oc/session", '{"title":"x"}').status_code, 415, "no content type")

    def test_a_json_post_reaches_opencode_as_json(self):
        for kind in ("application/json", "application/json; charset=utf-8", "Application/JSON"):
            response = self.post("/oc/session", '{"title":"x"}', **{"Content-Type": kind})
            self.assertEqual(response.status_code, 200, kind)
        self.assertEqual(len(self.seen), 3)
        self.assertEqual(self.seen[0].headers["content-type"], "application/json")
        self.assertEqual(self.seen[0].content, b'{"title":"x"}')

    def test_a_post_without_a_body_is_allowed(self):
        self.assertEqual(self.client.post("/oc/session/ses_1/abort").status_code, 200)

    def test_every_post_in_the_page_has_a_body_and_the_json_header(self):
        script = (UI / "static" / "app.js").read_text()
        self.assertIn('method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)', script)

    def test_a_cross_site_request_is_refused_on_oc_and_the_websocket(self):
        cross = {"Sec-Fetch-Site": "cross-site"}
        self.assertEqual(self.client.get("/oc/session", headers=cross).status_code, 403)
        self.assertEqual(self.post("/oc/session", "{}", **{"Content-Type": "application/json", **cross}).status_code, 403)
        self.assertEqual(self.seen, [])
        with self.assertRaises(Exception):
            with self.client.websocket_connect("/events", headers=cross) as ws:
                ws.receive_text()

    def test_same_origin_same_site_none_and_no_header_are_allowed(self):
        for value in ("same-origin", "same-site", "none", None):
            headers = {} if value is None else {"Sec-Fetch-Site": value}
            self.assertEqual(self.client.get("/oc/session", headers=headers).status_code, 200, value)
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_the_websocket_accepts_a_same_origin_handshake(self):
        import httpx

        def handler(request):
            return httpx.Response(200, content=b'data: {"type":"x"}\n\n', headers={"content-type": "text/event-stream"})
        self.server.app.state.client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://up")
        with self.client.websocket_connect("/events", headers={"Sec-Fetch-Site": "same-origin"}) as ws:
            self.assertEqual(ws.receive_text(), '{"type":"x"}')

    def test_no_query_string_is_passed_on(self):
        script = (UI / "static" / "app.js").read_text()
        self.assertNotRegex(script, r'\boc\("[^"]*\?')
        self.client.get("/oc/session?directory=/etc&x=1")
        self.assertEqual(self.seen[0].url.query, b"")

    def test_a_permission_reply_is_once_or_reject_only(self):
        json_type = {"Content-Type": "application/json"}
        for body in ('{"reply":"once"}', '{"reply":"reject"}'):
            self.assertEqual(self.post("/oc/permission/per_1/reply", body, **json_type).status_code, 200, body)
        for body in ('{"reply":"always"}', '{}', '[]', 'not json', '{"reply":["once"]}'):
            self.assertEqual(self.post("/oc/permission/per_1/reply", body, **json_type).status_code, 400, body)
        self.assertEqual(len(self.seen), 2)
        self.assertEqual(self.post("/oc/question/que_1/reply", '{"answers":[["a"]]}', **json_type).status_code, 200)

    def test_the_page_sends_only_replies_the_server_passes(self):
        script = (UI / "static" / "app.js").read_text()
        sent = set(re.findall(r'reply\("(\w+)"\)', script))
        self.assertEqual(sent, {"once", "reject"})
        self.assertEqual(set(settings.PERMISSION_REPLIES), sent)

    def test_a_cookie_from_opencode_is_not_replayed(self):
        import httpx
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(200, json={}, headers={"set-cookie": "sid=abc; Path=/"} if len(calls) == 1 else {})
        client = self.server.new_client()
        client._transport = httpx.MockTransport(handler)
        import asyncio

        async def run():
            await client.get("http://127.0.0.1:4096/session")
            await client.get("http://127.0.0.1:4096/session")
            await client.aclose()
        asyncio.run(run())
        self.assertEqual(len(calls), 2)
        self.assertNotIn("cookie", calls[1].headers)


import transcript  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

WORKSPACE_DATA = {
    "workspace": "ws", "project": "p", "unavailable": False, "errors": [],
    "resources": [
        {"type": "storage", "bucket": "owned-bucket", "stewardship": "controlled", "name": "a"},
        {"type": "storage", "bucket": "aou-collection", "stewardship": "referenced", "name": "b"},
        {"type": "bigquery", "project": "p", "dataset": "d", "stewardship": "controlled", "name": "c"},
    ],
}

SESSION = {"id": "ses_1aB", "title": "Count people", "time": {"created": 1765400000000}}
MESSAGES = [
    {"info": {"id": "msg_2", "role": "assistant", "time": {"created": 1765400002000}},
     "parts": [{"id": "p1", "type": "reasoning", "text": "Plan the query"},
               {"id": "p2", "type": "tool", "tool": "wb_bq_query",
                "state": {"status": "completed", "input": {"sql": "SELECT 1"}, "output": "```rows```"}},
               {"id": "p3", "type": "text", "text": "There are 42 people."}]},
    {"info": {"id": "msg_1", "role": "user", "time": {"created": 1765400001000}},
     "parts": [{"id": "p0", "type": "text", "text": "How many people?"},
               {"id": "p9", "type": "text", "text": "hidden context", "synthetic": True}]},
]


def write_workspace_data(data):
    path = Path(tempfile.mkdtemp()) / "workspace-data.json"
    path.write_text(json.dumps(data))
    return path


class TranscriptTests(unittest.TestCase):
    """The transcript file and where it may go (BENCH-11311)."""

    def test_only_buckets_the_workspace_controls_are_offered(self):
        self.assertEqual(transcript.owned_buckets(write_workspace_data(WORKSPACE_DATA)), ["owned-bucket"])

    def test_an_unreadable_workspace_offers_no_bucket(self):
        self.assertEqual(transcript.owned_buckets(write_workspace_data({**WORKSPACE_DATA, "unavailable": True})), [])
        self.assertEqual(transcript.owned_buckets("/nonexistent/workspace-data.json"), [])
        self.assertEqual(transcript.owned_buckets(""), [])

    def test_the_file_starts_with_the_sensitive_data_warning(self):
        text = transcript.render(SESSION, MESSAGES, datetime(2026, 12, 10, tzinfo=timezone.utc), "gemini")
        lines = text.splitlines()
        self.assertEqual(lines[0], "# Research Assistant transcript")
        self.assertTrue(lines[2].startswith("> WARNING: this transcript may contain sensitive data"))
        self.assertIn("row-level All of Us data", lines[2])
        self.assertIn("- Model: gemini", text)

    def test_the_file_holds_each_message_in_order_with_its_tool_calls(self):
        text = transcript.render(SESSION, MESSAGES, datetime(2026, 12, 10, tzinfo=timezone.utc))
        self.assertLess(text.index("How many people?"), text.index("There are 42 people."))
        self.assertIn("`wb_bq_query` (completed)", text)
        self.assertIn('"sql": "SELECT 1"', text)
        self.assertIn("> Plan the query", text)
        self.assertNotIn("hidden context", text)
        # Backticks in a tool result do not end its fence early.
        self.assertIn("````\n```rows```\n````", text)

    def test_each_export_is_a_new_object_in_the_transcripts_folder(self):
        name = transcript.object_name("ses_1aB", datetime(2026, 12, 10, 1, 2, 3, tzinfo=timezone.utc))
        self.assertEqual(name, "research-assistant/transcripts/20261210T010203Z-ses_1aB.md")


class TranscriptWiringTests(unittest.TestCase):
    def test_the_app_writes_the_buckets_where_the_ui_reads_them(self):
        compose = yaml.safe_load((APP / "docker-compose.yaml").read_text())
        ui = compose["services"]["assistant-ui"]
        self.assertEqual(ui["environment"]["ASSISTANT_WORKSPACE_DATA"], "/ara/workspace-data.json")
        self.assertIn("ara-access:/ara:ro", ui["volumes"])
        script = (APP / "start-services.sh").read_text()
        self.assertIn('workspace-data.py \\\n    "$(dirname "${ACCESS_STATE}")/workspace-data.json"', script)

    def test_the_page_offers_no_download(self):
        script = (UI / "static" / "app.js").read_text()
        page = (UI / "static" / "index.html").read_text()
        for word in ("createObjectURL", "new Blob", ".download", "download="):
            self.assertNotIn(word, script, word)
            self.assertNotIn(word, page, word)


@unittest.skipIf(TestClient is None, "needs fastapi and httpx")
class TranscriptExportTests(unittest.TestCase):
    """POST /api/transcript reads the session from OpenCode and writes one new object."""

    def setUp(self):
        import httpx
        import server
        self.server = server
        self.enterContext(mock.patch.dict(os.environ, {
            "ASSISTANT_ACCESS": "open", "ASSISTANT_WORKSPACE_DATA": str(write_workspace_data(WORKSPACE_DATA))}))
        self.uploads = []

        def opencode(request):
            if request.url.path == "/session/ses_1aB":
                return httpx.Response(200, json=SESSION)
            if request.url.path == "/session/ses_1aB/message":
                return httpx.Response(200, json=MESSAGES)
            if request.url.path == "/config":
                return httpx.Response(200, json={"model": "vllm/nemotron"})
            return httpx.Response(404, json={})

        def google(request):
            if request.url.host == "169.254.169.254":
                self.assertEqual(request.headers["metadata-flavor"], "Google")
                return httpx.Response(200, json={"access_token": "tok"})
            self.uploads.append(request)
            return httpx.Response(200, json={"name": "x"})

        self.client = self.enterContext(TestClient(server.app))
        server.app.state.client = httpx.AsyncClient(transport=httpx.MockTransport(opencode), base_url="http://up")
        server.app.state.google = httpx.AsyncClient(transport=httpx.MockTransport(google))

    def export(self, body, **headers):
        return self.client.post("/api/transcript", content=json.dumps(body),
                                headers={"Content-Type": "application/json", **headers})

    def test_the_page_lists_only_owned_buckets(self):
        self.assertEqual(self.client.get("/api/transcript").json(), {"buckets": ["owned-bucket"]})

    def test_an_export_writes_one_new_object_to_the_owned_bucket(self):
        response = self.export({"session": "ses_1aB", "bucket": "owned-bucket"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertRegex(response.json()["uri"],
                         r"^gs://owned-bucket/research-assistant/transcripts/\d{8}T\d{6}Z-ses_1aB\.md$")
        (upload,) = self.uploads
        self.assertEqual(upload.url.path, "/upload/storage/v1/b/owned-bucket/o")
        self.assertEqual(upload.url.params["ifGenerationMatch"], "0")
        self.assertEqual(upload.headers["authorization"], "Bearer tok")
        self.assertTrue(upload.content.decode().startswith("# Research Assistant transcript"))
        self.assertIn("- Model: vllm/nemotron", upload.content.decode())

    def test_a_bucket_the_workspace_does_not_control_is_refused(self):
        for bucket in ("aou-collection", "someone-elses-bucket"):
            self.assertEqual(self.export({"session": "ses_1aB", "bucket": bucket}).status_code, 403, bucket)
        self.assertEqual(self.uploads, [])

    def test_a_bad_request_is_refused_before_anything_is_written(self):
        self.assertEqual(self.export({"session": "../pty", "bucket": "owned-bucket"}).status_code, 400)
        self.assertEqual(self.export({"bucket": "owned-bucket"}).status_code, 400)
        self.assertEqual(self.client.post("/api/transcript", content="{}", headers={"Content-Type": "text/plain"}).status_code, 415)
        self.assertEqual(self.export({"session": "ses_1aB", "bucket": "owned-bucket"},
                                     **{"Sec-Fetch-Site": "cross-site"}).status_code, 403)
        self.assertEqual(self.uploads, [])

    def test_a_person_the_app_does_not_let_in_cannot_export(self):
        denied = write_workspace_data({"status": "ok", "tier": None})
        with mock.patch.dict(os.environ, {"ASSISTANT_ACCESS": str(denied)}):
            self.assertEqual(self.client.get("/api/transcript").status_code, 403)
            self.assertEqual(self.export({"session": "ses_1aB", "bucket": "owned-bucket"}).status_code, 403)
        self.assertEqual(self.uploads, [])

    def test_a_session_opencode_does_not_return_is_not_written(self):
        self.assertEqual(self.export({"session": "ses_other", "bucket": "owned-bucket"}).status_code, 502)
        self.assertEqual(self.uploads, [])


class FeedbackTests(unittest.TestCase):
    """Thumbs up and down, and the thumbs down that flags a transcript (BENCH-11312)."""

    FEEDBACK = {"ratings": {"msg_2": "down"}, "flagged": "msg_2", "comment": "The count is wrong"}

    def test_a_flagged_transcript_marks_the_answer_and_holds_the_comment(self):
        text = transcript.render(SESSION, MESSAGES, datetime(2026, 12, 10, tzinfo=timezone.utc), "", self.FEEDBACK)
        self.assertIn("- Flagged by the user: yes", text)
        self.assertIn("- Ratings: 0 thumbs up, 1 thumbs down", text)
        self.assertIn("The count is wrong", text)
        self.assertRegex(text, r"## Assistant \([^)]*\) \[rated thumbs down, FLAGGED by the user\]")
        self.assertLess(text.index("WARNING"), text.index("The count is wrong"))

    def test_a_flagged_transcript_says_so_in_its_name(self):
        when = datetime(2026, 12, 10, tzinfo=timezone.utc)
        self.assertTrue(transcript.object_name("ses_1aB", when, flagged=True).endswith("-ses_1aB-flagged.md"))
        self.assertTrue(transcript.object_name("ses_1aB", when).endswith("-ses_1aB.md"))

    def test_bad_feedback_is_refused(self):
        self.assertIsNone(transcript.feedback_refusal(None))
        self.assertIsNone(transcript.feedback_refusal(self.FEEDBACK))
        for bad in ("down", {"ratings": {"msg_2": "meh"}}, {"ratings": {"../x": "up"}}, {"ratings": []},
                    {"flagged": "../x"}, {"flagged": 3}, {"comment": "x" * 5000}, {"comment": ["x"]}):
            self.assertIsNotNone(transcript.feedback_refusal(bad), bad)

    def test_the_page_draws_thumbs_and_a_thumbs_down_opens_the_flag(self):
        script = (UI / "static" / "app.js").read_text()
        page = (UI / "static" / "index.html").read_text()
        self.assertIn('if (rate(id, pair[0]) === "down") openExport(id);', script)
        self.assertIn("localStorage", script)
        self.assertIn('id="export-comment"', page)
        self.assertIn("feedback: feedback", script)


@unittest.skipIf(TestClient is None, "needs fastapi and httpx")
class FeedbackExportTests(TranscriptExportTests):
    def test_a_flagged_export_writes_a_flagged_object(self):
        response = self.export({"session": "ses_1aB", "bucket": "owned-bucket", "feedback": FeedbackTests.FEEDBACK})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["uri"].endswith("-ses_1aB-flagged.md"))
        (upload,) = self.uploads
        self.assertIn("FLAGGED by the user", upload.content.decode())

    def test_bad_feedback_writes_nothing(self):
        response = self.export({"session": "ses_1aB", "bucket": "owned-bucket", "feedback": {"ratings": {"msg_2": "meh"}}})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.uploads, [])
