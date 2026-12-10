# Assistant UI

The page people see when they open the app: the Research Assistant, a chat over the
OpenCode server that runs in the sandbox. It shows what the agent does as it does it: each tool
call with what was sent and returned, the MCP servers it is connected to, and every request for
the person's approval.

It is served at the app's root. OpenCode is the agent; this page and OpenCode's own web UI are
two windows onto the same server and the same sessions.

```
browser ──▶ Caddy :8080 ──▶ assistant-ui :9002 (server.py)
                               ├─ /            the page (static/)
                               ├─ /api/config  the chips and settings (chips.yaml, environment)
                               ├─ /oc/<path>   OpenCode's API, only the calls the page makes
                               ├─ /events      OpenCode's event stream, over a websocket
                               └─ /api/transcript  the transcript export, to a workspace bucket
                                                 │
                                                 ▼
                                    sandbox-broker:4096 ──▶ OpenCode in the sandbox
```

| File | What it is |
|---|---|
| `server.py` | The server: the page, the proxy to OpenCode, the event relay |
| `settings.py` | The calls the page may make, the chips file's checks, the event framing. No web framework, so the tests import it |
| `transcript.py` | The transcript export: the buckets it may write to, the object name, the file. No web framework |
| `chips.yaml` | The chips |
| `static/theme.css` | The brand: colours, fonts, radii. Nothing else |
| `static/app.js`, `style.css`, `index.html` | The page. No build step |
| `static/vendor/` | marked 15.0.12 and DOMPurify 3.4.17, copied from npm |
| `dev/` | Running it without the app (below) |

## What the page shows

- **Policy banner** above the chat, always in view: says that answers come from an AI model and
  can be wrong, and links the All of Us Data User Code of Conduct, Data and Statistics
  Dissemination Policy and Data Access Framework. The agent's rules are in
  [instructions.md](../../../features/src/agent-sandbox/sandbox/instructions.md).
- **Chips to start**: one per starter in `chips.yaml`. Picking one opens a session and sends its prompt.
- **Chips for what comes next**, above the text box once the assistant has answered: showing
  the code, saving a summary, and running a registered workflow.
- **Tool calls** as cards: the server, the tool, how long it took; open one for what was sent
  and returned.
- **Approvals**: when OpenCode asks before a call (such as `workflow_job_run`), a card shows
  what the call sends, with Allow and Deny.
- **Questions**: when the model asks through OpenCode's `question` tool, a card with the options.
- **Side panel**: the MCP servers and their state, the tools used in this session, where the
  assistant runs.
- **Sessions**: the left rail lists them; New session starts a clean one.
- **Export transcript**: saves the open session's transcript to a workspace bucket for support
  ("Transcript export").
- **Thumbs up and down** under each finished answer ("Feedback").

## Who sees the page

With `ASSISTANT_ACCESS` set to the app's access state (the ai-policy README, "Access and
features"), a person the app does not admit gets a page that says why, in place of the chat:
not in the beta or alpha group, the check could not be made (retrying), the check has not run
yet, or the app's machine cannot run the model. The page asks again every 30 seconds and
reloads when the answer changes. The chat stays hidden until the settings arrive, so it does not
show before the page. The server enforces the same answer: while the state does not admit the
person, `/oc` answers 403 and `/events` closes, so the gate does not rest on the page alone.
Unset or empty, nobody does: the gate stays shut. `ASSISTANT_ACCESS=open` turns it off, for
local development (`dev/run-dev.sh` sets it).

## Chips

