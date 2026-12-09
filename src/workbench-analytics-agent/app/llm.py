"""Model access for the app.

The app calls Claude on Google Cloud's Vertex AI with whatever Google
credentials its environment already has. In Workbench that is the service
account Workbench creates for the person who launched the app.

Nothing in this file names a project. The project comes from the person using
the app. For now the only thing ever sent to a model is TEST_PROMPT: one fixed
sentence with nothing from any dataset in it.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass

import anthropic
import google.auth
from google.auth import exceptions as auth_errors

import data

# The whole of what the app sends. Nothing is ever filled into it.
TEST_PROMPT = (
    "This is a connection test. "
    "Reply with one short sentence saying you received this message."
)

# Optional starting values for the boxes on the page. The project is never
# written in this repository; each person enters the one their organization
# uses for model calls.
DEFAULT_PROJECT = os.environ.get("ASK_WORKBENCH_MODEL_PROJECT", "")
DEFAULT_REGION = os.environ.get("ASK_WORKBENCH_MODEL_REGION", "") or "us"
DEFAULT_MODEL = os.environ.get("ASK_WORKBENCH_MODEL", "") or "claude-opus-5-5"

TIMEOUT_SECONDS = 30.0
# Room for a model that thinks before it answers, on top of the one sentence.
MAX_TOKENS = 2048
MAX_DETAIL_CHARS = 300

# "us" is Google's United States multi-region; "us-east5" and the like are
# single regions. Nothing else is accepted, so model calls stay in the US.
_REGION_PATTERN = r"us(-[a-z]+[0-9]+)?"
_MODEL_PATTERN = r"claude-[a-z0-9][a-z0-9.@-]{0,60}"

_PERIMETER_MARKS = (
    "vpcservicecontrolsuniqueidentifier",
    "security_policy_violated",
    "organization's policy",
)


class ModelError(Exception):
    """A problem the page can show to the person as it is.

    `kind` is one of: bad_input, no_credentials, no_access, blocked,
    not_available, busy, timeout, unreachable, declined, other.

    `detail` is the model service's own sentence about a refused call, for
    whoever has to look into it. It is empty when the service said nothing.
    """

    def __init__(self, kind: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.kind = kind
        self.detail = detail


@dataclass(frozen=True)
class ModelReply:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    seconds: float
    host: str


def login() -> tuple[object, str]:
    """Return the environment's own Google credentials and who they belong to."""
    try:
        credentials, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
    except auth_errors.DefaultCredentialsError as error:
        raise ModelError(
            "no_credentials",
            "No Google credentials were found in this environment.",
        ) from error
    return credentials, data.identity_of(credentials)


def check_settings(project: str, region: str, model: str) -> tuple[str, str, str]:
    """Return the three settings without surrounding spaces, or say what is wrong."""
    project, region, model = ((value or "").strip() for value in (project, region, model))
    if not re.fullmatch(data.PROJECT_PATTERN, project):
        raise ModelError(
            "bad_input",
            "Enter the model project as a Google Cloud project ID, for example my-project.",
        )
    if not re.fullmatch(_REGION_PATTERN, region):
        raise ModelError(
            "bad_input",
            'Enter the region as "us" or a United States region such as us-east5. '
            "Model calls stay in the United States.",
        )
    if not re.fullmatch(_MODEL_PATTERN, model):
        raise ModelError(
            "bad_input", "Enter a Claude model name, for example claude-opus-5-5."
        )
    return project, region, model


def connect(project: str, region: str, credentials) -> anthropic.AnthropicVertex:
    """Create a client for Claude on Vertex AI in the given project and region.

    The project, region and credentials are always passed in, so settings left
    in the environment cannot change where the call goes or who makes it.
    """
    if os.environ.get("ANTHROPIC_CUSTOM_HEADERS"):
        raise ModelError(
            "bad_input",
            "This environment adds its own headers to model calls "
            "(ANTHROPIC_CUSTOM_HEADERS), so the app cannot be sure which sign-in "
            "would be used. Nothing was sent. Remove that setting and try again.",
        )
    client = anthropic.AnthropicVertex(
        project_id=project,
        region=region,
        credentials=credentials,
        timeout=TIMEOUT_SECONDS,
        max_retries=0,
        open_telemetry=False,
    )
    address = client.base_url
    if address.scheme != "https" or not (address.host or "").endswith(".googleapis.com"):
        client.close()
        raise ModelError(
            "bad_input",
            "This environment points model calls at an address that is not Google "
            "Cloud (ANTHROPIC_VERTEX_BASE_URL). Nothing was sent. Remove that "
            "setting and try again.",
        )
    return client


