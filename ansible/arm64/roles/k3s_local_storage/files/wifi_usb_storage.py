#!/usr/bin/env python3
"""Provision the sole non-boot USB disk on an opted-in staging SD/Wi-Fi agent."""
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

import usb_ssd_swap as swap

MIB = 1024 ** 2
DATA_MIB = 10240
SWAP_MIB = 2048
TOTAL_MIB = DATA_MIB + SWAP_MIB
COLUMNS = "NAME,TYPE,TRAN,SIZE,RO,FSTYPE,PARTLABEL,PARTUUID,MOUNTPOINTS"
SWAP_PATHS = (swap.SWAPFILE, Path("swapfile"), Path("swap.img"))


def check_role():
    role = dict(line.split("=", 1) for line in Path("/etc/sd-netboot-role").read_text().splitlines())
    name = Path("/etc/hostname").read_text().strip()
    if (role.get("stage") != "stg" or role.get("overlay_id") != name
            or "k3s_stg_agent" not in role.get("roles", "").split(",")
            or not re.fullmatch(r"[A-Za-z0-9-]+", name)):
        raise ValueError("expected this staging Wi-Fi agent's DHCP role")
    cmdline = Path("/proc/cmdline").read_text().split()
    ids = [s.split("=", 1)[1] for s in cmdline if s.startswith("sd_netboot.partuuid=")]
    if "root=sd-netboot" not in cmdline or len(ids) != 1 or not ids[0]:
        raise ValueError("missing unique SD boot PARTUUID")
    fat = swap.output("findmnt", "-rn", "-M", "/run/sd-netboot-boot", "-o", "SOURCE,FSTYPE").split()
    if len(fat) != 2 or fat[1] != "vfat":
        raise ValueError("expected the SD boot FAT mount")
    return ids[0].lower(), str(Path(fat[0]).resolve(strict=True))


def select_disk(disks, boot_id, boot_partition, *, optional=False):
    boot = [(d, p) for d in disks for p in d.get("children", [])
            if (p.get("partuuid") or "").lower() == boot_id]
    if len(boot) != 1 or boot[0][1]["name"] != boot_partition:
        raise ValueError("ambiguous SD boot medium")
    candidates = [d for d in disks if d["type"] == "disk" and d["tran"] == "usb"
                  and d["name"] != boot[0][0]["name"]]
    if optional and not candidates:
        return None
    if len(candidates) != 1:
        raise ValueError(f"expected one USB data disk, found {len(candidates)}")
    disk = candidates[0]
    if disk["ro"] or any(disk["mountpoints"]) or disk["size"] < (TOTAL_MIB + 2) * MIB:
        raise ValueError("USB disk is in use, read-only, or too small")
    for part in disk.get("children", []):
        if part["type"] != "part" or part["ro"] or part.get("children"):
            raise ValueError("USB disk has read-only or dependent block devices")
        unexpected = set(filter(None, part["mountpoints"])) - {str(swap.DATA), "[SWAP]"}
        cache = Path("/var/lib/rancher/k3s/agent/containerd")
        usb_cache = swap.DATA / "agent/containerd"
        if swap.DATA != Path("/var/lib/rancher/k3s") and str(cache) in unexpected and usb_cache.exists() and usb_cache.samefile(cache):
            unexpected.remove(str(cache))
        if unexpected:
            raise ValueError("USB contains a filesystem mounted elsewhere")
    return disk


def read_disk(boot, *, optional=False):
    data = json.loads(swap.output("lsblk", "-bJpo", COLUMNS))
    return select_disk(data["blockdevices"], *boot, optional=optional)


def by_id(device, partition=False):
    matches = sorted(p for p in Path("/dev/disk/by-id").glob("usb-*")
                     if bool(re.search(r"-part[0-9]+$", p.name)) == partition
                     and p.resolve() == Path(device))
    if not matches:
        raise ValueError("no udev USB identifier for the selected disk")
    return matches[0]


