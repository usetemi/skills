---
name: call-me-maybe
description: Build a reusable voice layer for AI agents on Cartesia Managed Agents: give an agent you normally type to (a personal assistant, a coworker agent, a coding agent) the ability to call the user by phone, hold a live spoken conversation, and hand back a transcript. Agent + webhook server + optional mid-call tools, with a fenced end-call configuration (the agent may hang up only after an anything-else check) and a WebSocket simulated caller for testing without dialing anyone. Continually a prototype. Use when the user wants to talk to an AI agent by phone instead of typing, wants an agent that calls them to coach, interview, remind, teach, or check in, or asks to build, debug, or extend a Cartesia voice agent or its call webhooks.
---

# call-me-maybe: a voice layer for calling AI agents

## Status: continually a prototype

This skill is a living prototype, not a finished platform. It documents the pattern exactly as proven in real calls (2026-11-10/11) and keeps changing as the voice layer gets reused for more agents. Treat every detail as the current best-known version: when something fails, verify the path against the live API before improvising, and fold what you learn back into this file.

## What this is

The point is a **reusable voice layer for AI agents**: an agent you normally type to (a personal assistant like Muse, a coworker agent, even a coding agent like Claude Code) becomes someone you can talk to on the phone. The agent calls you, you have a real conversation out loud, and a transcript comes back. Talking instead of typing is the product; Cartesia is today's implementation of the layer.

A Cartesia **Managed Agent** does the talking: it places an outbound call from a Cartesia phone number, runs the conversation in real time (native turn detection, streaming TTS), and emits events to a webhook server you control. Your server stores the transcript and can expose **webhook tools** the agent calls mid-conversation (fetch data, start a background job, look something up).

Two proven shapes:

- **One-off tutor / companion** — agent with instructions only, no tools. Fastest path from idea to ringing phone.
- **Coached session with a slow advisor** — the agent interviews; a second, stronger model reviews notes asynchronously behind two tools (`start_advisor` fires it and returns immediately, `fetch_updates` delivers its note later). The call never blocks on the slow model.

## Architecture

```
                ┌──────────────────── Cartesia cloud ────────────────────┐
                │  Managed Agent (prompt/config frozen at call start)    │
                │  model + voice + instructions + system tools           │
                └──────┬──────────────────────┬──────────────────┬───────┘
              phone audio               event webhook        webhook tools
                       │                      │                  │
                 the callee          your server (host)    your server (host)
                                     transcripts, logs     per-call state,
                                                           background jobs
```

- Per-call context goes in as **dynamic variables** at call setup. There is **no live prompt steering** mid-call: a call stays on the config it started with. Steer through tools (the agent polls a fetch tool) or pre-authorize a knowledge source in the prompt.
- The host in the reference implementation is a Fly Sprite running a stdlib-only Python server with JSON state files on disk. Any always-on host with a public HTTPS URL works.

## Access

- All API calls go through the Sprites gateway connection for Cartesia (a `custom_api` connection whose display name is `cartesia`): GET `https://api.sprites.dev/v1/gateway/list` from inside a sprite labeled `conn:cartesia`, match the connection, use its `gateway_base_url` as the API base. Gateway calls must run **inside a labeled sprite**; the org token cannot call gateway endpoints from outside.
- Send header `Cartesia-Version: 2026-08-14` on every API call.
- Secrets (webhook secret, tool bearer token) live in mode-0600 files next to the server, never in code, prompts, or git.

## Build order

Do the preparatory work in this order; each step's output feeds the next.

### 1. Webhook server

Endpoints the reference server implements:

- `POST /cartesia-webhook` — call events. Verify the `X-Webhook-Secret` header against your stored secret. On `call_completed` / `call_failed`, store the transcript keyed by the agent call id. Log every event as one JSON line.
- `POST /tools/<name>` — one endpoint per webhook tool (step 2). Verify `Authorization: Bearer <tool token>`.
- `GET /health`, `/status`, `/transcript` — operator reads, protected by the webhook secret.

Keep the server dependency-free (stdlib only) unless you have a reason; state as JSON files is enough at this scale.

### 2. Webhook (Cartesia side) and tools

