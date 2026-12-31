#!/usr/bin/env python3
"""Ensure an explicitly enrolled USB data disk supplies host swap."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

DATA = Path("/var/lib/rancher/k3s")
SWAPFILE = Path("local-swap/swapfile")
USB_PARTITION = re.compile(r"/dev/disk/by-id/usb-[^/\s]+-part[1-9][0-9]*")


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def usb_layout(device):
    if not USB_PARTITION.fullmatch(device):
        raise ValueError("expected the registered USB partition by-id")
    whole = Path(device.rsplit("-part", 1)[0])
    info = json.loads(output("lsblk", "-Jbpo",
                             "NAME,TYPE,TRAN,FSTYPE,RO,MOUNTPOINTS,PARTLABEL,SIZE", str(whole)))
    disk, = info["blockdevices"]
    if disk["type"] != "disk" or disk["tran"] != "usb" or disk["ro"]:
        raise ValueError("expected a writable USB disk")
    return whole, disk


def signatures(path):
    return {s["type"] for s in json.loads(
        output("wipefs", "--json", "--output", "TYPE", str(path))
    )["signatures"]}


def prepare_partition(device, size_mib):
    whole, disk = usb_layout(device)
    part = Path(device)
    children = disk.get("children", [])
    if not children:
        if (part.exists() or device != str(whole) + "-part1" or disk["fstype"]
                or any(disk["mountpoints"]) or signatures(whole)):
            raise ValueError("automatic partitioning requires a blank enrolled USB disk")
        if disk["size"] < (size_mib + 2) * 1024 * 1024:
            raise ValueError("insufficient space for the requested data partition")
        subprocess.run(["sfdisk", "--lock=yes", "--wipe", "never", "--wipe-partitions",
                        "never", str(whole)], input=f"label: gpt\nsize={size_mib}MiB, name=K3S-DATA\n",
                       text=True, check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["udevadm", "settle"], check=True)
        whole, disk = usb_layout(device)
        children = disk.get("children", [])

    target = part.resolve(strict=True)
    entry, = [p for p in children if p["type"] == "part" and Path(p["name"]) == target]
    types = signatures(part)
    if types == {"ext4"}:
        return "existing"
    # Resume an interrupted first boot only on the partition prepared above.
    if (types or len(children) != 1 or entry["partlabel"] != "K3S-DATA"
            or device != str(whole) + "-part1" or entry["size"] != size_mib * 1024 * 1024
            or entry["ro"] or any(entry["mountpoints"]) or entry.get("children")):
        raise ValueError("existing USB partition is not a prepared empty data partition")
    subprocess.run(["mkfs.ext4", "-q", "-E", "nodiscard", "-L", "K3S_DATA", str(part)],
                   check=True)
    return "initialized"


def choose_swap(partitions, active, data, canonical):
    for path in active:
        if path in partitions or (path.is_file() and path.stat().st_dev == data.st_dev):
            return "active", path
    if partitions:
        return "activate", partitions[0]
    if canonical.is_symlink():
        raise ValueError("unexpected swapfile symlink")
    if canonical.exists():
        st = canonical.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_dev != data.st_dev or st.st_uid != 0 or st.st_mode & 0o077:
            raise ValueError("unexpected existing swapfile ownership, mode or filesystem")
        if output("blkid", "-p", "-s", "TYPE", "-o", "value", str(canonical)) != "swap":
            raise ValueError("existing file has no swap signature")
        return "activate", canonical
    return "create", canonical


def create_swapfile(path, size_mib):
    # Publish a fully allocated swapfile with a valid signature in one step.
    # A competing file at the final name is never replaced.
    path.parent.mkdir(mode=0o700, exist_ok=True)
    pending = path.with_name(".homecluster-swapfile.pending")
    fd = os.open(pending, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077 or st.st_nlink != 1:
            raise ValueError("unsafe pending swapfile")
        os.ftruncate(fd, 0)
        os.posix_fallocate(fd, 0, size_mib * 1024 * 1024)
        subprocess.run(["mkswap", str(pending)], check=True, stdout=subprocess.DEVNULL)
        os.fsync(fd)
        os.link(pending, path)
        pending.unlink()
    finally:
        os.close(fd)


def ensure_swap(device, size_mib, inspect_only):
    _, disk = usb_layout(device)
    part = Path(device).resolve(strict=True)
    parts = [Path(p["name"]) for p in disk.get("children", []) if p["type"] == "part"]
    if part not in parts:
        raise ValueError("enrolled partition is not a child of the USB disk")
    partitions = [Path(p["name"]) for p in disk["children"]
                  if p["type"] == "part" and p["fstype"] == "swap"]
    if output("findmnt", "-nro", "FSTYPE", "--mountpoint", str(DATA)) != "ext4":
        raise ValueError("expected ext4 at the exact data mountpoint")
    with open_dir(DATA) as directory:
        fcntl.flock(directory, fcntl.LOCK_SH if inspect_only else fcntl.LOCK_EX)
        data = os.fstat(directory)
        if data.st_dev != part.stat().st_rdev:
            raise ValueError("data mount does not match the enrolled USB partition")
        path = DATA / SWAPFILE
        if path.parent.exists() or path.parent.is_symlink():
            parent = path.parent.lstat()
            if not stat.S_ISDIR(parent.st_mode) or parent.st_dev != data.st_dev or parent.st_uid != 0 or parent.st_mode & 0o022:
                raise ValueError("unsafe swap directory")
        active = [Path(p) for p in output("swapon", "--noheadings", "--raw", "--show=NAME").splitlines()]
        action, target = choose_swap(partitions, active, data, path)
        if inspect_only or action == "active":
            return action
        if action == "create":
            create_swapfile(target, size_mib)
        subprocess.run(["swapon", "--priority", "10", str(target)], check=True)
        return action


@contextmanager
def open_dir(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield fd
    finally:
        os.close(fd)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("device")
    parser.add_argument("--size-mib", type=int, default=2048)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--inspect", action="store_true")
    mode.add_argument("--prepare", action="store_true")
    args = parser.parse_args()
    if args.size_mib <= 0:
        parser.error("size must be positive")
    try:
        if args.prepare:
            # Serialize partition creation and signature checks across concurrent pulls.
            with open("/run/k3s-usb-ssd-prepare.lock", "a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                print(prepare_partition(args.device, args.size_mib))
        else:
            print(ensure_swap(args.device, args.size_mib, args.inspect))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"USB data disk: {error}")
