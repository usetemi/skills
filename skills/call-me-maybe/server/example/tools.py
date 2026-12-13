"""Example webhook tools: a slow advisor behind start/fetch.

callserver.py serves each entry of TOOLS at POST /tools/<name>. A handler gets
the tool's JSON body and returns the plain text the voice agent hears. It must
answer in about a second, so the slow model runs in BackgroundJobs.
"""

import json
import pathlib
import urllib.request

from callserver import BackgroundJobs, conversation, read_secret

HERE = pathlib.Path(__file__).resolve().parent


def advise(notes: str) -> str:
    """Call your slow, stronger model here and return a short plain-text note."""
    raise NotImplementedError("plug in the advisor model for this deployment")


JOBS = BackgroundJobs(HERE / "state", advise)


def start_advisor(body: dict) -> str:
    notes = str(body.get("session_notes") or "")
    if not notes:
        return "No notes supplied; advisor not started."
    if not JOBS.start(str(body.get("conversation_id") or "unknown"), notes[:12000]):
        return "Advisor already started for this call."
    return "Advisor is thinking in the background. Keep the conversation going."


def fetch_updates(body: dict) -> str:
    job = JOBS.status(str(body.get("conversation_id") or "unknown"))
    if job["status"] == "done" and job.get("result"):
        return "Advisor note (do not read aloud):\n" + job["result"][:1500]
    if job["status"] == "running":
        return "Advisor still thinking. Say a short filler and check again in a few seconds."
    return "No advisor note for this call. Proceed without it."


TOOLS = {"start_advisor": start_advisor, "fetch_updates": fetch_updates}


def on_call_end(record: dict) -> None:
    """Wake the agent that placed the call by firing a Claude Code routine.

    Needs `wake_url.txt` (the routine's fire URL) and `wake_token.txt` (its
    token, mode 0600) in the deployment directory; does nothing without them.
    The routine's session gets the conversation as its first message.
    """
    url_file, token_file = HERE / "wake_url.txt", HERE / "wake_token.txt"
    if not (url_file.exists() and token_file.exists()):
        return
    event = record["event"]
    lines = "\n".join(json.dumps(line, ensure_ascii=False) for line in conversation(event))
    text = f"Call ended. call_id={event.get('call_id')}\n{lines}"[:60000]
    req = urllib.request.Request(
        url_file.read_text().strip(),
        data=json.dumps({"text": text}).encode(),
        headers={
            "Authorization": f"Bearer {read_secret(token_file)}",
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        r.read()
