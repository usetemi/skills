---
name: call-me-maybe
description: Build a reusable voice layer for AI agents on Cartesia Managed Agents: give an agent you normally type to (a personal assistant, a coworker agent, a coding agent) the ability to call the user by phone, hold a live spoken conversation, and hand back a transcript. Ships a stdlib-only Python webhook server and build/call scripts, with a fenced end-call configuration (the agent hangs up only once the callee is done and after a goodbye) and a WebSocket simulated caller for testing without dialing anyone. Continually a prototype. Use when the user wants to talk to an AI agent by phone instead of typing, wants an agent that calls them to coach, interview, remind, teach, or check in, or asks to build, debug, or extend a Cartesia voice agent or its call webhooks.
---

# call-me-maybe: a voice layer for calling AI agents

## Status: continually a prototype

This skill is a living prototype, not a finished platform. It documents the pattern as proven in real calls and keeps changing as the voice layer gets reused for more agents. Treat every detail as the current best-known version: when something fails, verify the path against the live API before improvising, and fold what you learn back in (see "Maintaining this skill").

## What this is

The point is a **reusable voice layer for AI agents**: an agent you normally type to (a personal assistant, a coworker agent, even a coding agent) becomes someone you can talk to on the phone. The agent calls you, you have a real conversation out loud, and a transcript comes back to the agent that asked. Talking instead of typing is the product; Cartesia is today's implementation of the layer.

A Cartesia **Managed Agent** does the talking: it places an outbound call from a Cartesia phone number, runs the conversation in real time (native turn detection, streaming TTS), and emits events to a webhook server you control. Your server stores the transcript and can expose **webhook tools** the agent calls mid-conversation (fetch data, start a background job, look something up).

Two proven shapes:

- **One-off tutor / companion**: instructions plus the standard tools, nothing else. Fastest path from idea to ringing phone.
- **Coached session with a slow advisor**: the agent interviews; a second, stronger model reviews notes asynchronously behind two tools (`start_advisor` fires it and returns immediately, `fetch_updates` delivers its note later). The call never blocks on the slow model. `server/example/` is this shape.

## Architecture

```
                ┌──────────────────── Cartesia cloud ────────────────────┐
                │  Managed Agent (prompt/config frozen at call start)    │
                │  model + voice + instructions + system tools           │
                └──────┬──────────────────────┬──────────────────┬───────┘
              phone audio               event webhook        webhook tools
                       │                      │                  │
                 the callee           callserver.py         callserver.py
                                     transcripts, logs     per-call state,
                                                           background jobs
```

- Per-call context goes in as **dynamic variables** at call setup (`{{session_date}}` in the instructions). There is **no live prompt steering** mid-call: a call stays on the config it started with. Steer through tools (the agent polls a fetch tool) or pre-authorize a knowledge source in the prompt.
- Any always-on host with a public HTTPS URL can run the server. Each agent that places calls runs **its own server and deployment directory**; agents never share a server or its secrets.

## Shared code

`server/` is stdlib-only Python 3.11+, linted by ruff and tested offline in CI (`.github/workflows/lint.yml`). Each module's docstring is its contract.

| File | Role |
|---|---|
| `callserver.py` | The webhook server: call events, webhook tools, transcript reads. `BackgroundJobs` runs slow tool work. |
| `standard_tools.py` | `take_note`, `web_search` and `ask_advisor`, which every agent gets (see Standard tools). |
| `advisor.py` | One short Opus answer for `ask_advisor`, tuned for the wait the caller hears. |
| `gateway.py` | Finds an upstream's base URL: an env var, or the Sprites gateway connection for its host. |
| `cartesia.py` | The API client. Owns the version header, the API base, and the mixed `/agents` vs `/v1/agents` paths. |
| `build_agent.py` | Creates or updates the event webhook, tools and agent, then verifies by readback. `DEFAULT_CONFIG` is the canonical agent config. |
| `place_call.py` | Dials one real phone. Never a test step. |
| `ws_session.py` | Mints a WebSocket session for a simulated caller. |
| `example/` | A deployment: `agent.json`, `instructions.txt`, `tools.json`, `tools.py`. Copy it to start a new caller. |

