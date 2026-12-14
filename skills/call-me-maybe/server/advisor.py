"""One short answer from Claude Opus for a voice agent that is mid-call.

The calling agent runs on a fast voice model. `ask_advisor` lets it hand a
judgment question to Opus and speak the answer, so this module is tuned for
the wait the caller hears, which is roughly time to first token plus output
tokens divided by output speed:

- Output tokens are the main lever. Opus 5.5 always thinks, and thinking
  counts as output, so `effort` is set to "low" and the system prompt asks for
  two spoken sentences. `MAX_TOKENS` only stops a runaway reply.
- Fast mode (`speed: "fast"`) raises output speed. It has its own rate limit,
  so a 429 retries once at standard speed.
- Input is capped, because a long prompt delays the first token.

The API base comes from `ANTHROPIC_API_BASE` (a base that injects the API key)
or the Sprites gateway in a sprite labeled `conn:anthropic`. This module never
handles a key.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

import gateway

MODEL = "claude-opus-5-5"
API_VERSION = "2026-10-21"
MAX_TOKENS = 2048
TIMEOUT_SECS = 15
MAX_QUESTION_CHARS = 1000
MAX_CONTEXT_CHARS = 3000

SYSTEM = (
    "You advise a voice agent that is on a live phone call. It asks you when "
    "it needs judgment or careful reasoning. Reply with what it should tell "
    "the caller in at most two short spoken sentences, answer first. Use plain "
    "words a listener can follow: no lists, markdown, links, or long numbers. "
    "If a good answer depends on a fact you don't have, say which one to ask "
    "the caller for. You can't look anything up."
)


class AdvisorError(Exception):
    """No usable answer: the request failed, was refused or came back empty."""


def _post(body: dict) -> dict:
    base = gateway.base_url("ANTHROPIC_API_BASE", gateway.upstream("api.anthropic.com"))
    req = urllib.request.Request(
        base + "/v1/messages",
        data=json.dumps(body).encode(),
        headers={"content-type": "application/json", "anthropic-version": API_VERSION},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_SECS) as r:
        return json.load(r)


def request_body(question: str, context: str = "") -> dict:
    prompt = f"Question: {question[:MAX_QUESTION_CHARS]}"
    if context:
        prompt = f"Context from the call: {context[:MAX_CONTEXT_CHARS]}\n\n{prompt}"
    return {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "speed": "fast",
        "output_config": {"effort": "low"},
        "system": SYSTEM,
        "messages": [{"role": "user", "content": prompt}],
    }


def ask(question: str, context: str = "", send=_post) -> str:
    """Opus's answer as plain text. Raises AdvisorError when there is none."""
    body = request_body(question, context)
    try:
        result = send(body)
    except urllib.error.HTTPError as e:
        if e.code != 429:
            raise AdvisorError(f"HTTP {e.code}") from e
        del body["speed"]  # fast mode's own rate limit; standard speed still works
        result = send(body)
    if result.get("stop_reason") == "refusal":
        raise AdvisorError("refused")
    text = " ".join(
        block["text"].strip()
        for block in result.get("content") or []
        if block.get("type") == "text" and block.get("text", "").strip()
    )
    if not text:
        raise AdvisorError(f"no text (stop_reason {result.get('stop_reason')})")
    return text
