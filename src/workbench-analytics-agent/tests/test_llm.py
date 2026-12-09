"""Tests for app/llm.py, using a stand-in for the model service. No network.

Run from this folder's parent:
    app/.venv/bin/python -m unittest discover -s tests -v
"""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import anthropic
import httpx2
from google.auth import exceptions as auth_errors

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

import llm  # noqa: E402

PROJECT = "some-project"
REGION = "us"
MODEL = "claude-test-model"
HOST = "aiplatform.us.rep.googleapis.com"
REQUEST = httpx2.Request("POST", f"https://{HOST}/v1/models")


def text(value):
    return SimpleNamespace(type="text", text=value)


def thinking():
    # Thinking blocks carry no `text` attribute.
    return SimpleNamespace(type="thinking", thinking="", signature="abc")


def message(*blocks, stop_reason="end_turn", model=MODEL, input_tokens=12, output_tokens=7):
    return SimpleNamespace(
        content=list(blocks),
        stop_reason=stop_reason,
        model=model,
        usage=SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens),
    )


def status_error(error_class, status, detail):
    body = {"error": {"code": status, "message": detail}}
    response = httpx2.Response(status, request=REQUEST, json=body)
    return error_class(detail, response=response, body=body)


class FakeMessages:
    def __init__(self, reply=None, error=None):
        self.reply = reply
        self.error = error
        self.calls = []

    def create(self, **arguments):
        self.calls.append(arguments)
        if self.error:
            raise self.error
        return self.reply


class FakeClient:
    """Records every call and returns whatever the test set up."""

    def __init__(self, reply=None, error=None):
        self.messages = FakeMessages(reply if reply is not None else message(text("Received.")), error)
        self.base_url = httpx2.URL(f"https://{HOST}/v1/")
        self.closed = False

    def close(self):
        self.closed = True


def clean_environment():
    """The process environment without any setting the model client reads."""
    names = ("ANTHROPIC_VERTEX_BASE_URL", "ANTHROPIC_CUSTOM_HEADERS")
    kept = {name: value for name, value in os.environ.items() if name not in names}
    return mock.patch.dict(os.environ, kept, clear=True)


class TestPromptTests(unittest.TestCase):
    def test_the_prompt_is_one_fixed_sentence_with_nothing_filled_in(self):
        self.assertTrue(llm.TEST_PROMPT.strip())
        self.assertNotIn("{", llm.TEST_PROMPT)
        self.assertNotIn("%s", llm.TEST_PROMPT)


class CheckSettingsTests(unittest.TestCase):
    def test_returns_the_values_without_surrounding_spaces(self):
        self.assertEqual(
            llm.check_settings(f" {PROJECT} ", " us-east5 ", " claude-opus-5-5 "),
            (PROJECT, "us-east5", "claude-opus-5-5"),
        )

    def test_rejects_a_project_that_is_not_a_project_id(self):
        for value in ["", None, "Some-Project", "some project", "some-project.some_dataset", "p"]:
            with self.subTest(value=value):
                with self.assertRaises(llm.ModelError) as caught:
                    llm.check_settings(value, REGION, MODEL)
                self.assertEqual(caught.exception.kind, "bad_input")

    def test_accepts_only_united_states_regions(self):
        for value in ["us", "us-east5", "us-central1"]:
            with self.subTest(value=value):
                self.assertEqual(llm.check_settings(PROJECT, value, MODEL)[1], value)
        for value in ["", None, "global", "eu", "europe-west1", "us east", "usa", "us-"]:
            with self.subTest(value=value):
                with self.assertRaises(llm.ModelError) as caught:
                    llm.check_settings(PROJECT, value, MODEL)
                self.assertEqual(caught.exception.kind, "bad_input")

    def test_accepts_only_claude_model_names(self):
        for value in ["claude-opus-5-5", "claude-opus-4-5@20251101"]:
            with self.subTest(value=value):
                self.assertEqual(llm.check_settings(PROJECT, REGION, value)[2], value)
        for value in ["", None, "gpt-4", "claude opus", "claude-", "claude-" + "x" * 100, "claude-a/b"]:
            with self.subTest(value=value):
                with self.assertRaises(llm.ModelError) as caught:
                    llm.check_settings(PROJECT, REGION, value)
                self.assertEqual(caught.exception.kind, "bad_input")