A deployment directory also holds `secret.txt` and `tool_token.txt` (mode 0600, enforced at startup, git-ignored) and the runtime `state/` and `build_results.json`. Secrets, phone numbers and transcripts never go in git.

No shared code handles an API key. The Cartesia base comes from `CARTESIA_API_BASE` (any proxy that injects Cartesia auth) or, inside a sprite labeled `conn:cartesia`, the Sprites gateway; Exa's from `EXA_API_BASE` or a sprite labeled `conn:exa`; Anthropic's from `ANTHROPIC_API_BASE` or a sprite labeled `conn:anthropic`. See `gateway.py`.

## Build order

1. **Deployment directory.** Copy `server/example/`, write the instructions, set the agent's name, greeting, voice, timezone and voicemail message in `agent.json`, define any tools beyond the standard ones in `tools.json` and their handlers in `tools.py` (or delete both). Generate the two secret files with mode 0600.
2. **Server.** `python3 server/callserver.py --deployment DIR` on the host, reachable at a public HTTPS URL.
3. **Agent.** `python3 server/build_agent.py --deployment DIR --public-url https://...`. It creates the webhook (`/agents/webhooks`), each tool (`/v1/agents/tools`) and the agent (`/v1/agents`), records the ids in `build_results.json`, and exits non-zero unless `GET /v1/agents/{id}` shows the webhook, tools and system tools it sent. Re-running PATCHes instead of creating duplicates.
4. **Test** with a simulated caller (below). Never by dialing the user.
5. **Call.** `python3 server/place_call.py --deployment DIR --from-number-id ap_... --to +1... --var session_date="Tuesday, November 10, 2026"`. A 2xx with an agent call id means the dial is placed, not that the callee answered; the webhook events say what happened.

### After the call: processing starts on its own

The end of a call should start its follow-up with no one asking: summarize it, act on anything the callee asked for, report back. Two hooks, pick by how the calling agent can be reached:

- **The agent waits for the call.** `place_call.py --wait 1800` dials, then polls the deployment's own server until the call ends and prints the conversation as JSON lines (turns, tool calls, `end_reason`). An agent that can stay in its turn, or poll in short steps, processes the call the moment it ends. Short-lived exec paths that time out on long commands should poll `GET /transcript?call_id=<id>` (header `X-Webhook-Secret`) in a loop instead: 404 until the call ends, then the stored terminal event.
- **The server hands the call off.** Define `on_call_end(record)` in the deployment's `tools.py`. `callserver.py` runs it once per call, on a background thread, right after storing the terminal event (`record` is what `GET /transcript` returns). Use it to wake or notify the agent that placed the call: write to its queue, call its wake endpoint, start its job. Keep secrets for that in the deployment directory, never in the code. `conversation(event)` in `callserver.py` turns the terminal event into the same JSON lines `--wait` prints. Prefer the wait when the agent can stay in its turn: a wake endpoint has to exist and accept the hook's call, and some agent hosts don't offer one.

Either way, notes the callee asked for during the call (taken by a note tool, for example) are follow-up work for the calling agent, not just transcript lines. Simulated WebSocket sessions end as `call_failed` / `client_disconnected`; that is expected, not an error.

## Agent config: why each setting

`build_agent.py`'s `DEFAULT_CONFIG` holds the values; this is the reasoning a deployment shouldn't override without cause.

