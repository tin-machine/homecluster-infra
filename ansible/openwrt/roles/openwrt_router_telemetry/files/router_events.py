"""Send a bounded set of router health events as RFC5424 over a tailnet TCP peer."""
import datetime
import ipaddress
import os
import re
import selectors
import socket
import subprocess
import sys
import time

EVENTS = {"heartbeat", "link-up", "link-down", "service-failure"}
LINK = re.compile(rb"\bdaemon\.notice netifd: (?:Interface '[^']+' (?:has link connectivity|is now up)|Network device '[^']+' link is up)")
DOWN = re.compile(rb"\bdaemon\.notice netifd: (?:Interface '[^']+' (?:has link connectivity loss|has lost the connection|is now down)|Network device '[^']+' link is down)")
FAIL = re.compile(rb"\bdaemon\.(?:err|crit|alert|emerg) procd: ")


def classify(line):
    # Only the emitting daemon and the fixed event class can reach the network.
    header = line.split(b": ", 1)[0]
    if b"netifd" in header:
        if DOWN.search(line):
            return "link-down"
        if LINK.search(line):
            return "link-up"
    if b"procd" in header and FAIL.search(line):
        return "service-failure"
    return None


def frame(event, stamp):
    if event not in EVENTS:
        raise ValueError("unexpected event")
    return f"<134>1 {stamp} router router-health - - - {event}\n".encode()


def send(host, port, event):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        with socket.create_connection((host, port), timeout=2) as peer:
            peer.sendall(frame(event, stamp))
    except OSError:
        pass  # Loss on disconnect is expected; the next heartbeat shows recovery.


def main(host, port):
    if ipaddress.ip_address(host) not in ipaddress.ip_network("100.64.0.0/10"):
        raise ValueError("expected tailnet IPv4 destination")
    with subprocess.Popen(["logread", "-l", "1", "-f"], stdout=subprocess.PIPE) as logs:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(logs.stdout, selectors.EVENT_READ)
                pending = b""
                heartbeat = 0
                while True:
                    now = time.monotonic()
                    if now >= heartbeat:
                        send(host, port, "heartbeat")
                        heartbeat = now + 60
                    if not selector.select(max(0, heartbeat - time.monotonic())):
                        continue
                    block = os.read(logs.stdout.fileno(), 8192)
                    if not block:
                        return
                    lines = (pending + block).split(b"\n")
                    pending = lines.pop()[-8192:]
                    for line in lines:
                        event = classify(line)
                        if event:
                            send(host, port, event)
        finally:
            logs.terminate()


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]))
