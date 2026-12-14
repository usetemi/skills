#!/usr/bin/env python3
"""Create or update a deployment's Cartesia agent, its event webhook and tools.

    python3 build_agent.py --deployment DIR --public-url https://host.example

Reads from DIR:
- `agent.json`        {"name": ..., "config": {...}}. `config` is deep-merged
                      over DEFAULT_CONFIG below and must supply
                      `initial_message`, `timezone`, `audio.output.voice_id`
                      and `system_tools.voicemail_detection.message`.
- `instructions.txt`  the agent's spoken-behavior prompt.
- `tools.json`        optional list of {"name", "description", "properties",
                      "required"}; each becomes a webhook tool served by
                      callserver.py at `<public-url>/tools/<name>`. The
                      standard tools (standard_tools.SPECS: take_note,
                      web_search, ask_advisor) are always registered ahead
                      of these.
- `secret.txt`, `tool_token.txt` (0600).

Writes `DIR/build_results.json` ({"agent_id", "webhook_id", "tool_ids"}).
Re-running reuses every id already recorded there and PATCHes the agent and
each recorded tool (so changed tool wording reaches Cartesia) instead of
creating duplicates. Exits non-zero unless the agent read back
from the API carries the webhook, tools and system tools that were sent:
create calls have reported success while an attach silently failed.
"""

from __future__ import annotations

import argparse
import copy
import json
import pathlib
import sys

import cartesia
import standard_tools
from callserver import read_secret

MAX_INACTIVITY_END_CALL_SECS = 240  # the API rejects anything higher with 400 "Too big"

# The end_call fence. An agent that hangs up on its own timing eventually
# hangs up on the callee mid-thought, so ending waits for the callee to be
# done and for a clear goodbye. It does not ask "anything else?" first: on
# real calls that question read as a nag (2026-12-13 learnings).
END_CALL_DESCRIPTION = (
    "Use only when the call is done: the caller says goodbye or asks to end "
    "the call, or the call's purpose is covered and they have said they are "
    "finished. Don't ask whether there is anything else, or anything to note, "
    "before ending. Say a short, warm goodbye, then end the call. Never end "
    "mid-thought, never end on your own timing, never end without the goodbye."
)

DEFAULT_CONFIG = {
    "model": {"id": "claude-sonnet-5"},
    "language": {"primary": "en"},
    "audio": {"input": {"noise_suppression": "auto", "keyterms": []}},
    "turn": {
        "inactivity_end_call_secs": MAX_INACTIVITY_END_CALL_SECS,
        # No robotic "are you still there?" check-ins.
        "inactivity_check_in_secs": None,
    },
    "speculative_generation": True,
    # We wrote the prompt; the platform must not rewrite it.
    "prompt_optimization": False,
    "system_tools": {
        "end_call": {"description": END_CALL_DESCRIPTION},
        "send_dtmf": None,
        "transfer_to_number": None,
        "skip_turn": {
            "description": (
                "Use this to stay silent and keep listening when the caller's "
                "turn is clearly unfinished - trailing off mid-sentence, "
                "thinking aloud, or asking for a moment - instead of replying."
            ),
            "wait_timeout_secs": 120,
        },
        "voicemail_detection": {
            "description": (
                "Use ONLY at the very start of the call, and ONLY if you clearly "
                "hear an automated or recorded voicemail greeting or beep before "
                "any live human has spoken. Never use it once a live person has "
                "responded, regardless of silence, noise, or what they say."
            ),
            "pre_tool_speech": "off",
        },
    },
}

REQUIRED_PATHS = (
    ("initial_message",),
    ("timezone",),
    ("audio", "output", "voice_id"),
    ("system_tools", "voicemail_detection", "message"),
)


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def agent_config(overrides: dict, instructions: str) -> dict:
    config = deep_merge(DEFAULT_CONFIG, overrides)
    config["instructions"] = instructions
    for path in REQUIRED_PATHS:
        node = config
        for key in path:
            node = node.get(key) if isinstance(node, dict) else None
        if not node:
            raise SystemExit(f"agent.json config must set {'.'.join(path)}")
    secs = config["turn"]["inactivity_end_call_secs"]
    if secs > MAX_INACTIVITY_END_CALL_SECS:
        raise SystemExit(f"turn.inactivity_end_call_secs must be <= 240, got {secs}")
    return config


