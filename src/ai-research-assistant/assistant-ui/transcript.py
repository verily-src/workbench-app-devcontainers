"""The transcript export (README.md, "Transcript export"): which buckets may hold a transcript,
where in the bucket it goes, and the file itself. Only the standard library, so the tests run
without the server's packages. server.py reads OpenCode and writes the file to the bucket."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

SESSION_ID = re.compile(r"[A-Za-z0-9_]+")
MESSAGE_ID = SESSION_ID
RATINGS = ("up", "down")
MAX_RATINGS = 1000
MAX_COMMENT = 4000
BUCKET_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{1,220}[a-z0-9]")
FOLDER = "research-assistant/transcripts"

WARNING = (
    "WARNING: this transcript may contain sensitive data, including row-level All of Us data and "
    "counts below the dissemination threshold. Keep it in this workspace. Do not download it or "
    "share it outside Workbench. Share it only with Workbench support, as the All of Us Data User "
    "Code of Conduct and Data and Statistics Dissemination Policy allow."
)


def owned_buckets(path):
    """The buckets the workspace controls, from the app's workspace-data.json (the ai-policy
    feature's workspace-data.py): a transcript may go only to one of them. None readable is []:
    a referenced bucket (a data collection's) or an unreadable workspace offers nothing."""
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(data, dict) or data.get("unavailable"):
        return []
    return sorted({r["bucket"] for r in data.get("resources") or []
                   if isinstance(r, dict) and r.get("type") == "storage"
                   and r.get("stewardship") == "controlled" and isinstance(r.get("bucket"), str)
                   and BUCKET_NAME.fullmatch(r["bucket"])})


def object_name(session_id, when, flagged=False):
    """Where the transcript goes in the bucket: one new object per export, never overwritten. A
    flagged one says so in its name, so support finds it in a listing."""
    return f"{FOLDER}/{when.strftime('%Y%m%dT%H%M%SZ')}-{session_id}{'-flagged' if flagged else ''}.md"


def feedback_refusal(feedback):
    """Why the page's feedback is refused, or None: {"ratings": {message id: up or down},
    "flagged": a message id or null, "comment": text}. Absent is no feedback."""
    if feedback is None:
        return None
    if not isinstance(feedback, dict):
        return "The feedback must be an object."
    ratings = feedback.get("ratings")
    ratings = {} if ratings is None else ratings
    if not isinstance(ratings, dict) or len(ratings) > MAX_RATINGS:
        return "The ratings must be an object of at most %d answers." % MAX_RATINGS
    for key, value in ratings.items():
        if not MESSAGE_ID.fullmatch(str(key)) or value not in RATINGS:
            return "Each rating is an answer's id and up or down."
    flagged = feedback.get("flagged")
    if flagged is not None and not (isinstance(flagged, str) and MESSAGE_ID.fullmatch(flagged)):
        return "The flagged answer must be an answer's id."
    comment = feedback.get("comment") or ""
    if not isinstance(comment, str) or len(comment) > MAX_COMMENT:
        return "The comment must be text of at most %d characters." % MAX_COMMENT
    return None


def _time(ms):
    if not isinstance(ms, (int, float)):
        return ""
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _fenced(text, kind=""):
    """Text in a code fence longer than any run of backticks in it, so nothing in it ends the fence."""
    text = str(text)
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{kind}\n{text}\n{fence}"


def _value(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return _fenced(value)
    return _fenced(json.dumps(value, indent=2, ensure_ascii=False), "json")


def _part(part):
    kind = part.get("type")
    if kind == "text" and (part.get("text") or "").strip() and not part.get("synthetic"):
        return [part["text"].strip()]
    if kind == "reasoning" and (part.get("text") or "").strip():
        return ["**Thinking**", "\n".join("> " + line for line in part["text"].strip().splitlines())]
    if kind == "tool":
        s = part.get("state") or {}
        lines = [f"**Tool call:** `{part.get('tool', '')}` ({s.get('status', 'unknown')})"]
        if s.get("input"):
            lines += ["Sent:", _value(s["input"])]
        if s.get("status") == "completed":
            lines += ["Returned:", _value(s.get("output", ""))]
        if s.get("status") == "error":
            lines += ["Error:", _fenced(s.get("error", ""))]
        return lines
    return []


def render(session, messages, exported_at, model="", feedback=None):
    """The transcript as Markdown: the warning header, then each message in order, with its text,
    the model's thinking and every tool call with what it sent and returned. feedback (checked
    with feedback_refusal) adds the person's ratings, the answer they flagged and their comment."""
    feedback = feedback or {}
    ratings = feedback.get("ratings") or {}
    flagged = feedback.get("flagged")
    lines = [
        "# Research Assistant transcript",
        "",
        "> " + WARNING,
        "",
        f"- Session: {session.get('title') or ''} ({session.get('id', '')})",
        f"- Session started: {_time((session.get('time') or {}).get('created'))}",
        f"- Exported: {exported_at.strftime('%Y-%m-%d %H:%M:%S UTC')}, by the user, for support",
    ]
    if model:
        lines.append(f"- Model: {model}")
    if flagged:
        lines.append("- Flagged by the user: yes (thumbs down; the answer is marked below)")
    if ratings:
        ups = sum(1 for r in ratings.values() if r == "up")
        lines.append(f"- Ratings: {ups} thumbs up, {len(ratings) - ups} thumbs down")
    if (feedback.get("comment") or "").strip():
        lines += ["- The user's comment:", "", _fenced(feedback["comment"].strip())]
    ordered = sorted(messages, key=lambda m: ((m.get("info") or {}).get("time") or {}).get("created") or 0)
    for item in ordered:
        info = item.get("info") or {}
        body = [line for part in item.get("parts") or [] for line in _part(part)]
        if info.get("error"):
            error = info["error"] if isinstance(info["error"], dict) else {"name": str(info["error"])}
            body.append("**Error:** " + str((error.get("data") or {}).get("message") or error.get("name") or "unknown"))
        if not body:
            continue
        who = "User" if info.get("role") == "user" else "Assistant"
        marks = []
        if info.get("id") in ratings:
            marks.append(f"rated thumbs {ratings[info['id']]}")
        if flagged and info.get("id") == flagged:
            marks.append("FLAGGED by the user")
        mark = f" [{', '.join(marks)}]" if marks else ""
        lines += ["", f"## {who} ({_time((info.get('time') or {}).get('created'))}){mark}", ""]
        lines += "\n\n".join(body).splitlines()
    return "\n".join(lines) + "\n"
