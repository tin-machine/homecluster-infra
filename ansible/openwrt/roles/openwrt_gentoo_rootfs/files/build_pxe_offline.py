#!/usr/bin/env python3
"""Build a candidate lock and local archives from reviewed Git commits, without Galaxy."""
import argparse
import gzip
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile

import yaml

from pxe_offline import digest, read_lock, verify


def normalize(src, dest):
    # Galaxy embeds local mtimes and owner IDs. Keep the collection manifests intact.
    with tarfile.open(src) as incoming, dest.open("xb") as raw, gzip.GzipFile(
        fileobj=raw, filename="", mode="wb", mtime=0
    ) as gz, tarfile.open(fileobj=gz, mode="w") as out:
        for member in sorted(incoming, key=lambda m: m.name):
            member.uid = member.gid = member.mtime = 0
            member.uname = member.gname = ""
            member.pax_headers = {}
            out.addfile(member, incoming.extractfile(member) if member.isfile() else None)


def build(sources, lock, output, play):
    data = json.loads(lock.read_text())
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    data["requirements_sha256"] = digest(play / "requirements.yml")
    data["builder"] = subprocess.check_output(["ansible-galaxy", "--version"], text=True).splitlines()[0]
    for entry in data["artifacts"]:
        name, version = entry["name"], entry["version"]
        repo = sources / entry["repository"].split("/")[-1]
        rev = entry["commit"]
        if subprocess.check_output(["git", "-C", repo, "rev-parse", "--verify", f"{rev}^{{commit}}"],
                                   text=True).strip() != rev:
            raise ValueError(f"expected full commit: {name}")
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "source.tar"
            subprocess.run(["git", "-C", repo, "archive", "--prefix=source/", "-o", src, rev], check=True)
            with tarfile.open(src) as archive:
                archive.extractall(tmp, filter="data")
            tree = Path(tmp) / "source"
            if entry["kind"] == "roles":
                if yaml.safe_load((tree / "meta/main.yml").read_text()).get("dependencies"):
                    raise ValueError("lock role dependencies before building")
            else:
                meta = yaml.safe_load((tree / "galaxy.yml").read_text())
                if (f"{meta['namespace']}.{meta['name']}", meta["version"]) != (name, version):
                    raise ValueError(f"source version mismatch: {name}")
                subprocess.run(["ansible-galaxy", "collection", "build", tree, "--output-path", tmp], check=True)
                src, = Path(tmp).glob("*.tar.gz")
            entry["file"] = f"{name}-{version}.tar.gz"
            dest = output / entry["file"]
            normalize(src, dest)
            entry["sha256"] = digest(dest)
    candidate = output / lock.name
    candidate.write_text(json.dumps(data, indent=2) + "\n")
    verify(read_lock(candidate, play), output)
    print(f"candidate: {candidate} sha256={digest(candidate)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.sources, Path(__file__).with_name("pxe-offline.lock.json"),
          args.output, Path(__file__).resolve().parents[4] / "arm64")
