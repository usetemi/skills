#!/usr/bin/env python3
"""Dial ONE real phone with a deployment's agent.

    python3 place_call.py --deployment DIR --from-number-id ap_... \
        --to +15551234567 [--var key=value ...] [--wait SECONDS]

This rings a real person. Never use it to test: drive a simulated caller
over a WebSocket session instead (see ws_session.py). Phone numbers are
arguments, never constants in a deployment, so nothing that dials sits in git.

Prints the API response, which carries the agent call id. Pass that id to
`GET /transcript?call_id=<id>` on the deployment's callserver.py once the
call ends. A 2xx means the dial was placed, not that anyone answered.

With `--wait`, it then polls the deployment's own callserver.py (on this
host) until the call ends and prints the conversation as JSON lines, one turn
each: `{"role", "text"}` or `{"role", "tool", "arguments"}`, then
`{"end_reason"}`. That lets the agent that placed the call process it as soon
as it ends without a second step. Exits 2 if the call has not ended in time.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import time
import urllib.error
import urllib.request

import cartesia
from callserver import read_secret


def parse_vars(pairs: list[str]) -> dict:
    out = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise SystemExit(f"--var expects key=value, got {pair!r}")
        out[key] = value
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--deployment", type=pathlib.Path, required=True)
    parser.add_argument("--from-number-id", required=True, help="Cartesia phone number id")
    parser.add_argument("--to", required=True, help="E.164 number to dial")
    parser.add_argument("--var", action="append", default=[], help="dynamic variable key=value")
    parser.add_argument("--ringing-timeout", type=int, default=60)
    parser.add_argument("--wait", type=int, default=0, help="seconds to wait for the call to end")
    parser.add_argument(
        "--server", default="http://127.0.0.1:8080", help="this deployment's server"
    )
    args = parser.parse_args()

    results = json.loads((args.deployment / "build_results.json").read_text())
    response = cartesia.place_calls(
        results["agent_id"],
        args.from_number_id,
        [{"to_number": args.to, "dynamic_variables": parse_vars(args.var)}],
        args.ringing_timeout,
    )
    print(json.dumps(response, indent=2))
    if args.wait:
        call_id = response["calls"][0]["agent_call_id"]
        record = wait_for_transcript(args.deployment, args.server, call_id, args.wait)
        if record is None:
            raise SystemExit(2)
        for line in conversation(record["event"]):
            print(json.dumps(line, ensure_ascii=False))


def wait_for_transcript(deployment: pathlib.Path, server: str, call_id: str, secs: int):
    """Poll GET /transcript until the call's terminal event arrives, or give up."""
    secret = read_secret(deployment / "secret.txt")
    url = f"{server.rstrip('/')}/transcript?call_id={call_id}"
    deadline = time.monotonic() + secs
    while time.monotonic() < deadline:
        req = urllib.request.Request(url, headers={"X-Webhook-Secret": secret})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
        except urllib.error.URLError:
            pass
        time.sleep(5)
    return None


def conversation(event: dict) -> list[dict]:
    """Turns and tool calls from a terminal event, without timing metrics."""
    lines = []
    for turn in event.get("body") or []:
        role = turn.get("role")
        if role == "system":
            continue
        if turn.get("text"):
            lines.append({"role": role, "text": turn["text"]})
        for call in turn.get("tool_calls") or []:
            lines.append(
                {"role": role, "tool": call.get("name"), "arguments": call.get("arguments")}
            )
    end_reason = event.get("end_reason") or (event.get("call") or {}).get("end_reason")
    return lines + [{"end_reason": end_reason}]


if __name__ == "__main__":
    main()
