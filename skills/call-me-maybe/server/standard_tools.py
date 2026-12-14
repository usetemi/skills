"""Tools every calling agent gets: take_note and web_search.

`build_agent.py` registers SPECS on every agent ahead of the deployment's own
`tools.json`, and `callserver.py` serves `handlers()` ahead of its `tools.py`.
A deployment cannot drop or redefine them: a caller that can't write down
what it's asked, or look something up, fails the person it called.

Cartesia has no built-in web search or note-taking (its system tools are
end_call, skip_turn, voicemail_detection, send_dtmf, transfer_to_number and
say_verbatim), so both are webhook tools served here.

- `take_note` appends `{ts, conversation_id, note}` to `state/notes.jsonl`.
  Notes are follow-up work for the agent that placed the call.
- `web_search` asks Exa's `/answer` endpoint (about 1.5 s) and returns a short
  answer for the ear. The Exa base comes from `EXA_API_BASE` (a base that
  injects Exa auth) or the Sprites gateway in a sprite labeled `conn:exa`.
  Without either, the tool tells the agent search is unavailable.
"""

from __future__ import annotations

import json
import pathlib
import re
import threading
import time
import urllib.request

import gateway

SPECS = [
    {
        "name": "take_note",
        "description": (
            "Writes down something the caller wants remembered or followed up "
            "after the call: a task, a request, a decision, a fact. Use their "
            "own words. Then confirm it back in one short sentence."
        ),
        "properties": {
            "note": {"type": "string", "description": "The note, in the caller's own words."}
        },
        "required": ["note"],
    },
    {
        "name": "web_search",
        "description": (
            "Looks something up on the web and returns a short answer with its "
            "sources. Use it whenever the caller asks about anything current or "
            "factual you aren't sure of: news, prices, hours, weather, people, "
            "places. Say you're looking it up first. Give the answer in a sentence "
            "or two; never read sources or links aloud. If you didn't catch a "
            "name clearly, ask them to repeat or spell it before you search."
        ),
        "properties": {
            "query": {
                "type": "string",
                "description": (
                    "A complete question in the caller's own words. Keep names, "
                    "codes and numbers exactly as they said them; don't swap in "
                    "a different name you think they meant."
                ),
            }
        },
        "required": ["query"],
        # Let the agent say "let me look that up" while the search runs.
        "pre_tool_speech": "auto",
    },
]

NAMES = frozenset(spec["name"] for spec in SPECS)
MAX_ANSWER_CHARS = 700
_CITATION = re.compile(r"\s*\[\d+\]")


def exa_answer(query: str) -> dict:
    base = gateway.base_url("EXA_API_BASE", gateway.upstream("api.exa.ai"))
    req = urllib.request.Request(
        base + "/answer",
        data=json.dumps({"query": query}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def spoken_answer(result: dict) -> str:
    """Exa's answer without [n] markers, trimmed, with up to 3 source titles."""
    answer = result.get("answer")
    if not isinstance(answer, str):
        answer = json.dumps(answer)
    answer = _CITATION.sub("", answer).strip()[:MAX_ANSWER_CHARS]
    titles = [c.get("title") for c in result.get("citations") or [] if c.get("title")][:3]
    sources = f"\nSources (don't read aloud): {'; '.join(titles)}" if titles else ""
    return answer + sources


def handlers(deployment: pathlib.Path, search=exa_answer) -> dict:
    """The standard tools' handlers for one deployment."""
    notes = deployment / "state" / "notes.jsonl"
    lock = threading.Lock()

    def take_note(body: dict) -> str:
        note = str(body.get("note") or "").strip()
        if not note:
            return "No note given. Ask what they want written down."
        rec = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "conversation_id": body.get("conversation_id"),
            "note": note[:4000],
        }
        with lock:
            notes.parent.mkdir(parents=True, exist_ok=True)
            with notes.open("a") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return "Noted."

    def web_search(body: dict) -> str:
        query = str(body.get("query") or "").strip()
        if not query:
            return "No query given. Ask what to look up."
        try:
            return spoken_answer(search(query[:500]))
        except Exception:  # noqa: BLE001 - the caller hears a fallback, never a stack
            return (
                "Web search isn't working right now. Tell the caller, and offer to "
                "take a note so it gets looked up after the call."
            )

    return {"take_note": take_note, "web_search": web_search}
