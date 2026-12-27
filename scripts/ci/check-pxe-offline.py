#!/usr/bin/env python3
"""Offline dependency checks use synthetic bytes, no external Galaxy or credentials."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
FILES = ROOT / "ansible/openwrt/roles/openwrt_gentoo_rootfs/files"
sys.path.insert(0, str(FILES))
import pxe_offline as offline  # noqa: E402


class OfflineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.play = ROOT / "ansible/arm64"
        self.lock = FILES / "pxe-offline.lock.json"
        self.entries = offline.read_lock(self.lock, self.play)
        for item in self.entries:
            f = self.base / item["file"]
            f.write_text(item["name"])
            item["sha256"] = hashlib.sha256(f.read_bytes()).hexdigest()

    def test_verify_all_before_install(self):
        offline.verify(self.entries, self.base)
        item = next(a for a in self.entries if a["kind"] == "transitive")
        f = self.base / item["file"]
        for case in ("modified", "absent", "symlink"):
            if case == "modified":
                f.write_text("modified")
            elif case == "absent":
                f.unlink()
            else:
                f.symlink_to(self.lock)
            with self.subTest(case=case), patch("subprocess.run") as run:
                with self.assertRaises(ValueError):
                    offline.install(self.entries, self.play, self.base)
                run.assert_not_called()

    def test_requirements_drift(self):
        (self.base / "requirements.yml").write_text("roles: []")
        with self.assertRaises(ValueError):
            offline.read_lock(self.lock, self.base)

    def test_offline_only(self):
        with patch("subprocess.run") as run, patch.object(offline, "installed"):
            offline.install(self.entries, self.play, self.base)
        role, collections = run.call_args_list
        self.assertIn("--no-deps", role.args[0])
        self.assertIn("--offline", collections.args[0])
        for item in self.entries:
            if item["kind"] != "roles":
                self.assertIn(str(self.base / item["file"]), collections.args[0])

    def test_installed_transitive_version(self):
        a = next(a for a in self.entries if a["kind"] == "transitive")
        ns, name = a["name"].split(".")
        f = self.base / ".ansible/collections/ansible_collections" / ns / name / "MANIFEST.json"
        f.parent.mkdir(parents=True)
        with patch.object(Path, "home", return_value=self.base):
            f.write_text(json.dumps({"collection_info": {"namespace": ns, "name": name, "version": "0.0.0"}}))
            with self.assertRaises(ValueError):
                offline.installed([a], self.play)


if __name__ == "__main__":
    unittest.main()
