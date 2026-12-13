"""Offline tests for the shared server code. No network, no Cartesia calls.

python3 -m unittest discover -s skills/call-me-maybe/server
"""

import json
import pathlib
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

import build_agent
import callserver

EXAMPLE = pathlib.Path(__file__).resolve().parent / "example"


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        for name in ("tools.py",):
            shutil.copy(EXAMPLE / name, self.dir / name)
        for name, value in (("secret.txt", "s3cret"), ("tool_token.txt", "t0ken")):
            (self.dir / name).write_text(value)
            (self.dir / name).chmod(0o600)
        self.server = callserver.make_server(self.dir, 0, host="127.0.0.1")
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.dir)

    def call(self, method, path, body=None, headers=None):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json", **(headers or {})},
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_health_needs_no_auth_and_reads_need_secret(self):
        self.assertEqual(self.call("GET", "/health"), (200, "ok"))
        self.assertEqual(self.call("GET", "/status")[0], 403)

    def test_terminal_event_becomes_transcript_by_call_id(self):
        secret = {"X-Webhook-Secret": "s3cret"}
        self.assertEqual(self.call("GET", "/transcript?call_id=ac_1", headers=secret)[0], 404)
        event = {"type": "call_completed", "call_id": "ac_1", "webhook_request_id": "r1"}
        self.assertEqual(self.call("POST", "/cartesia-webhook", event)[0], 403)
        status, body = self.call("POST", "/cartesia-webhook", event, secret)
        self.assertEqual((status, json.loads(body)["duplicate"]), (200, False))
        status, body = self.call("POST", "/cartesia-webhook", event, secret)
        self.assertTrue(json.loads(body)["duplicate"])
        status, body = self.call("GET", "/transcript?call_id=ac_1", headers=secret)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["event"]["call_id"], "ac_1")
        status, body = self.call("GET", "/transcript", headers=secret)
        self.assertEqual(json.loads(body)["event"]["call_id"], "ac_1")

    def test_tools_need_bearer_and_background_job_reports_failure(self):
        auth = {"Authorization": "Bearer t0ken"}
        body = {"conversation_id": "conv1", "session_notes": "notes"}
        self.assertEqual(self.call("POST", "/tools/start_advisor", body)[0], 403)
        self.assertEqual(self.call("POST", "/tools/nope", body, auth)[0], 404)
        status, text = self.call("POST", "/tools/start_advisor", body, auth)
        self.assertEqual(status, 200)
        self.assertIn("thinking", text)
        self.assertIn("already", self.call("POST", "/tools/start_advisor", body, auth)[1])

    def test_secret_files_must_be_private(self):
        (self.dir / "secret.txt").chmod(0o644)
        with self.assertRaises(SystemExit):
            callserver.make_server(self.dir, 0, host="127.0.0.1")


class BackgroundJobsTest(unittest.TestCase):
    def test_retries_then_succeeds(self):
        calls = []

        def flaky(payload):
            calls.append(payload)
            if len(calls) < 2:
                raise OSError("gateway stall")
            return "note"

        with tempfile.TemporaryDirectory() as d:
            jobs = callserver.BackgroundJobs(pathlib.Path(d), flaky, retry_delay_secs=0)
            self.assertTrue(jobs.start("c1", "x"))
            for _ in range(100):
                if jobs.status("c1")["status"] != "running":
                    break
                time.sleep(0.01)
            self.assertEqual(jobs.status("c1")["result"], "note")
            self.assertEqual(len(calls), 2)
            self.assertFalse(jobs.start("c1", "x"))


class BuildAgentTest(unittest.TestCase):
    def test_example_config_is_complete(self):
        spec = json.loads((EXAMPLE / "agent.json").read_text())
        config = build_agent.agent_config(spec["config"], "hi")
        self.assertEqual(config["turn"]["inactivity_end_call_secs"], 240)
        self.assertIn("anything else", config["system_tools"]["end_call"]["description"])

    def test_rejects_api_limits(self):
        with self.assertRaises(SystemExit):
            build_agent.agent_config({}, "hi")
        spec = json.loads((EXAMPLE / "agent.json").read_text())
        spec["config"]["turn"] = {"inactivity_end_call_secs": 300}
        with self.assertRaises(SystemExit):
            build_agent.agent_config(spec["config"], "hi")
        with self.assertRaises(SystemExit):
            build_agent.tool_definition(
                {"name": "t", "description": "d", "required": ["conversation_id"]}, "u", "k"
            )

    def test_example_tools_are_keyed_by_conversation(self):
        for spec in json.loads((EXAMPLE / "tools.json").read_text()):
            tool = build_agent.tool_definition(spec, "https://h", "k")
            props = tool["api_schema"]["request_body_schema"]["properties"]
            self.assertEqual(
                props["conversation_id"]["dynamic_variable"], "system__conversation_id"
            )


HOOK_TOOLS = """
import json, pathlib
OUT = pathlib.Path(__file__).resolve().parent / "ended.jsonl"
TOOLS = {}
def on_call_end(record):
    with OUT.open("a") as f:
        f.write(json.dumps(record["event"]["call_id"]) + "\\n")
"""


class CallEndHookTest(unittest.TestCase):
    call = ServerTest.call
    tearDown = ServerTest.tearDown

    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        (self.dir / "tools.py").write_text(HOOK_TOOLS)
        for name, value in (("secret.txt", "s3cret"), ("tool_token.txt", "t0ken")):
            (self.dir / name).write_text(value)
            (self.dir / name).chmod(0o600)
        self.server = callserver.make_server(self.dir, 0, host="127.0.0.1")
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def test_hook_runs_once_per_ended_call(self):
        secret = {"X-Webhook-Secret": "s3cret"}
        turn = {"type": "call_turn", "call_id": "ac_9", "webhook_request_id": "r0"}
        end = {"type": "call_completed", "call_id": "ac_9", "webhook_request_id": "r1"}
        for event in (turn, end, end):
            self.assertEqual(self.call("POST", "/cartesia-webhook", event, secret)[0], 200)
        out = self.dir / "ended.jsonl"
        for _ in range(50):
            if out.exists():
                break
            time.sleep(0.05)
        time.sleep(0.2)
        self.assertEqual(out.read_text().splitlines(), ['"ac_9"'])


if __name__ == "__main__":
    unittest.main()