def tool_definition(spec: dict, public_url: str, tool_token: str) -> dict:
    """A webhook tool keyed per call by the system__conversation_id variable."""
    required = list(spec.get("required", []))
    if "conversation_id" in required:
        # The API rejects a tool whose dynamic-variable parameter is required.
        raise SystemExit(f"tool {spec['name']}: conversation_id cannot be required")
    properties = {
        "conversation_id": {"type": "string", "dynamic_variable": "system__conversation_id"},
        **spec.get("properties", {}),
    }
    return {
        "type": "webhook",
        "name": spec["name"],
        "description": spec["description"],
        "pre_tool_speech": spec.get("pre_tool_speech", "off"),
        "execution_mode": "immediate",
        "response_timeout_secs": spec.get("response_timeout_secs", 20),
        "api_schema": {
            "url": f"{public_url}/tools/{spec['name']}",
            "method": "POST",
            "request_body_schema": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
            "authentication": {
                "mode": "bearer",
                "token": {"type": "secret", "secret_value": tool_token},
            },
        },
    }


def all_tool_specs(own: list[dict]) -> list[dict]:
    """The standard tools first, then the deployment's own; names must not clash."""
    clash = sorted(standard_tools.NAMES & {spec["name"] for spec in own})
    if clash:
        raise SystemExit(f"tools.json redefines standard tools: {', '.join(clash)}")
    return standard_tools.SPECS + own


def readback_problems(agent: dict, sent: dict) -> list[str]:
    got = agent.get("config") or {}
    problems = []
    if got.get("event_webhook_id") != sent.get("event_webhook_id"):
        problems.append("event_webhook_id")
    want_tools = sorted(t["id"] for t in sent.get("tools", []))
    got_tools = sorted(t.get("id") for t in got.get("tools") or [])
    if want_tools != got_tools:
        problems.append("tools")

    # Compare enabled tools only: the API lists every system tool it knows,
    # with null for the disabled ones, and adds new ones over time.
    def enabled(tools: dict | None) -> set[str]:
        return {name for name, value in (tools or {}).items() if value is not None}

    if enabled(got.get("system_tools")) != enabled(sent["system_tools"]):
        problems.append("system_tools")
    return problems


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--deployment", type=pathlib.Path, required=True)
    parser.add_argument("--public-url", required=True, help="https URL of callserver.py")
    args = parser.parse_args()
    deployment = args.deployment.resolve()
    public_url = args.public_url.rstrip("/")

    spec = json.loads((deployment / "agent.json").read_text())
    config = agent_config(spec.get("config", {}), (deployment / "instructions.txt").read_text())
    tools_path = deployment / "tools.json"
    tool_specs = all_tool_specs(json.loads(tools_path.read_text()) if tools_path.exists() else [])
    secret = read_secret(deployment / "secret.txt")
    tool_token = read_secret(deployment / "tool_token.txt")

    results_path = deployment / "build_results.json"
    results = json.loads(results_path.read_text()) if results_path.exists() else {}
    results.setdefault("tool_ids", {})

    def save() -> None:
        results_path.write_text(json.dumps(results, indent=2) + "\n")

    if not results.get("webhook_id"):
        webhook = cartesia.create_webhook(
            f"{spec['name']} events", f"{public_url}/cartesia-webhook", secret
        )
        results["webhook_id"] = webhook["id"]
        save()
    for tool in tool_specs:
        definition = tool_definition(tool, public_url, tool_token)
        if tool["name"] in results["tool_ids"]:
            cartesia.update_tool(results["tool_ids"][tool["name"]], definition)
        else:
            results["tool_ids"][tool["name"]] = cartesia.create_tool(definition)["id"]
            save()

    config["event_webhook_id"] = results["webhook_id"]
    config["tools"] = [{"id": results["tool_ids"][t["name"]]} for t in tool_specs]
    if results.get("agent_id"):
        cartesia.patch_agent(results["agent_id"], config, "build_agent.py update")
    else:
        results["agent_id"] = cartesia.create_agent(spec["name"], config)["id"]
        save()

    problems = readback_problems(cartesia.get_agent(results["agent_id"]), config)
    print(json.dumps({**results, "readback_problems": problems}, indent=2))
    if problems:
        sys.exit(1)


if __name__ == "__main__":
    main()
