"""Find an API base URL for an upstream service (stdlib only).

Shared server code never handles an API key. Each upstream is reached through
a base URL that injects auth for you:
1. An explicit environment variable (a proxy, a gateway, or any base that
   adds the credential), checked first.
2. The Sprites gateway: inside a sprite carrying the connection's label
   (`conn:<name>`), the connection whose upstream host matches. Gateway calls
   only work from inside the labeled sprite.
"""

from __future__ import annotations

import json
import os
import urllib.request
from collections.abc import Callable

SPRITES_GATEWAY_LIST = "https://api.sprites.dev/v1/gateway/list"


class NoBaseURL(RuntimeError):
    """No configured base URL and no matching Sprites gateway connection."""


def base_url(env_var: str, matches: Callable[[dict], bool]) -> str:
    """`env_var` if set, else the first Sprites gateway connection `matches` accepts."""
    explicit = os.environ.get(env_var)
    if explicit:
        return explicit.rstrip("/")
    try:
        with urllib.request.urlopen(SPRITES_GATEWAY_LIST, timeout=30) as r:
            gateway = json.load(r)
    except OSError as e:
        raise NoBaseURL(f"set {env_var}; the Sprites gateway is unreachable ({e})") from None
    for conn in gateway.get("connections", []):
        if matches(conn):
            return conn["gateway_base_url"].rstrip("/")
    raise NoBaseURL(f"set {env_var}, or run inside a sprite labeled for this connection")


def upstream(host: str) -> Callable[[dict], bool]:
    """Match a gateway connection by its upstream host, e.g. `api.exa.ai`."""
    return lambda conn: conn.get("upstream_host") == host