class LoginTests(unittest.TestCase):
    def test_returns_the_credentials_and_who_they_belong_to(self):
        credentials = SimpleNamespace(service_account_email="vm@example.iam.gserviceaccount.com")
        with mock.patch("google.auth.default", return_value=(credentials, "some-project")) as default:
            self.assertEqual(
                llm.login(), (credentials, "vm@example.iam.gserviceaccount.com")
            )
        self.assertEqual(
            default.call_args.kwargs["scopes"], ["https://www.googleapis.com/auth/cloud-platform"]
        )

    def test_missing_credentials_are_explained(self):
        with mock.patch("google.auth.default", side_effect=auth_errors.DefaultCredentialsError("none")):
            with self.assertRaises(llm.ModelError) as caught:
                llm.login()
        self.assertEqual(caught.exception.kind, "no_credentials")


class ConnectTests(unittest.TestCase):
    def test_uses_the_given_project_region_and_credentials_not_the_environment(self):
        credentials = object()
        stray = {"ANTHROPIC_VERTEX_PROJECT_ID": "another-project", "CLOUD_ML_REGION": "europe-west1"}
        with clean_environment(), mock.patch.dict(os.environ, stray):
            client = llm.connect(PROJECT, REGION, credentials)
        self.assertEqual(client.project_id, PROJECT)
        self.assertEqual(client.region, REGION)
        self.assertIs(client.credentials, credentials)
        self.assertEqual(client.base_url.host, HOST)

    def test_a_single_region_has_its_own_address(self):
        with clean_environment():
            client = llm.connect(PROJECT, "us-east5", object())
        self.assertEqual(client.base_url.host, "us-east5-aiplatform.googleapis.com")

    def test_one_attempt_with_a_time_limit_and_no_tracing(self):
        made = SimpleNamespace(base_url=httpx2.URL(f"https://{HOST}/v1/"))
        credentials = object()
        with clean_environment(), mock.patch.object(
            llm.anthropic, "AnthropicVertex", return_value=made
        ) as client_class:
            self.assertIs(llm.connect(PROJECT, REGION, credentials), made)
        client_class.assert_called_once_with(
            project_id=PROJECT,
            region=REGION,
            credentials=credentials,
            timeout=llm.TIMEOUT_SECONDS,
            max_retries=0,
            open_telemetry=False,
        )

    def test_refuses_an_address_that_is_not_google(self):
        for address in [
            "https://example.com/v1",
            "https://evilgoogleapis.com/v1",
            "http://aiplatform.googleapis.com/v1",
        ]:
            with self.subTest(address=address):
                with clean_environment(), mock.patch.dict(
                    os.environ, {"ANTHROPIC_VERTEX_BASE_URL": address}
                ):
                    with self.assertRaises(llm.ModelError) as caught:
                        llm.connect(PROJECT, REGION, object())
                self.assertEqual(caught.exception.kind, "bad_input")

    def test_refuses_to_run_with_extra_request_headers_from_the_environment(self):
        # Such a header could replace the sign-in the page says it is using.
        headers = {"ANTHROPIC_CUSTOM_HEADERS": "Authorization: Bearer someone-else"}
        with clean_environment(), mock.patch.dict(os.environ, headers):
            with self.assertRaises(llm.ModelError) as caught:
                llm.connect(PROJECT, REGION, object())
        self.assertEqual(caught.exception.kind, "bad_input")


