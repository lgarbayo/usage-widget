# SPDX-License-Identifier: MIT
import json, os, sys, tempfile, unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import usage

NOW = datetime(2026, 12, 27, 18, 42, tzinfo=timezone.utc)
CLAUDE = """Current session: 26% used · 3h 42m of 5h · resets Dec 27, 8pm (UTC)
Current week (all models): 12% used · day 1 of 7 · resets Jan 3, 2027, 3am (UTC)
"""
AGY = {"command": {"data": {"groups": [
    {"name": "Gemini Models", "buckets": [{"window": "weekly", "remaining_fraction": 0.98, "reset_time": "2027-01-03T19:23:49Z"}]},
    {"name": "Other Models", "buckets": [{"window": "weekly", "remaining_fraction": 0.4, "reset_time": "2027-01-02T10:00:00Z"}]}]}}}


class Parsers(unittest.TestCase):
    def test_claude(self):
        self.assertEqual(usage.parse_claude(CLAUDE, NOW), [
            {"kind": "session", "percent": 26, "resets_at": "2026-12-27T20:00:00Z"},
            {"kind": "week", "percent": 12, "resets_at": "2027-01-03T03:00:00Z"}])
        with self.assertRaises(usage.ReadError):
            usage.parse_claude("Invalid API key", NOW)

    def test_claude_reset(self):
        for text, expected in (("resets Jan 3, 3:59am (UTC)", "2027-01-03T03:59:00Z"),
                               ("resets 12am (UTC)", "2026-12-28T00:00:00Z"), ("", None)):
            self.assertEqual(usage.claude_reset(text, NOW), expected)

    def test_claude_reset_from_a_long_month(self):
        now = datetime(2027, 1, 31, 9, tzinfo=timezone.utc)
        self.assertEqual(usage.claude_reset("resets Feb 3, 3am (UTC)", now), "2027-02-03T03:00:00Z")

    def test_codex(self):
        window = lambda p, m: {"usedPercent": p, "windowDurationMins": m, "resetsAt": 1798416000}
        got = usage.parse_codex({"rateLimits": {"primary": window(41, 300), "secondary": window(7, 10080)}})
        self.assertEqual([(l["kind"], l["percent"]) for l in got], [("session", 41), ("week", 7)])
        self.assertEqual(got[0]["resets_at"], "2026-12-28T00:00:00Z")
        with self.assertRaises(usage.ReadError):
            usage.parse_codex({"rateLimits": {"primary": None, "secondary": None}})

    def test_copilot(self):
        data = {"usageItems": [{"product": "Copilot", "grossQuantity": 90}, {"product": "Copilot", "grossQuantity": 60},
                               {"product": "Actions", "grossQuantity": 999}]}
        self.assertEqual(usage.parse_copilot(data, 300, NOW),
                         [{"kind": "month", "percent": 50, "resets_at": "2027-01-01T00:00:00Z"}])
        self.assertEqual(usage.parse_copilot({"usageItems": []}, 300, NOW)[0]["percent"], 0)

    def test_antigravity_keeps_the_fullest_group(self):
        self.assertEqual(usage.parse_antigravity(AGY),
                         [{"kind": "week", "percent": 60, "resets_at": "2027-01-02T10:00:00Z"}])
        with self.assertRaises(usage.ReadError):
            usage.parse_antigravity([])


class Collect(unittest.TestCase):
    config = {"output_dir": "x", "accounts": [{"name": "Work", "provider": "claude"}, {"name": "Google", "provider": "antigravity"}]}

    def test_failure_keeps_the_last_reading(self):
        def fail(account, now):
            raise usage.ReadError("signed out")
        old = {"name": "Work", "provider": "claude", "read_at": "2026-12-27T10:00:00Z", "limits": [{"kind": "week"}]}
        accounts, errors = usage.collect(self.config, {"Work": old}, readers={"claude": fail})
        self.assertEqual(accounts[0], old)
        self.assertEqual(errors, ["Work: signed out"])

    def test_import(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "usage.json")
            usage.import_reading(self.config, path, "Google", json.dumps(AGY))
            self.assertEqual(usage.load_previous(path)["Google"]["limits"][0]["percent"], 60)
            self.assertEqual(os.listdir(folder), ["usage.json"])
            for name, text in (("Work", json.dumps(AGY)), ("Google", "nope")):
                with self.assertRaises(usage.ReadError):
                    usage.import_reading(self.config, path, name, text)

    def test_config(self):
        usage.check_config(self.config)
        account = {"name": "A", "provider": "claude"}
        for accounts in ([], [account] * 2, [{"name": str(i), "provider": "claude"} for i in range(5)],
                         [{"name": "A", "provider": "cursor"}],
                         [{"name": "A", "provider": "copilot", "username": "../x", "quota": 300, "token_file": "t"}]):
            with self.assertRaises(ValueError):
                usage.check_config({"output_dir": "x", "accounts": accounts})


if __name__ == "__main__":
    unittest.main()