- Create the event webhook: `POST /agents/webhooks` with `{display_name, url: <server>/cartesia-webhook, secret}`. **The path is `/agents/webhooks`, not `/v1/agents/webhooks`** — the `/v1` form 404s.
- Create each tool: `POST /v1/agents/tools` with `type: "webhook"`, an `api_schema` pointing at your server endpoint, bearer-secret authentication, `execution_mode: "immediate"`, `pre_tool_speech: "off"`, and a `response_timeout_secs` around 20.
- Key per-call state by the `system__conversation_id` dynamic variable: declare a `conversation_id` string property with `"dynamic_variable": "system__conversation_id"` in the tool's request schema and have the server key its state files by it.
- **Dynamic-variable parameters cannot be `required`** — the API rejects the tool if they are. Put them in `properties`, leave them out of `required`.
- Long work never runs inside a tool call. The tool acknowledges in under a second and the work runs in a background thread; a second fetch tool returns the result when ready (or a "still thinking / proceed without it" message). Retry transport errors up to 3 times — a single gateway stall otherwise silently loses the result.
- **Silence during a slow tool call reads as a hang.** If a fetch can take more than a few seconds (an advisor consult can take ~20), don't leave the caller in silence: use `pre_tool_speech` or prompt the agent to say a short filler when it starts waiting, and to check in every ~5 seconds ("still thinking, give me a few more seconds") until the result lands. Callers start saying "hello?" after ~10 seconds of silence, and the agent must never let that check-in read as a cue to abandon the pending result and resume without it. (Cartesia product interview, 2026-11-17.)

### 3. Agent

`POST /v1/agents` with `{name, config}`. The config that works:

