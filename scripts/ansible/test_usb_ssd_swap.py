#!/usr/bin/env python3
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ansible/arm64/roles/k3s_local_storage/files/usb_ssd_swap.py"
spec = importlib.util.spec_from_file_location("usb_ssd_swap", SCRIPT)
swap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(swap)

DEVICE = "/dev/disk/by-id/usb-Example_Disk-part1"


class UsbSwapTest(unittest.TestCase):
    def test_other_transport_or_device_name_is_refused(self):
        for device in ("/dev/sda1", "/dev/disk/by-id/usb-X/../mmc-part1", DEVICE):
            with self.subTest(device=device), patch.object(swap, "output", return_value=json.dumps({
                "blockdevices": [{"type": "disk", "tran": "iscsi", "ro": False}]
            })), self.assertRaises(ValueError):
                swap.usb_layout(device)

    def test_disk_with_signatures_is_never_partitioned(self):
        disk = {"fstype": None, "mountpoints": [], "children": []}
        whole = Path(DEVICE.removesuffix("-part1"))
        with patch.object(swap, "usb_layout", return_value=(whole, disk)), \
             patch.object(swap, "signatures", return_value={"gpt"}), \
             patch.object(subprocess, "run") as run, self.assertRaises(ValueError):
            swap.prepare_partition(DEVICE, 1024)
        run.assert_not_called()

    def test_existing_data_and_unrecognized_partitions(self):
        with tempfile.TemporaryDirectory() as directory:
            part = Path(directory) / "disk-part1"
            part.touch()
            layout = (part.with_name("disk"), {"children": [{
                "type": "part", "name": str(part), "partlabel": "existing", "fstype": "ext4"
            }]})
            with patch.object(swap, "usb_layout", return_value=layout), \
                 patch.object(subprocess, "run") as run:
                with patch.object(swap, "signatures", return_value={"ext4"}):
                    self.assertEqual(swap.prepare_partition(str(part), 40), "existing")
                for types in (set(), {"vfat"}, {"swap"}, {"ext4", "LVM2_member"}):
                    with patch.object(swap, "signatures", return_value=types), self.assertRaises(ValueError):
                        swap.prepare_partition(str(part), 40)
                run.assert_not_called()

    def test_swap_selection_and_signature_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / swap.SWAPFILE
            part = Path("/dev/example2")
            zram = Path("/dev/zram0")
            self.assertEqual(swap.choose_swap([], [zram], root.stat(), target), ("create", target))
            self.assertEqual(swap.choose_swap([part], [zram], root.stat(), target), ("activate", part))
            self.assertEqual(swap.choose_swap([part], [part], root.stat(), target), ("active", part))
            swap.create_swapfile(target, 4)
            self.assertEqual(target.stat().st_size, 4 * 1024 * 1024)
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            self.assertEqual(swap.output("blkid", "-p", "-o", "value", "-s", "TYPE", str(target)), "swap")
            self.assertEqual(swap.choose_swap([], [target], root.stat(), target), ("active", target))
            uuid = swap.output("blkid", "-p", "-o", "value", "-s", "UUID", str(target))
            with self.assertRaises(FileExistsError):
                swap.create_swapfile(target, 4)
            self.assertEqual(swap.output("blkid", "-p", "-o", "value", "-s", "UUID", str(target)), uuid)

    def test_existing_unknown_file_and_symlink_are_not_initialized(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "existing"
            path.write_bytes(b"preserve")
            for candidate in (path, root / "link"):
                if candidate != path:
                    candidate.symlink_to(path)
                with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                    swap.choose_swap([], [], root.stat(), candidate)
                self.assertEqual(path.read_bytes(), b"preserve")


if __name__ == "__main__":
    unittest.main()
