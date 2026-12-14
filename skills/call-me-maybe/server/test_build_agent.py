"""Tests for build_agent.py's config checks. Run: python3 -m unittest -v"""

import unittest
from unittest import mock

import cartesia
from build_agent import readback_problems


class ReadbackTest(unittest.TestCase):
    sent = {
        "event_webhook_id": "wh",
        "tools": [{"id": "t1"}],
        "system_tools": {"end_call": {"description": "x"}, "send_dtmf": None},
    }

    def test_ignores_disabled_and_new_null_system_tools(self):
        got = {
            "event_webhook_id": "wh",
            "tools": [{"id": "t1"}],
            "system_tools": {
                "end_call": {"description": "x"},
                "send_dtmf": None,
                "say_verbatim": None,
            },
        }
        self.assertEqual(readback_problems({"config": got}, self.sent), [])

    def test_reports_missing_pieces(self):
        got = {"event_webhook_id": None, "tools": [], "system_tools": {"end_call": None}}
        self.assertEqual(
            readback_problems({"config": got}, self.sent),
            ["event_webhook_id", "tools", "system_tools"],
        )


class UpdateToolTest(unittest.TestCase):
    def test_patch_leaves_out_type(self):
        with mock.patch.object(cartesia, "request") as request:
            cartesia.update_tool("t1", {"type": "webhook", "name": "n", "description": "d"})
        expected = {"name": "n", "description": "d"}
        request.assert_called_once_with("PATCH", "/v1/agents/tools/t1", expected)


if __name__ == "__main__":
    unittest.main()
