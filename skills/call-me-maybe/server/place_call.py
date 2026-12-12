#!/usr/bin/env python3
"""Dial ONE real phone with a deployment's agent.

    python3 place_call.py --deployment DIR --from-number-id ap_... \
        --to +15551234567 [--var key=value ...]

This rings a real person. Never use it to test: drive a simulated caller
over a WebSocket session instead (see ws_session.py). Phone numbers are
arguments, never constants in a deployment, so nothing that dials sits in git.

Prints the API response, which carries the agent call id. Pass that id to
`GET /transcript?call_id=<id>` on the deployment's callserver.py once the
call ends. A 2xx means the dial was placed, not that anyone answered.
"""

from __future__ import annotations

import argparse
import json
import pathlib

import cartesia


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
    args = parser.parse_args()

    results = json.loads((args.deployment / "build_results.json").read_text())
    response = cartesia.place_calls(
        results["agent_id"],
        args.from_number_id,
        [{"to_number": args.to, "dynamic_variables": parse_vars(args.var)}],
        args.ringing_timeout,
    )
    print(json.dumps(response, indent=2))


if __name__ == "__main__":
    main()
