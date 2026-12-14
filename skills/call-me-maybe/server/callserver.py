#!/usr/bin/env python3
"""Webhook server for one calling agent (stdlib only).

Run one server per agent that places calls. Agents never share a server,
a deployment directory, or its secrets.

    python3 callserver.py --deployment DIR [--port 8080]

Deployment directory (everything a deployment owns lives here):
- `secret.txt`       webhook + operator secret. Mode 0600, never committed.
- `tool_token.txt`   bearer token for webhook tools. Mode 0600, never committed.
- `tools.py`         optional. Defines `TOOLS = {name: handler}` for tools
                     beyond the standard `take_note`, `web_search` and
                     `ask_advisor` (standard_tools.py), which every server
                     serves; each handler takes the tool's JSON body (a dict)
                     and returns the plain text the voice agent hears. It is served at
                     `POST /tools/<name>`. Handlers must answer in about a
                     second: run slow work with `BackgroundJobs`.
                     May also define `on_call_end(record)`: called once per
                     call, on a background thread, right after the call's
                     terminal event is stored. `record` is what
                     `GET /transcript` returns. Use it to hand the call to
                     the agent that placed it (wake it, queue it, notify).
- `state/`           written by this server: `events.jsonl`, `calls.json`,
                     `transcripts/<call_id>.json`, `notes.jsonl`, `jobs/`.

Endpoints:
- `GET  /health`                    "ok", no auth.
- `POST /cartesia-webhook`          Cartesia call events, `X-Webhook-Secret`.
- `POST /tools/<name>`              webhook tools, `Authorization: Bearer`.
- `GET  /status`                    calls seen so far, `X-Webhook-Secret`.
- `GET  /transcript?call_id=<id>`   one call's terminal event, `X-Webhook-Secret`.

Transcript contract for the agent that asked for the call: `place_call.py`
prints the agent call id. Poll `GET /transcript?call_id=<id>`: it answers 404
until the call ends, then 200 with `{"received_at", "event"}`, where `event`
is Cartesia's terminal `call_completed` or `call_failed` payload. A simulated
WebSocket session also ends as `call_failed` / `client_disconnected`; that is
expected, not an error. Without `call_id` the newest terminal call is
returned.

Logs are JSON lines on stdout carrying metadata only, never transcript text.
"""

from __future__ import annotations

import argparse
import hmac
import importlib.util
import json
import os
import pathlib
import stat
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import standard_tools

ToolHandler = Callable[[dict], str]
SEEN_LIMIT = 1000


def log(event: str, **fields) -> None:
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "event": event, **fields}
    print(json.dumps(rec), flush=True)