- `instructions` — the full behavioral prompt (see "Writing instructions" below).
- `initial_message` — the agent speaks first; write the actual greeting.
- `model: {id: "claude-sonnet-5"}`, `language: {primary: "en"}`, `timezone` set to the callee's.
- `audio.input.keyterms` — names and jargon the recognizer should expect (people, product names, domain terms). This measurably helps transcription.
- `audio.output.voice_id` — pick once, reuse across agents for a consistent persona.
- `speculative_generation: true`, `prompt_optimization: false` (you wrote the prompt; don't let the platform rewrite it).
- `turn.inactivity_end_call_secs` — **must be ≤ 240**; the API rejects higher values. `inactivity_check_in_secs: null` (no robotic "are you still there?").
- `system_tools`:
  - `send_dtmf: null`, `transfer_to_number: null` — disabled.
  - `end_call` — enabled, but fenced. The agent may end the call only at wrap-up, and only after asking the callee whether there is anything else and hearing that there is not (or hearing a goodbye). If the callee names one more thing, handle it and ask again. Then say a clear goodbye first and only then end, so the callee always knows the call is ending. No abrupt hangups: never end mid-thought, never end unilaterally, never disconnect without the goodbye. An agent that hangs up on its own timing will eventually hang up on the user mid-thought.
  - `skip_turn` — enabled, with a description telling the agent to stay silent when the caller's turn is clearly unfinished (trailing off, thinking aloud). `wait_timeout_secs: 120`.
  - `voicemail_detection` — enabled, usable only before any live human has spoken, `pre_tool_speech: "off"`, with a message of **at most ~15 seconds** of speech: who is calling and what about, nothing more.
- Attach `tools: [{id: ...}]` and `event_webhook_id` from step 2.
- **Verify by readback**: `GET /v1/agents/{id}` and confirm tools, webhook id, and system tool keys are what you sent. If the first create ran before the tools/webhook existed, PATCH the agent with the missing pieces instead of creating a duplicate.

### 4. Place the call

`POST /agents/calls` (note: no `/v1`) with:

```json
{
  "from_number_id": "<Cartesia phone number id>",
  "agent_id": "<agent id>",
  "ringing_timeout_seconds": 60,
  "outbound_calls": [
    {"to_number": "+1...", "dynamic_variables": {"session_date": "Tuesday, November 10, 2026"}}
  ]
}
```

A 200 with an `agent_call_id` per call means the dial is placed, not that the callee answered — the webhook events tell you what actually happened.

### 5. After the call

Read the stored transcript from your server. Terminal WebSocket test sessions (below) arrive as `call_failed` / `client_disconnected` — expected, not an error.

For the transcript of record, transcribe the call audio with AssemblyAI the way usetemi transcribes phone calls: one pass, STT-3.7 with Medical Mode (`domain: "medical-v1"`), speaker labels on, the medical keyterms glossary loaded. No second general pass and no advisor adjudication pass; the single medical pass is the transcript.

## Testing without calling anyone

Never test by dialing the user. Use a **simulated caller over Cartesia WebSocket**:

1. Generate the synthetic caller's lines as audio with Cartesia TTS ahead of time.
2. Create a call-bound WebSocket session through the API and connect — the WS URL needs `&cartesia_version=2026-08-14` appended or the handshake 400s.
3. Stream the lines, record every agent turn and tool call, assert on the transcript: did the right tools fire, in the right order, with faithful parameters?
4. Run the WS client from a **normal host, not from inside a sprite**: the sprite network path kills long-lived WebSockets after ~1–2 minutes (verified against an echo server). The prep step that mints the session token can still run inside the sprite; the token is single-use and the client has a few minutes to connect.

There is **no tool-test API** (`/v1/agents/tools/{id}/test` 404s in every shape tried). The simulated caller is the test path; don't burn time rediscovering this.

## Writing instructions for a voice agent

- Write for the ear: short spoken sentences, no lists, no formatting, nothing that only makes sense on a screen.
- **One to two sentences per turn, with human disfluencies** (ums, hmms) where they fit. Sonic adheres well to speaking-style instructions, and this is the single biggest naturalness lever. A verbose self-introduction ("I'm an assistant calling on behalf of...") is the top hangup cause on outbound calls to busy people. (Cartesia product interview, 2026-11-17.)
- **Outbound task calls: the first 30 seconds decide.** One objective, stated immediately; outside IVR navigation and hold time, the conversation itself should run about 60 seconds. No upfront AI disclosure is required; if the callee asks whether the agent is an AI, it answers yes honestly.
- **Hard vocabulary goes in dictionaries, not hopes.** Drug names and other hard-to-say words belong in a Cartesia pronunciation dictionary (phoneme entries; Cartesia's pronunciation guide plus a coding agent produces them), and hard-to-hear words belong in `audio.input.keyterms` so the ASR (Ink) primes for them.
- State the conversation norms explicitly: don't repeat back what the caller said, don't summarize unless asked, answer the question asked then stop and let them steer, offer one follow-up direction at a time.
- Give the agent its knowledge in the prompt for a one-off agent (a few thousand words is fine); for anything that changes, prefer a fetch tool over prompt stuffing.
- Tell it what to do at the edges: unsure → say so and reason aloud; wrapping up → ask whether there is anything else, and only when the callee says no (or says goodbye) say a clear, warm goodbye and then end the call, so the ending is obvious and never abrupt; silence → wait (skip_turn), don't narrate.

## Pitfalls (each one cost real time once)

- `POST /v1/agents/webhooks` 404s; the correct path is `/agents/webhooks`. Calls are `/agents/calls`, also without `/v1`. Tools and agents themselves are `/v1/...`. Mixed versioning is real; copy paths from this skill, not from intuition.
- `inactivity_end_call_secs` above 240 → 400 "Too big".
- A `required` dynamic-variable parameter → tool creation rejected.
- Reading a GitHub-style "created" response as success without the `GET` readback — attach steps fail silently; read back every time.
- Voicemail messages that explain the whole product: if the call lands on voicemail you get one short message, ~15 seconds. Anything longer gets cut off and sounds broken.
- Ending the call without the anything-else check, or ending it abruptly. `end_call` is allowed, but only at wrap-up, only after the agent asks whether there is anything else and the callee confirms there is not, and only after a clear goodbye so the callee knows the call is ending. State the fence in the instructions; an unfenced agent will eventually hang up mid-thought.
- Testing against the user's real phone "just once to check." The simulated caller exists precisely so this never happens during development.
- Going silent while a slow tool runs (see step 2): the caller assumes the call died, and an agent that "resumes" without the pending result loses the whole point of the consult.
- When a call errors or misbehaves (dropped audio, an abrupt end, a failed tool), gather the evidence first: the agent call id, the webhook event log, and the stored transcript. Then ask the user whether to submit a report to Cartesia support, cc'ing Samith Venkatesh. Do not invent a cause or a workaround before the logs are in hand.

## Learnings from the Cartesia product interview (2026-11-17)

From a user-interview call with Samith Venkatesh, Product Lead for Voice Agents at Cartesia. Full notes: the caller's workspace, `cartesia-samith-2026-11-17/LEARNINGS.md`.

- The pattern above matches how Cartesia's own team uses the product, including the inverse direction: an agent that *places* outbound task calls (scheduling, checking) on the user's behalf, not only agents the user talks to.
- The pharmacy pickup-check shape is standard among Cartesia's pharmacy customers: per-call facts (patient name, medication) injected as dynamic variables, data via knowledge bases and webhook/client-side tools, and a gate sequence (identify, state the request, then answer name/DOB, then medication). The failure mode to design against is the opening: verbose or unnatural openings get hung up on before any gate is reached.
- Inbound is the same machinery with the direction flipped: assign a number and the user can call in to the agent. Worth offering when "you call me" scheduling is the friction.
- Cartesia believes caller speech interrupting a tool call is largely solved on their side; if it recurs, they want the call log, not a bug report from memory.

## Reference implementation

Built 2026-11-10/11, two production callers on this exact pattern:

- Storyworthy coach — nightly call that interviews the user about their day and shapes a one-minute story; the advisor variant (Fable behind `start_advisor` / `fetch_updates` webhook tools), webhook transcripts stored per call.
- Cold-drip tutor — one-off, instructions-only agent built and called within the hour to teach the user about the coffee brewer in front of them.

Host layout (per caller): `server.py` (webhook + tools + operator reads), `build_agent.py`, `place_call.py`, `instructions.txt`, `secret.txt` / `tool_token.txt` (0600, uncommitted), state and transcripts as JSON on the host disk.