class SendTestPromptTests(unittest.TestCase):
    def test_sends_only_the_fixed_prompt(self):
        client = FakeClient()
        llm.send_test_prompt(client, MODEL)
        self.assertEqual(
            client.messages.calls,
            [
                {
                    "model": MODEL,
                    "max_tokens": llm.MAX_TOKENS,
                    "messages": [{"role": "user", "content": llm.TEST_PROMPT}],
                }
            ],
        )

    def test_returns_the_reply_text_and_what_the_call_used(self):
        client = FakeClient(message(thinking(), text("Received "), text("your message.")))
        reply = llm.send_test_prompt(client, MODEL)
        self.assertEqual(reply.text, "Received your message.")
        self.assertEqual(reply.model, MODEL)
        self.assertEqual((reply.input_tokens, reply.output_tokens), (12, 7))
        self.assertEqual(reply.host, HOST)
        self.assertGreaterEqual(reply.seconds, 0)

    def test_a_declined_prompt_is_explained(self):
        client = FakeClient(message(stop_reason="refusal"))
        with self.assertRaises(llm.ModelError) as caught:
            llm.send_test_prompt(client, MODEL)
        self.assertEqual(caught.exception.kind, "declined")

    def test_a_reply_with_no_text_is_explained(self):
        client = FakeClient(message(thinking(), stop_reason="max_tokens"))
        with self.assertRaises(llm.ModelError) as caught:
            llm.send_test_prompt(client, MODEL)
        self.assertEqual(caught.exception.kind, "other")

    def test_a_failed_call_is_explained_not_raised_as_it_is(self):
        client = FakeClient(error=status_error(anthropic.NotFoundError, 404, "model not found"))
        with self.assertRaises(llm.ModelError) as caught:
            llm.send_test_prompt(client, MODEL)
        self.assertEqual(caught.exception.kind, "not_available")


