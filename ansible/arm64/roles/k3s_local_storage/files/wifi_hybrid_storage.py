"""Keep the Wi-Fi agent identity on its iSCSI LUN; select containerd storage at boot."""
import os
from pathlib import Path
import subprocess
import time

import usb_ssd_swap as swap
import wifi_usb_storage as wifi

BASE = Path("/var/lib/rancher/k3s")
SSD = Path("/var/lib/homecluster-usb")
CACHE = Path("agent/containerd")


def check_base(profile):
    expected = Path(profile["lun_device"])
    mounted = swap.output("findmnt", "-rn", "-M", str(BASE), "-o", "SOURCE,FSTYPE,UUID").split()
    if (len(mounted) != 3 or mounted[1:] != ["ext4", profile["lun_uuid"]]
            or not expected.name.startswith("ip-") or "-iscsi-" not in expected.name
            or expected.parent != Path("/dev/disk/by-path")
            or Path(mounted[0]).resolve(strict=True) != expected.resolve(strict=True)):
        raise ValueError("unexpected agent base mount")
    hostname = Path("/etc/hostname").read_text().strip()
    owner = (BASE / ".homecluster/wifi-agent-owner").read_text().strip()
    if profile["node"] != hostname or owner != hostname:
        raise ValueError("agent base belongs to another node")


def pending_usb_storage():
    # A USB mass-storage interface that has no block device yet is not an absent disk.
    for entry in Path("/sys/bus/usb/devices").glob("*:*/bInterfaceClass"):
        if entry.read_text().strip() == "08":
            interface = entry.parent.resolve()
            if not any(interface in dev.resolve().parents for dev in Path("/sys/class/block").iterdir()):
                return True
    return False


def cache_dir(root):
    path = root / CACHE
    if path.resolve() != path:
        raise ValueError("unexpected containerd path link")
    path.mkdir(parents=True, exist_ok=True)
    return path


def prepare(profile):
    boot = wifi.check_role()
    check_base(profile)
    # The USB preparation helper validates mounts against the selected SSD directory.
    swap.DATA = SSD
    subprocess.run(["udevadm", "settle", "--timeout=20"], check=True)
    disk = wifi.read_disk(boot, optional=True)
    if disk is None:
        time.sleep(4)
        subprocess.run(["udevadm", "settle", "--timeout=20"], check=True)
        disk = wifi.read_disk(boot, optional=True)
    target = BASE / CACHE
    if disk is None:
        if profile["usb_optional"] is not True or pending_usb_storage():
            raise ValueError("required USB disk missing or enumeration incomplete")
        if os.path.ismount(SSD) or os.path.ismount(target):
            raise ValueError("unexpected mounts during iSCSI-only startup")
        cache_dir(BASE)
        return {"backend": "iscsi", "data": "reused", "swap": "absent"}
    result = wifi.reconcile()
    source = cache_dir(SSD)
    if not os.path.ismount(target):
        cache_dir(BASE)
        subprocess.run(["mount", "--bind", str(source), str(target)], check=True)
    if not source.samefile(target) or not os.path.ismount(SSD):
        raise ValueError("containerd bind mount does not match USB source")
    return dict(result, backend="usb")
