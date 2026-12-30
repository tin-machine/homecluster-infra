from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "files"))
from router_events import classify, frame


class EventTest(unittest.TestCase):
    def test_whitelist(self):
        self.assertEqual(classify(b"Wed Nov 12 12:34:56 2025 daemon.notice netifd: Interface 'wan' is now down"), "link-down")
        self.assertEqual(classify(b"daemon.notice netifd: Network device 'wan' link is up"), "link-up")
        self.assertEqual(classify(b"daemon.err procd: private details"), "service-failure")
        self.assertIsNone(classify(b"daemon.info dnsmasq: daemon.err procd: example.org"))
        self.assertNotIn(b"private", frame("service-failure", "2026-01-01T00:00:00Z"))
        with self.assertRaises(ValueError):
            frame("query example.org", "2026-01-01T00:00:00Z")
