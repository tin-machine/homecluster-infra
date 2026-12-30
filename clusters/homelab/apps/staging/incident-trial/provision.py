"""Provision the isolated Grafana trial using the verified staging Kubernetes API."""
import argparse
import base64
import json
from pathlib import Path
import re
import subprocess
import urllib.error
import urllib.request


def provision(kubeconfig, expected_uid):
    kube = ["kubectl", "--kubeconfig", kubeconfig, "-n", "observability-stg"]
    uid = subprocess.check_output(kube + ["get", "ns", "kube-system", "-o", "jsonpath={.metadata.uid}"], text=True)
    if not expected_uid or uid != expected_uid:
        raise ValueError("staging namespace identity mismatch")
    spec = json.loads(Path(__file__).with_name("grafana.json").read_text())
    secret = json.loads(subprocess.check_output(kube + ["get", "secret", "stg-grafana-admin", "-o", "json"]))["data"]
    credentials = b":".join(base64.b64decode(secret[key]) for key in ("admin-user", "admin-password"))
    token = base64.b64encode(credentials).decode()
    forward = subprocess.Popen(kube + ["--request-timeout=15s", "port-forward", "--address", "127.0.0.1",
                                       "svc/stg-grafana", ":80"], stdout=subprocess.PIPE, text=True)
    try:
        line = forward.stdout.readline()
        port = re.fullmatch(r"Forwarding from 127\.0\.0\.1:(\d+) -> \d+\s*", line)
        if not port:
            raise RuntimeError("Grafana port forward unavailable")
        base = "http://127.0.0.1:" + port[1]

        def request(method, path, payload=None):
            req = urllib.request.Request(base + path, method=method,
                data=json.dumps(payload).encode() if payload is not None else None,
                headers={"Authorization": "Basic " + token, "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as response:
                return json.loads(response.read() or b"{}")

        def existing(path):
            try:
                return request("GET", path)
            except urllib.error.HTTPError as err:
                if err.code == 404:
                    return None
                raise

        folder = spec["folder"]
        found = existing("/api/folders/" + folder["uid"])
        if found is None:
            request("POST", "/api/folders", folder)
        elif found.get("title") != folder["title"]:
            raise ValueError("folder UID collision")

        api = "/api/v1/provisioning/"
        contact = spec["contact"]
        contacts = request("GET", api + "contact-points")
        matching = [c for c in contacts if c["uid"] == contact["uid"] or c["name"] == contact["name"]]
        if not matching:
            request("POST", api + "contact-points", contact)
        elif len(matching) != 1 or any(matching[0].get(k) != contact[k] for k in ("uid", "name", "type")):
            raise ValueError("contact point collision")
        elif matching[0]["settings"].get("url") != contact["settings"]["url"]:
            raise ValueError("contact point URL changed")

        rule = spec["rule"]
        path = api + "alert-rules"
        found = existing(path + "/" + rule["uid"])
        if found is None:
            request("POST", path, rule)
        elif found["folderUID"] == folder["uid"] and found["title"] == rule["title"]:
            request("PUT", path + "/" + rule["uid"], rule)
        else:
            raise ValueError("rule UID collision")
        actual = request("GET", path + "/" + rule["uid"])
        if actual["notification_settings"]["receiver"] != contact["name"]:
            raise ValueError("unexpected receiver")
        print("staging rule and webhook provisioned:", actual["uid"])
    finally:
        forward.terminate()
        forward.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kubeconfig", required=True)
    parser.add_argument("--expected-staging-uid", required=True)
    args = parser.parse_args()
    provision(args.kubeconfig, args.expected_staging_uid)