def saved_swap(root):
    for relative in SWAP_PATHS:
        file = root / relative
        if file.is_symlink() or file.parent.resolve() != file.parent:
            raise ValueError("unexpected swap path link")
        if not file.exists():
            continue
        info = file.stat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077
                or info.st_dev != root.stat().st_dev):
            raise ValueError("invalid swap file")
        if swap.output("blkid", "-p", "-s", "TYPE", "-o", "value", str(file)) != "swap":
            raise ValueError("invalid swap signature")
        return relative
    return None


def probe(part):
    if str(swap.DATA) in part["mountpoints"]:
        return saved_swap(swap.DATA)
    with tempfile.TemporaryDirectory(dir="/run", prefix="wifi-ssd-") as tmp:
        subprocess.run(["mount", "-t", "ext4", "-o", "ro,noload,nosuid,nodev,noexec", part["name"], tmp], check=True)
        try:
            return saved_swap(Path(tmp))
        finally:
            subprocess.run(["umount", tmp], check=True)


def reconcile():
    boot = check_role()
    disk = read_disk(boot)
    whole = by_id(disk["name"])
    sys_disk = Path("/sys/class/block", Path(disk["name"]).name)
    sequence = (sys_disk / "diskseq").read_text()
    parts = disk.get("children", [])
    ext = [p for p in parts if p["fstype"] == "ext4"]
    partitions_with_swap = [p for p in parts if p["fstype"] == "swap"]
    reusable = []
    for p in ext:
        swap_path = probe(p)
        if (swap_path or partitions_with_swap or str(swap.DATA) in p["mountpoints"]
                or (p["partlabel"] == "K3S-DATA" and p["size"] == TOTAL_MIB * MIB)):
            reusable.append((p, swap_path))
    if len(reusable) > 1 or partitions_with_swap and not reusable:
        raise ValueError("existing swap has no unique ext4 data partition")

    # Repeat the complete device/boot checks after probing and before any write.
    if disk != read_disk(check_role()) or whole.resolve() != Path(disk["name"]) or (sys_disk / "diskseq").read_text() != sequence:
        raise ValueError("USB topology changed during selection")
    active_mount = subprocess.run(["findmnt", "-rn", "-M", str(swap.DATA), "-o", "SOURCE"], capture_output=True, text=True)
    if active_mount.returncode not in (0, 1):
        raise ValueError("cannot identify current data mount")
    if active_mount.returncode == 0 and (not reusable or Path(active_mount.stdout.strip()).resolve() != Path(reusable[0][0]["name"])):
        raise ValueError("data mount is backed by another device")
    if reusable:
        part, swap_path = reusable[0]
        device = str(by_id(part["name"], partition=True))
        action = "reused"
    else:
        if any(any(p["mountpoints"]) for p in parts):
            raise ValueError("refusing to initialize a mounted partition")
        if any((sys_disk / "holders").iterdir()):
            raise ValueError("USB disk has active holders")
        subprocess.run(["sfdisk", "--lock=yes", "--wipe", "always", "--wipe-partitions", "always", str(whole)],
                       input=f"label: gpt\nsize={TOTAL_MIB}MiB, name=K3S-DATA\n",
                       text=True, check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["udevadm", "settle"], check=True)
        device = str(whole) + "-part1"
        swap.prepare_partition(device, TOTAL_MIB)
        swap_path = None
        action = "initialized"
    if active_mount.returncode == 1:
        swap.DATA.mkdir(parents=True, exist_ok=True)
        subprocess.run(["mount", "-t", "ext4", "-o", "noatime,lazytime,errors=remount-ro", device, str(swap.DATA)], check=True)
    if swap_path and swap_path != swap.SWAPFILE:
        legacy = str(swap.DATA / swap_path)
        if legacy not in swap.output("swapon", "--noheadings", "--raw", "--show=NAME").splitlines():
            subprocess.run(["swapon", "--priority", "10", legacy], check=True)
    result = swap.ensure_swap(device, SWAP_MIB, False)
    return {"device": device, "data": action, "swap": result}


if __name__ == "__main__":
    try:
        with open("/run/k3s-usb-ssd-prepare.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            profile = Path("/etc/homecluster/wifi-iscsi.json")
            if profile.is_file():
                from wifi_hybrid_storage import prepare
                result = prepare(json.loads(profile.read_text()))
            else:
                result = reconcile()
            print(json.dumps(result))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Wi-Fi USB data disk: {error}") from error
