"""Tests for the page's Update control and Model connection dialog, using
Streamlit's own test runner. The model is a stand-in; nothing is sent anywhere.

Run from this folder's parent:
    app/.venv/bin/python -m unittest discover -s tests -v
"""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import streamlit as st
from streamlit.testing.v1 import AppTest

APP_DIR = Path(__file__).resolve().parent.parent / "app"
sys.path.insert(0, str(APP_DIR))

import llm  # noqa: E402

LAUNCHED = {
    "ASK_WORKBENCH_VERSION": "abc1234",
    "ASK_WORKBENCH_REF": "refs/heads/some-branch",
    "ASK_WORKBENCH_EXTRA_ARGS": '["--server.port=9999"]',
}


def run_page(environment: dict) -> AppTest:
    cleared = {name: "" for name in ("ASK_WORKBENCH_REF",)}
    with mock.patch.dict(os.environ, {**cleared, **environment}):
        os.environ.pop("ASK_WORKBENCH_UPDATE_PROBLEM", None)
        if "ASK_WORKBENCH_VERSION" not in environment:
            os.environ.pop("ASK_WORKBENCH_VERSION", None)
        page = AppTest.from_file(str(APP_DIR / "main.py"), default_timeout=30)
        page.run()
        return page


class UpdateControlTests(unittest.TestCase):
    def test_hidden_when_the_app_was_not_started_by_the_launcher(self):
        page = run_page({})
        self.assertFalse(page.exception)
        self.assertEqual([b.key for b in page.button if b.key == "update_app"], [])

    def test_hidden_when_updates_are_off(self):
        page = run_page({"ASK_WORKBENCH_UPDATE_PROBLEM": "updates are off", "ASK_WORKBENCH_REF": ""})
        self.assertEqual([b.key for b in page.button if b.key == "update_app"], [])

    def test_click_reruns_the_launcher_with_the_same_arguments(self):
        with mock.patch.dict(os.environ, LAUNCHED), \
                mock.patch("os.execv") as execv:
            page = AppTest.from_file(str(APP_DIR / "main.py"), default_timeout=30)
            page.run()
            self.assertFalse(page.exception)
            self.assertIn("version abc1234", " ".join(c.value for c in page.caption))
            page.button(key="update_app").click().run()

        execv.assert_called_once()
        program, arguments = execv.call_args.args
        self.assertEqual(program, sys.executable)
        self.assertEqual(arguments, [sys.executable, str(APP_DIR / "launcher.py"), "--server.port=9999"])
        self.assertIn("Updating", " ".join(c.value for c in page.caption))


def open_model_dialog() -> AppTest:
    page = AppTest.from_file(str(APP_DIR / "main.py"), default_timeout=30)
    page.run()
    page.button(key="open_model").click().run()
    return page


def send_test_prompt(page: AppTest) -> AppTest:
    # The test runner re-runs the whole page, which closes a dialog, so the
    # button that opens it is pressed again together with the one inside it.
    page.button(key="open_model").click()
    page.button(key="send_test_prompt").click()
    return page.run()


class ModelConnectionTests(unittest.TestCase):
    REPLY = llm.ModelReply(
        text="Received your message.",
        model="claude-test-model",
        input_tokens=12,
        output_tokens=7,
        seconds=1.25,
        host="aiplatform.us.rep.googleapis.com",
    )

    def setUp(self):
        st.cache_resource.clear()  # the sign-in is remembered between pages
        self.credentials = object()
        login = mock.patch.object(
            llm, "login", return_value=(self.credentials, "someone@example.com")
        )
        login.start()
        self.addCleanup(login.stop)

    def test_the_button_is_in_the_top_bar(self):
        page = run_page({})
        self.assertFalse(page.exception)
        self.assertEqual([b.key for b in page.button if b.key == "open_model"], ["open_model"])

    def test_the_dialog_says_who_calls_the_model_and_what_is_sent(self):
        page = open_model_dialog()
        self.assertFalse(page.exception)
        self.assertIn("Model calls run as: someone@example.com", [t.value for t in page.text])
        self.assertIn(llm.TEST_PROMPT, " ".join(c.value for c in page.caption))
        self.assertEqual(page.text_input(key="model_region_input").value, llm.DEFAULT_REGION)
        self.assertEqual(page.text_input(key="model_name_input").value, llm.DEFAULT_MODEL)

    def test_the_reply_is_shown(self):
        with mock.patch.object(llm, "run_check", return_value=self.REPLY) as run_check:
            page = open_model_dialog()
            page.text_input(key="model_project_input").set_value(" some-project ")
            send_test_prompt(page)
        self.assertFalse(page.exception)
        run_check.assert_called_once_with(
            "some-project", llm.DEFAULT_REGION, llm.DEFAULT_MODEL, self.credentials
        )
        self.assertEqual([s.value for s in page.success], ["The model answered."])
        self.assertIn("Received your message.", [t.value for t in page.text])
        self.assertIn("claude-test-model", " ".join(c.value for c in page.caption))

    def test_nothing_is_sent_without_a_project(self):
        with mock.patch.object(llm, "run_check") as run_check:
            page = send_test_prompt(open_model_dialog())
        self.assertFalse(page.exception)
        run_check.assert_not_called()
        self.assertEqual(len(page.info), 1)

    def test_a_problem_is_shown_in_plain_words(self):
        problem = llm.ModelError("no_access", "This identity is not allowed to call models.")
        with mock.patch.object(llm, "run_check", side_effect=problem):
            page = open_model_dialog()
            page.text_input(key="model_project_input").set_value("some-project")
            send_test_prompt(page)
        self.assertFalse(page.exception)
        self.assertEqual([e.value for e in page.error], ["This identity is not allowed to call models."])
        self.assertEqual(len(page.success), 0)

    def test_the_services_own_sentence_is_shown_under_the_problem(self):
        problem = llm.ModelError("no_access", "Not allowed.", detail="Permission denied on resource.")
        with mock.patch.object(llm, "run_check", side_effect=problem):
            page = open_model_dialog()
            page.text_input(key="model_project_input").set_value("some-project")
            send_test_prompt(page)
        self.assertFalse(page.exception)
        self.assertIn("The service said: Permission denied on resource.", [c.value for c in page.caption])

    def test_a_sign_in_problem_is_shown_instead_of_the_form(self):
        problem = llm.ModelError("no_credentials", "No Google credentials were found.")
        with mock.patch.object(llm, "login", side_effect=problem):
            page = open_model_dialog()
        self.assertFalse(page.exception)
        self.assertEqual([e.value for e in page.error], ["No Google credentials were found."])
        self.assertEqual([b.key for b in page.button if b.key == "send_test_prompt"], [])

    def test_the_page_still_works_when_the_model_package_is_missing(self):
        # Importing a module set to None fails the way a missing package does.
        with mock.patch.dict(sys.modules, {"llm": None}):
            page = open_model_dialog()
        self.assertFalse(page.exception)
        self.assertEqual(len(page.warning), 1)
        self.assertEqual([b.key for b in page.button if b.key == "send_test_prompt"], [])


if __name__ == "__main__":
    unittest.main()