`chips.yaml` has two lists, `starters` and `next_steps`. Each chip is a `label`, a `prompt`
(sent as the person's message, word for word), an optional `hint` and an optional `feature`
(a name from `features.yaml`): such a chip appears only when the access state has that feature
on. `about` is the text of
the side panel's last section. A chip without a label or a prompt stops the server at start.

The chips name no condition, gene, dataset or workflow, so they suit any workspace.

## Settings

| Variable | Default | |
|---|---|---|
| `OPENCODE_URL` | `http://127.0.0.1:4096` | The OpenCode server. In the app, `http://sandbox-broker:4096` |
| `ASSISTANT_INPUT` | `free` | `chips` hides the text box, so only the chips send |
| `ASSISTANT_TITLE` | `Research Assistant` | The header and the tab |
| `ASSISTANT_CHIPS` | `chips.yaml` beside the server | The chips file |
| `ASSISTANT_ACCESS` | unset (gate shut) | The access state ("Who sees the page"): a file path, or `open` to turn the gate off. In the app, `/ara/access.json` |
| `ASSISTANT_WORKSPACE_DATA` | unset (no bucket) | The workspace's buckets, for the transcript export. In the app, `/ara/workspace-data.json` |
| `HOST`, `PORT` | `127.0.0.1`, `9002` | Where the server listens |

## Transcript export

For support: the person picks **Export transcript**, then a bucket, then **Save to bucket**. The
server reads the session from OpenCode and writes one new Markdown file to
`gs://<bucket>/research-assistant/transcripts/<time>-<session>.md`. The file holds every message,
the model's thinking, and each tool call with what it sent and returned. Its header warns that it
may contain sensitive data, including row-level *All of Us* data.

- **The person starts it.** Nothing exports on its own.
- **Only to a bucket the workspace controls.** `start-services.sh` writes the workspace's buckets
  (the ai-policy feature's `workspace-data.py`) to `/ara/workspace-data.json` when the assistant
  starts. The server accepts only a `controlled` bucket from that file. A referenced bucket, such as
  a data collection's, is refused. A bucket made after the start appears after an app restart.
- **No download.** The page never holds the file. A download could move row-level data off
  the platform, which the Data User Code of Conduct forbids.
- **Outside the sandbox.** This server writes the file with the VM's service account (the metadata
  server). The agent in the sandbox has no part in it.
- **Never overwrites.** The upload sets `ifGenerationMatch=0`.

The same guards as `/oc` apply: the access gate, the cross-site check and a JSON body. A
sub-session's (a sub-agent's) messages are not in the file.

## Feedback

Each finished answer has a thumbs up and a thumbs down. Picking the same one again takes it back.

- **The ratings stay in this browser** (`localStorage`, per session). Nothing is sent when the
  person rates an answer.
- **A thumbs down flags the answer for support.** It opens the export dialog as "Flag this answer
  for support", with an optional comment. The person still picks the bucket and saves.
- **An exported transcript holds the ratings.** Its header counts them and holds the comment.
  Each rated answer is marked, and the flagged one says `FLAGGED by the user`. A flagged file's
  name ends in `-flagged.md`, so support can find it in a listing.

The server accepts only `up` or `down` per answer id, one flagged answer id, and a comment of at
most 4000 characters (`transcript.py`).

## Branding

`static/theme.css` holds every colour and font. Its values are the Verily Workbench style
guide's, with NVIDIA's public green as the accent. To change the look, edit that file. There
are no logo files: the header is text and a square drawn in CSS. To use logos, put them in
`static/` and change the header in `index.html`.

## Working on the UI

The app needs two H100s and an hour to start. The UI needs neither:

```sh
dev/run-dev.sh      # then open http://127.0.0.1:9002/
```

It starts two things and stops them together:

- OpenCode at the version the sandbox image pins, on Gemini through Vertex AI
  (`dev/opencode.dev.json`), with the agent's instructions from the agent-sandbox feature. It
  has no MCP servers.
- `server.py`.

In a Workbench app, open it through the app's proxy on port 9002. A change to `static/` shows on
reload; a change to `server.py` or `chips.yaml` needs the script restarted.

## What the server lets through

OpenCode's API includes shells, file reads and configuration changes. The page gets none of
them: `settings.py` lists the calls it makes (sessions, messages, sending, stopping, approvals,
questions, MCP status, the configuration for the model's name) and the server answers 404 to
the rest. A test checks every call in `app.js` is on the list. For a permission reply, only the replies
the page sends (`once`, `reject`) pass; `always` is refused with 400.

The calls are also guarded against other sites. A POST with a body must be `application/json`
(415 otherwise). A request the browser marks `Sec-Fetch-Site: cross-site` is refused on `/oc`
(403) and on `/events` (the websocket closes). No query string is passed on to OpenCode. The
server does not compare Origin with Host, because the proxies in front of it may rewrite Host.

Text from the model and from tools is untrusted. It reaches the page as text, or as markdown
through DOMPurify with an allow list: text formatting tags, links and tables, and the attributes
`href`, `title`, `colspan`, `rowspan` and `align`. Nothing that loads a URL (images, media, SVG,
frames, forms, `style`, `src`) survives. The server also sends a Content-Security-Policy that
allows scripts, styles, images and connections from the page's own origin only, so the browser
refuses a fetch to any other host even if the sanitizer missed one.

## Known limitations

- **A refused action** shows as a failed tool card, marked "blocked" when the error says
  denied, blocked, forbidden or policy. The sandbox's log of allowed and denied connections is
  not shown.
- **The tools of each MCP server** are not listed, only the ones used: OpenCode's API does not
  return them, and the policy decides which the agent sees.
- **Approval and question prompts** are shown for the page's own session only. A prompt raised
  by a sub-session (a sub-agent's) is not shown.
- **Sessions cannot be renamed or deleted** from the page.

Tests: `python3 -m unittest discover -s tests/ai-research-assistant` (`test_assistant_ui.py`).