- `model: claude-sonnet-5`, `speculative_generation: true`, `prompt_optimization: false` (you wrote the prompt; don't let the platform rewrite it).
- `audio.input.keyterms`: names and jargon the recognizer should expect. This measurably helps transcription. Pick `audio.output.voice_id` once and reuse it across agents for a consistent persona.
- `turn.inactivity_end_call_secs` at most 240 (the API rejects more); `inactivity_check_in_secs: null` (no robotic "are you still there?").
- `end_call` is enabled but **fenced**: only once the callee says goodbye, asks to end the call, or says they're finished with the call's purpose covered, and only after a clear goodbye. Don't ask "anything else?" or "anything to note?" before ending: on real calls that read as a nag ([2026-12-13](learnings/2026-12-13-tools-on-calls.md)). An agent that hangs up on its own timing will eventually hang up on the user mid-thought. State the fence in the instructions too.
- `skip_turn`: stay silent when the caller's turn is clearly unfinished (trailing off, thinking aloud), `wait_timeout_secs: 120`.
- `voicemail_detection`: usable only before any live human has spoken, with a message of **at most ~15 seconds**: who is calling and what about, nothing more. Longer gets cut off and sounds broken.
- `send_dtmf`, `transfer_to_number`, `say_verbatim`: disabled.

## Standard tools

Every agent gets `take_note`, `web_search` and `ask_advisor`: `build_agent.py` registers them ahead of the deployment's `tools.json`, `callserver.py` serves them ahead of its `tools.py`, and a deployment can't drop or redefine them. A caller that can't write down what it's asked, look something up, or think a hard question through fails the person it called.

- `take_note` appends to `state/notes.jsonl`. Notes are follow-up work for the agent that placed the call.
- `web_search` asks Exa's `/answer` (about 1.5 s on the sprite gateway) and returns the answer without `[n]` markers, plus source titles marked not to read aloud. It uses `pre_tool_speech: auto`, so the agent can say it's looking something up. If Exa can't be reached, the agent hears a fallback and offers a note instead.
- `ask_advisor` sends a judgment question, plus the context the agent passes, to Claude Opus 5.5 and returns at most two spoken sentences, so the voice model can stay fast. The wait is roughly time to first token plus output tokens over output speed, and Opus always thinks, with thinking counted as output. So the request sets `effort: low`, asks for two sentences, caps the input, and uses fast mode (`speed: fast`), retrying at standard speed on a 429. It uses `pre_tool_speech: auto` for the filler. Through the sprite gateway, a short question took about 1.2 s fast and 1.8 s at standard speed. It answers in one call, unlike the example's slow `start_advisor`/`fetch_updates` pair, which suits consults that take ~20 s.
- Cartesia has no built-in search or notes. Its system tools are `end_call`, `skip_turn`, `voicemail_detection`, `send_dtmf`, `transfer_to_number` and `say_verbatim` ([2026-12-13](learnings/2026-12-13-tools-on-calls.md)). Name the standard tools in the instructions so the agent reaches for them.

## Webhook tools

- Every tool is keyed per call by the `system__conversation_id` dynamic variable (`build_agent.py` adds the `conversation_id` property). **Dynamic-variable parameters cannot be `required`**; the API rejects the tool.
- Tools run `execution_mode: immediate`, `pre_tool_speech: off` (a spec can set its own), `response_timeout_secs` around 20, bearer-token auth.
- Long work never runs inside a tool call. The handler acknowledges in under a second and `BackgroundJobs` runs the work in a thread, retrying transport errors up to 3 times; a fetch tool returns the result when ready, or a "still thinking / proceed without it" message.
- **Silence during a slow tool call reads as a hang.** If a fetch can take more than a few seconds (an advisor consult can take ~20), prompt the agent to say a short filler when it starts waiting and to check in every ~5 seconds until the result lands. Callers start saying "hello?" after ~10 seconds of silence, and the agent must never let that read as a cue to abandon the pending result. ([2026-11-17 interview](learnings/2026-11-17-cartesia-product-interview.md))

## Testing without calling anyone

Never test by dialing the user. Use a **simulated caller over Cartesia WebSocket**:

1. Generate the synthetic caller's lines as audio with Cartesia TTS ahead of time.
2. `ws_session.py` mints a call-bound session (single-use token, a few minutes to connect) and prints a URL that already carries the version parameter the handshake needs.
3. A WebSocket client streams the lines, records every agent turn and tool call, and asserts on the transcript: did the right tools fire, in the right order, with faithful parameters? The client needs a WebSocket library, so it is not part of the stdlib server code.
4. Run the client from a **normal host, not from inside a sprite**: the sprite network path kills long-lived WebSockets after ~1–2 minutes. Minting the session can still happen inside the sprite.

There is **no tool-test API** (`/v1/agents/tools/{id}/test` 404s in every shape tried). The simulated caller is the test path.

## Writing instructions for a voice agent

- Write for the ear: short spoken sentences, no lists, no formatting, nothing that only makes sense on a screen.
- **One to two sentences per turn, with human disfluencies** (ums, hmms) where they fit. Sonic adheres well to speaking-style instructions, and this is the single biggest naturalness lever. A verbose self-introduction is the top hangup cause on outbound calls to busy people. ([2026-11-17 interview](learnings/2026-11-17-cartesia-product-interview.md))
- **Outbound task calls: the first 30 seconds decide.** One objective, stated immediately; outside IVR navigation and hold time, the conversation itself should run about 60 seconds. No upfront AI disclosure is required; if the callee asks whether the agent is an AI, it answers yes honestly.
- **Hard vocabulary goes in dictionaries, not hopes.** Hard-to-say words belong in a Cartesia pronunciation dictionary (phoneme entries; Cartesia's pronunciation guide plus a coding agent produces them), and hard-to-hear words belong in `audio.input.keyterms`.
- State the conversation norms explicitly: don't repeat back what the caller said, don't summarize unless asked, answer the question asked then stop and let them steer, offer one follow-up direction at a time.
- Give the agent its knowledge in the prompt for a one-off agent (a few thousand words is fine); for anything that changes, prefer a fetch tool over prompt stuffing.
- Tell it what to do at the edges: unsure → say so and reason aloud; wrapping up → the end_call fence above; silence → wait (skip_turn), don't narrate.

## Pitfalls (each one cost real time once)

The code now prevents the first five; they stay here so a reader working without it knows them.

- Re-running `build_agent.py` on an unchanged config: the API rejects a `version_description` with 400, so the code retries without one. The agent readback lists every system tool the API knows, with `null` for disabled ones (`say_verbatim` appeared in Dec 2026), so compare enabled tools only.
- Mixed path versioning: webhooks (`/agents/webhooks`) and calls (`/agents/calls`) have no `/v1`; tools, agents and WebSocket sessions do. `/v1/agents/webhooks` 404s.
- `inactivity_end_call_secs` above 240 → 400 "Too big".
- A `required` dynamic-variable parameter → tool creation rejected.
- Trusting a "created" response without the `GET` readback: attach steps fail silently.
- Ending the call abruptly, without a goodbye, or before the callee is done.
- Testing against the user's real phone "just once to check."
- Going silent while a slow tool runs: the caller assumes the call died, and an agent that resumes without the pending result loses the point of the consult.
- When a call errors or misbehaves (dropped audio, an abrupt end, a failed tool), gather the evidence first: the agent call id, the webhook event log (`state/events.jsonl`), and the stored transcript. Then ask the user whether to report it to Cartesia support. Don't invent a cause or a workaround before the logs are in hand; Cartesia wants the call log, not a bug report from memory.

## Maintaining this skill

Several agents read and edit this skill. Keep each fact in one place:

- **This file**: the general, reusable pattern. A rule belongs here once it holds beyond one deployment.
- **`references/usetemi.md`**: how usetemi runs it (hosting, transcription of record, support contacts, our call shapes). Load it when working on usetemi's callers.
- **`learnings/YYYY-MM-DD-<slug>.md`**: dated evidence (an interview, a build, an incident), one file per event, not rewritten afterward. When a learning becomes a rule, state the rule here and link the learning as its source.
- **`server/`**: anything an agent could silently get wrong belongs in code or a check there, not only in prose.
