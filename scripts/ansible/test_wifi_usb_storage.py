#!/usr/bin/env python3
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ansible/arm64/roles/k3s_local_storage/files"))
import wifi_usb_storage as wifi


def disk(name, transport, partuuid, mountpoints=None):
    part = dict(name=name + "1", type="part", partuuid=partuuid, ro=False, mountpoints=mountpoints or [])
    return dict(name=name, type="disk", tran=transport, ro=False, size=250_000_000_000, children=[part], mountpoints=[])


class SelectDisk(unittest.TestCase):
    def setUp(self):
        self.boot = disk("/dev/sda", "usb", "sd-id", ["/run/sd-netboot-boot"])
        self.data = disk("/dev/sdb", "usb", "data-id")
        self.disks = [self.boot, self.data]

    def select(self):
        return wifi.select_disk(self.disks, "sd-id", "/dev/sda1")

    def test_boot_sd_in_usb_reader_excluded_in_either_order(self):
        self.assertIs(self.select(), self.data)
        self.disks.reverse()
        self.assertIs(self.select(), self.data)

    def test_none_and_multiple_candidates(self):
        for devices in ([self.boot], [self.boot, self.data, disk("/dev/sdc", "usb", "third")]):
            with self.subTest(devices=devices), self.assertRaises(ValueError):
                wifi.select_disk(devices, "sd-id", "/dev/sda1")

    def test_optional_cache_requires_verified_boot_and_excludes_iscsi(self):
        lun = disk("/dev/sdc", "iscsi", "agent-lun")
        self.assertIsNone(wifi.select_disk([self.boot, lun], "sd-id", "/dev/sda1", optional=True))
        with self.assertRaises(ValueError):
            wifi.select_disk([lun], "sd-id", "/dev/sda1", optional=True)
        with self.assertRaises(ValueError):
            wifi.select_disk(self.disks + [disk("/dev/sdd", "usb", "other")],
                             "sd-id", "/dev/sda1", optional=True)

    def test_duplicate_or_mismatched_boot_identity(self):
        with self.assertRaises(ValueError):
            wifi.select_disk(self.disks, "sd-id", "/dev/sdb1")
        self.data["children"][0]["partuuid"] = "sd-id"
        with self.assertRaises(ValueError):
            self.select()

    def test_disk_in_use_is_refused_before_any_write(self):
        for props in ({"mountpoints": ["/home"]}, {"ro": True}, {"children": [{"type": "crypt"}]}):
            with self.subTest(props=props), patch.dict(self.data["children"][0], props), self.assertRaises(ValueError):
                self.select()

    def test_only_other_usb_can_be_selected(self):
        self.data["tran"] = "sata"
        with self.assertRaises(ValueError):
            self.select()

    def test_reused_disk_must_be_large_enough(self):
        self.data["size"] = 4 * 1024 ** 3
        with self.assertRaises(ValueError):
            self.select()


if __name__ == "__main__":
    unittest.main()
