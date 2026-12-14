"""Tests for the standard tools every agent gets. No network.

python3 -m unittest discover -s skills/call-me-maybe/server
"""

import json
import pathlib
import tempfile
import unittest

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
        self.assertEqual([s["name"] for s in specs], ["take_note", "web_search", "extra"])
        tools = {s["name"]: build_agent.tool_definition(s, "https://h", "k") for s in specs}
        self.assertEqual(tools["web_search"]["pre_tool_speech"], "auto")
        self.assertEqual(tools["take_note"]["pre_tool_speech"], "off")
        self.assertEqual(tools["web_search"]["api_schema"]["url"], "https://h/tools/web_search")


if __name__ == "__main__":
    unittest.main()