def send_test_prompt(client, model: str) -> ModelReply:
    """Send TEST_PROMPT, and nothing else, and return the model's reply."""
    started = time.monotonic()
    try:
        message = client.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            messages=[{"role": "user", "content": TEST_PROMPT}],
        )
    except Exception as error:
        raise _explain(error, model) from error
    seconds = time.monotonic() - started

    if message.stop_reason == "refusal":
        raise ModelError(
            "declined", "The model declined the test prompt, so there is no reply to show."
        )
    text = "".join(block.text for block in message.content if block.type == "text").strip()
    if not text:
        raise ModelError(
            "other",
            "The model was reached but returned no text. Try again, or try another model.",
        )
    return ModelReply(
        text=text,
        model=message.model,
        input_tokens=message.usage.input_tokens,
        output_tokens=message.usage.output_tokens,
        seconds=seconds,
        host=client.base_url.host,
    )


def run_check(project: str, region: str, model: str, credentials) -> ModelReply:
    """Check the settings, send the test prompt once, and return the reply."""
    project, region, model = check_settings(project, region, model)
    client = connect(project, region, credentials)
    try:
        return send_test_prompt(client, model)
    finally:
        client.close()


def _detail(error: Exception) -> str:
    """The service's own sentence about what went wrong, kept short."""
    body = getattr(error, "body", None)
    inner = body.get("error") if isinstance(body, dict) else None
    words = inner.get("message") if isinstance(inner, dict) else None
    if not isinstance(words, str) or not words.strip():
        words = getattr(error, "message", None) or str(error)
    words = " ".join(str(words).split())
    if len(words) > MAX_DETAIL_CHARS:
        words = words[:MAX_DETAIL_CHARS].rstrip() + "…"
    return words


def _explain(error: Exception, model: str) -> ModelError:
    """Turn a failed model call into a message for the person using the app."""
    kind, message = _kind_and_message(error, model)
    refused = isinstance(error, anthropic.APIStatusError) and kind != "other"
    return ModelError(kind, message, detail=_detail(error) if refused else "")


def _kind_and_message(error: Exception, model: str) -> tuple[str, str]:
    if isinstance(error, anthropic.APITimeoutError):
        return "timeout", f"The model did not answer within {TIMEOUT_SECONDS:g} seconds."
    if isinstance(error, (anthropic.APIConnectionError, auth_errors.TransportError)):
        return "unreachable", "Could not reach the model service from this environment."
    if isinstance(error, auth_errors.GoogleAuthError):
        return "no_credentials", "Google would not accept this environment's credentials."
    if not isinstance(error, anthropic.APIStatusError):
        return "other", f"The model call failed: {_detail(error)}"

    status = error.status_code
    # Some reasons are only in the response's details, not its one-line message.
    everything = f"{_detail(error)} {getattr(error, 'body', '')}".lower()
    if status == 403:
        if any(mark in everything for mark in _PERIMETER_MARKS):
            return (
                "blocked",
                "The security perimeter around this workspace blocked the call to "
                "the model project. This needs a change by the Workbench team. "
                "Do not try another route.",
            )
        if "has not been used in project" in everything or "service_disabled" in everything:
            return (
                "not_available",
                "Model calls are not turned on in that project. Check the project name.",
            )
        if "scope" in everything:
            return (
                "no_credentials",
                "This environment's Google credentials are not allowed to call the "
                "model service.",
            )
        return (
            "no_access",
            "This identity is not allowed to call models in that project. "
            "Ask the project's owner for access, then try again.",
        )
    if status == 404 or (status == 400 and "publisher model" in everything):
        return (
            "not_available",
            f"The model {model} is not available in that project and region. "
            "Check the model name. It may not be turned on there.",
        )
    if status == 401:
        return "no_credentials", "Google would not accept this environment's credentials."
    if status == 429 or status >= 500:
        return (
            "busy",
            "The model service is busy, or that project has no room left in its "
            "quota for this model. Try again in a minute.",
        )
    return "other", f"The model call failed: {_detail(error)}"
