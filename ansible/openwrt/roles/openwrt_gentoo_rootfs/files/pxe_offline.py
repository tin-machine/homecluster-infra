#!/usr/bin/env python3
"""Prepare and consume a locked, boot-local Ansible dependency set for pinned PXE."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import yaml


def digest(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"missing or unsafe file: {path.name}")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_lock(lock, play):
    data = json.loads(lock.read_text())
    requirements = play / "requirements.yml"
    if data["schema"] != 1 or digest(requirements) != data["requirements_sha256"]:
        raise ValueError("offline lock does not match requirements.yml")
    wanted = yaml.safe_load(requirements.read_text())
    entries = data["artifacts"]
    if len({a["file"] for a in entries}) != len(entries):
        raise ValueError("duplicate offline archive")
    for a in entries:
        if not re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", a["name"]):
            raise ValueError("invalid offline name")
        if not re.fullmatch(r"v?\d+\.\d+\.\d+", a["version"]):
            raise ValueError("invalid offline version")
        if a["file"] != f"{a['name']}-{a['version']}.tar.gz" or not re.fullmatch("[0-9a-f]{64}", a["sha256"]):
            raise ValueError("invalid offline archive")
        if a["kind"] not in {"roles", "collections", "transitive"}:
            raise ValueError("invalid offline kind")
    if len({a["name"] for a in entries}) != len(entries):
        raise ValueError("duplicate offline dependency")
    for k in ("roles", "collections"):
        if {a["name"]: a["version"] for a in entries if a["kind"] == k} != {
            a["name"]: a["version"] for a in wanted[k]
        }:
            raise ValueError(f"offline {k} differ from requirements")
    return entries


def verify(entries, bundle):
    for a in entries:
        if digest(bundle / a["file"]) != a["sha256"]:
            raise ValueError(f"checksum mismatch: {a['name']}")


def installed(entries, play):
    for a in entries:
        if a["kind"] == "roles":
            meta = play / "roles" / a["name"] / "meta/.galaxy_install_info"
            version = yaml.safe_load(meta.read_text())["version"]
        else:
            root = Path.home() / ".ansible/collections/ansible_collections"
            meta = root.joinpath(*a["name"].split("."), "MANIFEST.json")
            info = json.loads(meta.read_text())["collection_info"]
            if f"{info['namespace']}.{info['name']}" != a["name"]:
                raise ValueError("installed collection identity mismatch")
            version = info["version"]
        if version != a["version"]:
            raise ValueError(f"installed version mismatch: {a['name']}")


def install(entries, play, bundle):
    verify(entries, bundle)
    roles = []
    collections = []
    for a in entries:
        path = str(bundle / a["file"])
        if a["kind"] == "roles":
            roles.append(dict(name=a["name"], version=a["version"], src=path))
        else:
            collections.append(path)
    galaxy = "/usr/bin/ansible-galaxy"
    with tempfile.TemporaryDirectory() as tmp:
        req = Path(tmp) / "roles.yml"
        req.write_text(json.dumps({"roles": roles}))
        subprocess.run([galaxy, "role", "install", "--no-deps", "--force", "-r", req,
                        "-p", play / "roles"], env=dict(os.environ, HOME=tmp), check=True)
    subprocess.run([galaxy, "collection", "install", "--offline", "--force",
                    "-p", Path.home() / ".ansible/collections", *collections], check=True)
    installed(entries, play)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["verify", "install", "check", "cache"])
    parser.add_argument("play", type=Path)
    parser.add_argument("bundle", type=Path, nargs="?")
    args = parser.parse_args()
    play = args.play.resolve()
    lock = Path(__file__).with_name("pxe-offline.lock.json")
    entries = read_lock(lock, play)
    if args.action == "check":
        installed(entries, play)
    elif args.action == "cache":
        bundle = Path.home() / ".local/share/pxe-ansible" / digest(lock)
        verify(entries, bundle)
        print(json.dumps({"path": str(bundle), "artifacts": entries}))
    elif args.action == "verify":
        verify(entries, args.bundle.resolve())
    else:
        install(entries, play, args.bundle.resolve())


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(f"PXE offline dependencies: {exc}")
