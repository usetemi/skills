"""Tests for the standard tools every agent gets. No network.

python3 -m unittest discover -s skills/call-me-maybe/server
"""

import io
import json
import pathlib
import tempfile
import unittest
import urllib.error

import advisor
import build_agent
import callserver
import standard_tools


class StandardToolsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_take_note_appends_with_conversation_id(self):
        take_note = standard_tools.handlers(self.dir)["take_note"]
        self.assertEqual(take_note({"conversation_id": "c1", "note": "call the dentist"}), "Noted.")
        self.assertIn("No note", take_note({"note": " "}))
        lines = (self.dir / "state" / "notes.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 1)
        rec = json.loads(lines[0])
        self.assertEqual((rec["conversation_id"], rec["note"]), ("c1", "call the dentist"))

    def test_web_search_speaks_the_answer_without_markers(self):
        result = {
            "answer": "Clear skies, high near 60 [1][2]. Light wind [3].",
            "citations": [{"title": "Forecast A"}, {"title": "Forecast B"}],
        }
        search = standard_tools.handlers(self.dir, search=lambda q: result)["web_search"]
        text = search({"query": "weather tomorrow"})
        self.assertTrue(text.startswith("Clear skies, high near 60. Light wind."))
        self.assertIn("Forecast A; Forecast B", text)

    def test_web_search_failure_is_a_spoken_fallback(self):
        def down(query):
            raise OSError("gateway stall")

        search = standard_tools.handlers(self.dir, search=down)["web_search"]
        self.assertIn("isn't working", search({"query": "x"}))
        self.assertIn("No query", search({}))

    def test_ask_advisor_passes_question_and_context(self):
        seen = []

        def advise(question, context):
            seen.append((question, context))
            return "Rent. Buying rarely pays off in three years."

        ask = standard_tools.handlers(self.dir, advise=advise)["ask_advisor"]
        body = {"question": " Rent or buy? ", "context": "Staying 3 years in SF."}
        self.assertEqual(ask(body), "Rent. Buying rarely pays off in three years.")
        self.assertEqual(seen, [("Rent or buy?", "Staying 3 years in SF.")])
        self.assertIn("No question", ask({"context": "x"}))

    def test_ask_advisor_failure_is_a_spoken_fallback(self):
        def down(question, context):
            raise advisor.AdvisorError("refused")

        ask = standard_tools.handlers(self.dir, advise=down)["ask_advisor"]
        self.assertIn("isn't available", ask({"question": "x"}))

    def test_every_server_serves_the_standard_tools(self):
        tools, hook = callserver.load_tools(self.dir)
        self.assertEqual(set(tools), standard_tools.NAMES)
        self.assertIsNone(hook)

    def test_deployments_cannot_redefine_them(self):
        (self.dir / "tools.py").write_text("TOOLS = {'web_search': lambda body: 'mine'}\n")
        with self.assertRaises(SystemExit):
            callserver.load_tools(self.dir)
        with self.assertRaises(SystemExit):
            build_agent.all_tool_specs([{"name": "take_note", "description": "d"}])

    def test_specs_build_into_webhook_tools(self):
        specs = build_agent.all_tool_specs([{"name": "extra", "description": "d"}])
        self.assertEqual(
            [s["name"] for s in specs], ["take_note", "web_search", "ask_advisor", "extra"]
        )
        tools = {s["name"]: build_agent.tool_definition(s, "https://h", "k") for s in specs}
        self.assertEqual(tools["web_search"]["pre_tool_speech"], "auto")
        self.assertEqual(tools["ask_advisor"]["pre_tool_speech"], "auto")
        self.assertEqual(tools["take_note"]["pre_tool_speech"], "off")
        self.assertEqual(tools["web_search"]["api_schema"]["url"], "https://h/tools/web_search")


def reply(*blocks, stop_reason="end_turn"):
    return {"stop_reason": stop_reason, "content": list(blocks)}


class AdvisorTest(unittest.TestCase):
    def test_request_keeps_output_short_and_fast(self):
        body = advisor.request_body("Rent or buy?", "Staying 3 years.")
        self.assertEqual(body["model"], "claude-opus-5-5")
        self.assertEqual(body["speed"], "fast")
        self.assertEqual(body["output_config"], {"effort": "low"})
        self.assertNotIn("thinking", body)
        prompt = body["messages"][0]["content"]
        self.assertTrue(prompt.startswith("Context from the call: Staying 3 years."))
        self.assertTrue(prompt.endswith("Question: Rent or buy?"))
        long = advisor.request_body("q" * 5000, "c" * 9000)["messages"][0]["content"]
        self.assertLess(len(long), advisor.MAX_QUESTION_CHARS + advisor.MAX_CONTEXT_CHARS + 60)

    def test_answer_is_the_text_without_thinking(self):
        result = reply({"type": "thinking", "thinking": ""}, {"type": "text", "text": " Rent. "})
        self.assertEqual(advisor.ask("q", send=lambda body: result), "Rent.")

    def test_rate_limited_fast_mode_retries_at_standard_speed(self):
        bodies = []

        def send(body):
            bodies.append(dict(body))
            if len(bodies) == 1:
                raise urllib.error.HTTPError("u", 429, "rate limited", {}, io.BytesIO())
            return reply({"type": "text", "text": "Rent."})

        self.assertEqual(advisor.ask("q", send=send), "Rent.")
        self.assertEqual([b.get("speed") for b in bodies], ["fast", None])

    def test_no_answer_raises(self):
        def server_error(body):
            raise urllib.error.HTTPError("u", 500, "boom", {}, io.BytesIO())

        cases = [
            lambda body: reply(stop_reason="refusal"),
            lambda body: reply({"type": "thinking", "thinking": ""}, stop_reason="max_tokens"),
            server_error,
        ]
        for send in cases:
            with self.assertRaises(advisor.AdvisorError):
                advisor.ask("q", send=send)


if __name__ == "__main__":
    unittest.main()
