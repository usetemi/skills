"""Example webhook tools: a slow advisor behind start/fetch.

These come on top of the standard take_note, web_search and ask_advisor
tools, which callserver.py serves for every deployment (standard_tools.py).
ask_advisor answers in seconds; this pair is for a consult too slow for one
tool call.

callserver.py serves each entry of TOOLS at POST /tools/<name>. A handler gets
the tool's JSON body and returns the plain text the voice agent hears. It must
answer in about a second, so the slow model runs in BackgroundJobs.
"""

import pathlib

from callserver import BackgroundJobs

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
