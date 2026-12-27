#!/usr/bin/env python3
"""Offline dependency checks use synthetic bytes, no external Galaxy or credentials."""
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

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

    @unittest.skipUnless(shutil.which("ansible-playbook"), "requires ansible-core")
    def test_cache_commands_stay_local_with_openwrt_ssh_defaults(self):
        """Run both actual cache commands with a synthetic inventory and no usable SSH."""
        openwrt = ROOT / "ansible/openwrt"
        source = openwrt / "playbooks/pxe-release-bundle-staging-with-common-kernel.yml"
        preflight = yaml.safe_load(source.read_text())[0]
        role = FILES.parent
        copy_task = yaml.safe_load((role / "tasks/offline_dependencies.yml").read_text())[0]
        playbooks = self.base / "ansible/openwrt/playbooks"
        playbooks.mkdir(parents=True)
        fixture = playbooks.parent / "roles" / role.name
        (fixture / "tasks").mkdir(parents=True)
        (fixture / "files").mkdir()
        (fixture / "tasks/main.yml").write_text(yaml.safe_dump([copy_task]))
        shutil.copy(FILES / "pxe_offline.py", fixture / "files")
        play = self.base / "ansible/arm64"
        play.mkdir()
        shutil.copy(self.play / "requirements.yml", play)
        lock = json.loads(self.lock.read_text())
        lock["artifacts"] = self.entries
        manifest = fixture / "files" / self.lock.name
        manifest.write_text(json.dumps(lock))
        cache = self.base / ".local/share/pxe-ansible" / offline.digest(manifest)
        cache.mkdir(parents=True)
        for item in self.entries:
            shutil.copy(self.base / item["file"], cache)
        (playbooks.parent / "group_vars").mkdir()
        shutil.copy(openwrt / "group_vars/openwrt.yml", playbooks.parent / "group_vars")
        inventory = self.base / "inventory.ini"
        inventory.write_text("[openwrt]\nfixture-router ansible_connection=ssh ansible_user=root\n")
        env = dict(os.environ, HOME=str(self.base), ANSIBLE_ROLES_PATH=str(fixture.parent),
                   ANSIBLE_SSH_EXECUTABLE="/bin/false", ANSIBLE_CONFIG=str(openwrt / "ansible.cfg"))
        for phase, task in (("preflight", preflight["tasks"][0]),
                            ("rootfs", {"ansible.builtin.include_role": {"name": role.name}})):
            with self.subTest(phase=phase):
                check = playbooks / "check.yml"
                check.write_text(yaml.safe_dump([{**preflight, "tasks": [task]}]))
                result = subprocess.run(["ansible-playbook", "-i", inventory, check],
                                        cwd=playbooks.parent, env=env, capture_output=True,
                                        text=True, timeout=45)
                self.assertEqual(result.returncode, 0, result.stdout[-1200:] + result.stderr[-300:])
                self.assertIn("fixture-router -> localhost", result.stdout)
                self.assertIn("changed=0", result.stdout)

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
