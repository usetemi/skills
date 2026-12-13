"""Tests for build_agent.py's config checks. Run: python3 -m unittest -v"""

import unittest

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


if __name__ == "__main__":
    unittest.main()
