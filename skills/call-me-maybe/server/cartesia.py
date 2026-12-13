"""Cartesia Managed Agents API client (stdlib only).

Every Cartesia call in this skill goes through `request()`, which sends the
pinned `Cartesia-Version` header and raises `CartesiaError` on any non-2xx
response, so a failed create can never be mistaken for a success.

The API base comes from, in order:
1. `CARTESIA_API_BASE`: any base URL that injects Cartesia auth for you
   (a proxy or gateway). This module never handles an API key itself.
2. The Sprites gateway: inside a sprite labeled `conn:cartesia`, the
   connection whose provider is `cartesia`, or a `custom_api` connection
   whose display name is `cartesia` (any case). Gateway calls only work from
   inside the labeled sprite; an org token outside it cannot call them.

Path versioning on this API is mixed and was learned by 404s: webhooks and
calls live under `/agents/...`, agents, tools and WebSocket sessions under
`/v1/agents/...`. The helpers below encode each path once; call them rather
than building paths by hand.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

API_VERSION = "2026-08-14"
SPRITES_GATEWAY_LIST = "https://api.sprites.dev/v1/gateway/list"


class CartesiaError(RuntimeError):
    def __init__(self, status: int, body: Any):
        super().__init__(f"Cartesia HTTP {status}: {json.dumps(body)[:800]}")
        self.status = status
        self.body = body


def api_base() -> str:
    explicit = os.environ.get("CARTESIA_API_BASE")
    if explicit:
        return explicit.rstrip("/")
    with urllib.request.urlopen(SPRITES_GATEWAY_LIST, timeout=30) as r:
        gateway = json.load(r)
    for conn in gateway.get("connections", []):
        provider = conn.get("provider")
        name = (conn.get("display_name") or "").lower()
        if provider == "cartesia" or (provider == "custom_api" and name == "cartesia"):
            return conn["gateway_base_url"].rstrip("/")
    raise SystemExit(
        "No Cartesia API base: set CARTESIA_API_BASE, or run inside a sprite labeled conn:cartesia."
    )


def request(method: str, path: str, body: Any = None, timeout: int = 90) -> Any:
    req = urllib.request.Request(
        api_base() + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", "Cartesia-Version": API_VERSION},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = {"raw": raw}
        raise CartesiaError(e.code, parsed) from None
    return json.loads(raw) if raw else {}


def create_webhook(display_name: str, url: str, secret: str) -> dict:
    # Not /v1: /v1/agents/webhooks 404s.
    return request(
        "POST", "/agents/webhooks", {"display_name": display_name, "url": url, "secret": secret}
    )


def create_tool(tool: dict) -> dict:
    return request("POST", "/v1/agents/tools", tool)


def create_agent(name: str, config: dict) -> dict:
    return request("POST", "/v1/agents", {"name": name, "config": config})


def patch_agent(agent_id: str, config: dict, version_description: str) -> dict:
    """Replace the agent's config. A rerun with no change still succeeds.

    The API rejects a version_description when the config is unchanged, so
    that case is retried without one (a no-op that keeps the current version).
    """
    path = f"/v1/agents/{agent_id}"
    try:
        return request(
            "PATCH", path, {"version_description": version_description, "config": config}
        )
    except CartesiaError as e:
        message = e.body.get("message", "") if isinstance(e.body, dict) else ""
        if e.status != 400 or "only allowed when the agent configuration changes" not in message:
            raise
        return request("PATCH", path, {"config": config})


def get_agent(agent_id: str) -> dict:
    return request("GET", f"/v1/agents/{agent_id}")


def place_calls(
    agent_id: str, from_number_id: str, calls: list[dict], ringing_timeout_seconds: int = 60
) -> dict:
    """Dial real phones. A 2xx means the dial was placed, not answered.

    Each entry of `calls` is {"to_number": "+1...", "dynamic_variables": {...}}.
    The response carries one agent call id per call; the webhook events, not
    this response, say what actually happened.
    """
    # Not /v1, like webhooks.
    return request(
        "POST",
        "/agents/calls",
        {
            "from_number_id": from_number_id,
            "agent_id": agent_id,
            "ringing_timeout_seconds": ringing_timeout_seconds,
            "outbound_calls": calls,
        },
    )


def create_websocket_session(agent_id: str, dynamic_variables: dict) -> dict:
    """Mint a single-use WebSocket session for a simulated caller.

    The token expires within minutes. Connect with `websocket_url()`, never
    the raw `url` field: without the version parameter the handshake 400s.
    """
    return request(
        "POST",
        f"/v1/agents/websocket/{agent_id}/sessions",
        {"dynamic_variables": dynamic_variables},
        timeout=60,
    )


def websocket_url(session: dict) -> str:
    url = session["url"]
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}cartesia_version={API_VERSION}"
