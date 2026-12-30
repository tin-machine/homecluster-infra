import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from receiver import RULE, draft, generate_next, initialize, receive, target_binding


def alert(day, state):
    start = f"2026-01-{day:02}T10:00:00Z"
    return {"labels": {"alertname": RULE, "environment": "staging"},
            "startsAt": start, "endsAt": start.replace("10:", "11:"), "status": state}


class ReceiverTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "trial.db"
        initialize(self.path)

    def send(self, *items):
        return receive(self.path, {"alerts": list(items)})

    def actions(self):
        with sqlite3.connect(self.path) as db:
            return db.execute("SELECT incident_id, action FROM events ORDER BY rowid").fetchall()

    def test_retry_restart_reopen_and_stale_resolution(self):
        initial = alert(1, "firing")
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(self.send, [initial] * 4)), 1)
        initialize(self.path)
        self.send(alert(1, "resolved"), alert(2, "firing"))
        self.send(alert(1, "resolved"))
        self.assertEqual(self.actions(), [(1, "create"), (1, "resolve"), (1, "reopen")])

    def test_late_firing_after_resolution_cannot_open_an_issue(self):
        self.send(alert(1, "resolved"))
        self.assertEqual(self.send(alert(1, "firing")), 0)
        self.send(alert(3, "firing"))
        self.assertEqual(self.actions(), [(1, "record-resolution"), (1, "create")])

    def test_bad_batch_and_environment(self):
        with self.assertRaises(ValueError):
            self.send(alert(1, "firing"), alert(1, "bad"))
        wrong = alert(1, "firing")
        wrong["labels"]["environment"] = "prod"
        self.assertEqual(self.send(wrong), 0)
        self.assertEqual(self.actions(), [])

    def test_pending_draft_survives_restart_and_duplicate(self):
        payload = {"alerts": [alert(1, "firing")]}
        with patch("receiver.urlopen", side_effect=AssertionError("blocking inference")):
            self.assertEqual(receive(self.path, payload, "http://local.invalid"), 1)
        initialize(self.path)
        with patch("receiver.draft", return_value=({"issue": "収集失敗", "slack": "収集失敗"}, "local-llm")) as mock:
            self.assertTrue(generate_next(self.path, "http://local.invalid"))
            self.assertEqual(receive(self.path, payload), 0)
            self.assertFalse(generate_next(self.path, "http://local.invalid"))
            self.assertEqual(mock.call_count, 1)

    def test_hardware_replacement_preserves_logical_key(self):
        import json
        row = dict(site="demo", environment="staging", subject="telemetry", signal="scrape", uptime="always")
        key, host = target_binding(json.dumps({**row, "inventory_host": "old"}))
        self.assertEqual((key, host), ("demo/staging/telemetry/scrape", "old"))
        self.assertEqual(target_binding(json.dumps({**row, "inventory_host": "new"})), (key, "new"))
        with self.assertRaises(ValueError):
            target_binding(json.dumps({**row, "inventory_host": "new", "environment": "prod"}))

    def test_offline_fallback(self):
        with patch("receiver.urlopen", side_effect=TimeoutError):
            fields, source = draft("firing", "http://local.invalid/chat")
        self.assertEqual(source, "template")
        self.assertIn("取得失敗", fields["slack"])
