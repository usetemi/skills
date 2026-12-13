#!/usr/bin/env python3
"""Mint a WebSocket session for a simulated caller (no phone is dialed).

    python3 ws_session.py --deployment DIR [--var key=value ...]

Prints {"call_id", "url", "token", "expires_at"}, with `url` already carrying
the version parameter the handshake needs. The token is single-use and
expires within minutes, so hand it straight to the WebSocket client.

Run this wherever the Cartesia API base is reachable (inside the labeled
sprite when using the Sprites gateway), but run the WebSocket client itself
from a normal host: the sprite network path drops long-lived WebSockets after
one to two minutes. The session runs the real agent with its real tools, and
its terminal event reaches callserver.py like a phone call's.
"""

from __future__ import annotations

import argparse
import json
import pathlib

import cartesia
from place_call import parse_vars


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--deployment", type=pathlib.Path, required=True)
    parser.add_argument("--var", action="append", default=[], help="dynamic variable key=value")
    args = parser.parse_args()

    results = json.loads((args.deployment / "build_results.json").read_text())
    session = cartesia.create_websocket_session(results["agent_id"], parse_vars(args.var))
    session["url"] = cartesia.websocket_url(session)
    print(json.dumps(session))


if __name__ == "__main__":
    main()