class ExplainTests(unittest.TestCase):
    def kind_of(self, error):
        client = FakeClient(error=error)
        with self.assertRaises(llm.ModelError) as caught:
            llm.send_test_prompt(client, MODEL)
        message_shown = str(caught.exception)
        self.assertTrue(message_shown)
        self.assertNotIn("Traceback", message_shown)
        return caught.exception.kind

    def test_each_kind_of_failure(self):
        perimeter = (
            "Request is prohibited by organization's policy. "
            "vpcServiceControlsUniqueIdentifier: abc123"
        )
        cases = [
            (status_error(anthropic.PermissionDeniedError, 403, perimeter), "blocked"),
            (status_error(anthropic.PermissionDeniedError, 403, "SECURITY_POLICY_VIOLATED"), "blocked"),
            (
                status_error(
                    anthropic.PermissionDeniedError,
                    403,
                    "Vertex AI API has not been used in project 123 before or it is disabled.",
                ),
                "not_available",
            ),
            (
                status_error(
                    anthropic.PermissionDeniedError,
                    403,
                    "Permission 'aiplatform.endpoints.predict' denied on resource",
                ),
                "no_access",
            ),
            (status_error(anthropic.NotFoundError, 404, "Publisher Model was not found"), "not_available"),
            (
                status_error(
                    anthropic.BadRequestError, 400, "Project is not allowed to use Publisher Model"
                ),
                "not_available",
            ),
            (status_error(anthropic.BadRequestError, 400, "max_tokens: too large"), "other"),
            (status_error(anthropic.AuthenticationError, 401, "invalid token"), "no_credentials"),
            (
                status_error(
                    anthropic.PermissionDeniedError,
                    403,
                    "Request had insufficient authentication scopes. ACCESS_TOKEN_SCOPE_INSUFFICIENT",
                ),
                "no_credentials",
            ),
            (auth_errors.RefreshError("Reauthentication is needed"), "no_credentials"),
            (status_error(anthropic.RateLimitError, 429, "Quota exceeded"), "busy"),
            (status_error(anthropic.InternalServerError, 503, "unavailable"), "busy"),
            (anthropic.APITimeoutError(REQUEST), "timeout"),
            (anthropic.APIConnectionError(request=REQUEST), "unreachable"),
            (auth_errors.TransportError("could not reach the sign-in service"), "unreachable"),
            (ValueError("something odd"), "other"),
        ]
        for error, kind in cases:
            with self.subTest(error=str(error)[:50], kind=kind):
                self.assertEqual(self.kind_of(error), kind)

    def test_an_unexpected_failure_shows_the_services_own_words(self):
        client = FakeClient(error=status_error(anthropic.BadRequestError, 400, "max_tokens: too large"))
        with self.assertRaises(llm.ModelError) as caught:
            llm.send_test_prompt(client, MODEL)
        self.assertIn("max_tokens: too large", str(caught.exception))

    def test_only_the_services_own_sentence_is_shown_not_the_whole_response(self):
        body = {"error": {"code": 400, "message": "max_tokens: too large", "status": "INVALID_ARGUMENT"}}
        response = httpx2.Response(400, request=REQUEST, json=body)
        error = anthropic.BadRequestError(f"Error code: 400 - {body}", response=response, body=body)
        with self.assertRaises(llm.ModelError) as caught:
            llm.send_test_prompt(FakeClient(error=error), MODEL)
        self.assertIn("max_tokens: too large", str(caught.exception))
        self.assertNotIn("INVALID_ARGUMENT", str(caught.exception))
        self.assertNotIn("Error code", str(caught.exception))

    def test_a_refusal_keeps_the_services_own_sentence_beside_the_plain_one(self):
        said = "Permission 'aiplatform.endpoints.predict' denied on resource (or it may not exist)."
        client = FakeClient(error=status_error(anthropic.PermissionDeniedError, 403, said))
        with self.assertRaises(llm.ModelError) as caught:
            llm.send_test_prompt(client, MODEL)
        self.assertEqual(caught.exception.kind, "no_access")
        self.assertNotIn("aiplatform", str(caught.exception))
        self.assertEqual(caught.exception.detail, said)

    def test_a_problem_found_before_sending_has_no_service_sentence(self):
        with self.assertRaises(llm.ModelError) as caught:
            llm.check_settings("", REGION, MODEL)
        self.assertEqual(caught.exception.detail, "")

    def test_a_long_message_from_the_service_is_cut_short(self):
        client = FakeClient(error=status_error(anthropic.BadRequestError, 400, "x" * 5000))
        with self.assertRaises(llm.ModelError) as caught:
            llm.send_test_prompt(client, MODEL)
        self.assertLess(len(str(caught.exception)), 500)


class RunCheckTests(unittest.TestCase):
    def test_bad_settings_stop_before_anything_is_sent(self):
        with mock.patch.object(llm, "connect") as connect:
            with self.assertRaises(llm.ModelError) as caught:
                llm.run_check("", REGION, MODEL, object())
        self.assertEqual(caught.exception.kind, "bad_input")
        connect.assert_not_called()

    def test_connects_with_the_cleaned_settings_and_returns_the_reply(self):
        client = FakeClient()
        credentials = object()
        with mock.patch.object(llm, "connect", return_value=client) as connect:
            reply = llm.run_check(f" {PROJECT} ", " us ", f" {MODEL} ", credentials)
        connect.assert_called_once_with(PROJECT, "us", credentials)
        self.assertEqual(reply.text, "Received.")
        self.assertEqual(client.messages.calls[0]["model"], MODEL)
        self.assertTrue(client.closed)

    def test_the_connection_is_closed_when_the_call_fails(self):
        client = FakeClient(error=anthropic.APIConnectionError(request=REQUEST))
        with mock.patch.object(llm, "connect", return_value=client):
            with self.assertRaises(llm.ModelError):
                llm.run_check(PROJECT, REGION, MODEL, object())
        self.assertTrue(client.closed)


if __name__ == "__main__":
    unittest.main()