def _atomic_write(path: pathlib.Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def _load_json(path: pathlib.Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def read_secret(path: pathlib.Path) -> str:
    """Read a secret file, refusing one that others can read."""
    if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise SystemExit(f"{path} must be mode 0600")
    value = path.read_text().strip()
    if not value:
        raise SystemExit(f"{path} is empty")
    return value


class BackgroundJobs:
    """Slow work behind two tools: one starts it, one fetches the result.

    The voice call must never block on a slow model. `start()` returns at once
    and runs `worker(payload)` in a thread; `status()` reports it later. One job
    per conversation id: a second `start()` for the same id is a no-op.
    Transport errors get up to `attempts` tries, because a single gateway stall
    otherwise silently loses the result.
    """

    def __init__(
        self,
        state_dir: pathlib.Path,
        worker: Callable[[str], str],
        attempts: int = 3,
        retry_delay_secs: float = 5,
    ):
        self.dir = state_dir / "jobs"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.worker = worker
        self.attempts = attempts
        self.retry_delay_secs = retry_delay_secs
        self.lock = threading.Lock()

    def _path(self, conversation_id: str) -> pathlib.Path:
        safe = "".join(c for c in conversation_id if c.isalnum() or c in "-_")[:80]
        return self.dir / f"{safe or 'unknown'}.json"

    def start(self, conversation_id: str, payload: str) -> bool:
        path = self._path(conversation_id)
        with self.lock:
            if _load_json(path, {}).get("status") in ("running", "done"):
                return False
            _atomic_write(path, json.dumps({"status": "running"}))
        threading.Thread(target=self._run, args=(path, payload), daemon=True).start()
        log("job_started", conversation_id=conversation_id)
        return True

    def status(self, conversation_id: str) -> dict:
        """{"status": "running" | "done" | "error" | "none", "result"?: str}"""
        return _load_json(self._path(conversation_id), {"status": "none"})

    def _run(self, path: pathlib.Path, payload: str) -> None:
        started = time.time()
        rec = {"status": "error"}
        for attempt in range(1, self.attempts + 1):
            try:
                rec = {"status": "done", "result": self.worker(payload)}
                break
            except Exception as e:  # noqa: BLE001 - any failure is retried, then reported
                rec = {"status": "error", "error": type(e).__name__}
                log("job_attempt_failed", job=path.stem, attempt=attempt, error=type(e).__name__)
                if attempt < self.attempts:
                    time.sleep(self.retry_delay_secs)
        rec["secs"] = round(time.time() - started, 1)
        with self.lock:
            _atomic_write(path, json.dumps(rec, indent=2))
        log("job_finished", job=path.stem, status=rec["status"], secs=rec["secs"])


CallEndHook = Callable[[dict], None]


def load_tools(deployment: pathlib.Path) -> tuple[dict[str, ToolHandler], CallEndHook | None]:
    """Return the standard tools plus the deployment's own, and its optional `on_call_end`."""
    tools = standard_tools.handlers(deployment)
    path = deployment / "tools.py"
    if not path.exists():
        return tools, None
    spec = importlib.util.spec_from_file_location("deployment_tools", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    own = dict(getattr(module, "TOOLS", {}))
    clash = sorted(standard_tools.NAMES & own.keys())
    if clash:
        raise SystemExit(f"tools.py redefines standard tools: {', '.join(clash)}")
    return {**tools, **own}, getattr(module, "on_call_end", None)


def run_call_end_hook(hook: CallEndHook, record: dict) -> None:
    """Run `on_call_end` off the request thread; a failing hook is only logged."""

    def target() -> None:
        call_id = record["event"].get("call_id")
        try:
            hook(record)
            log("call_end_hook_done", call_id=call_id)
        except Exception as e:  # noqa: BLE001 - the hook is deployment code
            log("call_end_hook_failed", call_id=call_id, error=type(e).__name__)

    threading.Thread(target=target, daemon=True).start()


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


class CallStore:
    """Call events and transcripts on disk, keyed by Cartesia's call id."""

    def __init__(self, state_dir: pathlib.Path):
        self.dir = state_dir
        self.transcripts = state_dir / "transcripts"
        self.transcripts.mkdir(parents=True, exist_ok=True)
        self.events = state_dir / "events.jsonl"
        self.calls = state_dir / "calls.json"
        self.seen = state_dir / "seen_ids.json"
        self.lock = threading.Lock()

    def record(self, event: dict) -> tuple[bool, dict | None]:
        """Store one webhook event.

        Returns (fresh, terminal record). fresh is False for a redelivered
        duplicate; the terminal record is set only for a fresh call-ending event.
        """
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        rec = {"received_at": now, "event": event}
        with self.lock:
            request_id = event.get("webhook_request_id")
            if request_id:
                seen = _load_json(self.seen, [])
                if request_id in seen:
                    return False, None
                _atomic_write(self.seen, json.dumps((seen + [request_id])[-SEEN_LIMIT:]))
            with self.events.open("a") as f:
                f.write(json.dumps(rec) + "\n")
            etype = event.get("type")
            call = event.get("call") or {}
            # Kept from the reference server: some terminal events carry a list
            # `body` and an `end_reason` rather than a terminal `type`.
            terminal = etype in ("call_completed", "call_failed") or (
                isinstance(event.get("body"), list) and bool(call.get("end_reason"))
            )
            log("webhook_event", type=etype, terminal=terminal)
            if not terminal:
                return True, None
            call_id = str(event.get("call_id") or call.get("id") or "unknown")
            safe = "".join(c for c in call_id if c.isalnum() or c in "-_")[:80] or "unknown"
            _atomic_write(self.transcripts / f"{safe}.json", json.dumps(rec, indent=2))
            calls = _load_json(self.calls, {})
            calls[safe] = {"type": etype, "end_reason": call.get("end_reason"), "received_at": now}
            _atomic_write(self.calls, json.dumps(calls, indent=2))
        return True, rec

    def transcript(self, call_id: str | None) -> str | None:
        calls = _load_json(self.calls, {})
        if not call_id:
            if not calls:
                return None
            call_id = max(calls.items(), key=lambda kv: kv[1].get("received_at", ""))[0]
        safe = "".join(c for c in call_id if c.isalnum() or c in "-_")[:80]
        path = self.transcripts / f"{safe}.json"
        return path.read_text() if safe and path.exists() else None

    def status(self) -> dict:
        return {"calls": _load_json(self.calls, {})}


def make_server(deployment: pathlib.Path, port: int, host: str = "0.0.0.0") -> ThreadingHTTPServer:
    secret = read_secret(deployment / "secret.txt").encode()
    tool_token = read_secret(deployment / "tool_token.txt").encode()
    store = CallStore(deployment / "state")
    tools, on_call_end = load_tools(deployment)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send(self, code: int, payload, ctype: str = "application/json") -> None:
            body = payload.encode() if isinstance(payload, str) else json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _secret_ok(self) -> bool:
            got = self.headers.get("X-Webhook-Secret", "").encode("utf-8", "replace")
            return hmac.compare_digest(got, secret)

        def _tool_ok(self) -> bool:
            auth = self.headers.get("Authorization", "")
            got = auth[7:] if auth.startswith("Bearer ") else ""
            return hmac.compare_digest(got.encode("utf-8", "replace"), tool_token)

        def _read_json(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8", "replace"))
            except ValueError:
                return None
            return body if isinstance(body, dict) else None

        def do_GET(self):
            url = urlparse(self.path)
            if url.path == "/health":
                return self._send(200, "ok", "text/plain")
            if not self._secret_ok():
                return self._send(403, {"error": "bad secret"})
            if url.path == "/status":
                return self._send(200, store.status())
            if url.path == "/transcript":
                call_id = (parse_qs(url.query).get("call_id") or [None])[0]
                text = store.transcript(call_id)
                if text is None:
                    return self._send(404, {"error": "no transcript yet"})
                return self._send(200, text)
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            path = urlparse(self.path).path
            if path == "/cartesia-webhook":
                if not self._secret_ok():
                    return self._send(403, {"error": "bad secret"})
                event = self._read_json()
                if event is None:
                    return self._send(400, {"error": "bad body"})
                fresh, ended = store.record(event)
                if ended and on_call_end:
                    run_call_end_hook(on_call_end, ended)
                return self._send(200, {"ok": True, "duplicate": not fresh})
            if path.startswith("/tools/"):
                handler = tools.get(path[len("/tools/") :])
                if handler is None:
                    return self._send(404, {"error": "no such tool"})
                if not self._tool_ok():
                    return self._send(403, {"error": "bad tool token"})
                body = self._read_json()
                if body is None:
                    return self._send(400, {"error": "bad body"})
                return self._send(200, handler(body), "text/plain")
            return self._send(404, {"error": "not found"})

    return ThreadingHTTPServer((host, port), Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--deployment", type=pathlib.Path, required=True)
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    server = make_server(args.deployment.resolve(), args.port)
    log("server_start", port=args.port, deployment=args.deployment.name)
    server.serve_forever()


if __name__ == "__main__":
    main()
