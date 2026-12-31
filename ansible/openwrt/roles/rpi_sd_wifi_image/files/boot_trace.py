"""Bounded boot diagnostics with allow-listed wpa_supplicant control events."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import socket
import time

from wifi_config import atomic_write

TRACE_LIMIT = 6144
STATES = frozenset("""
DISCONNECTED INTERFACE_DISABLED INACTIVE SCANNING AUTHENTICATING ASSOCIATING
ASSOCIATED 4WAY_HANDSHAKE GROUP_HANDSHAKE COMPLETED
""".split())
EVENTS = frozenset("""
CONNECTED DISCONNECTED AUTH-REJECT ASSOC-REJECT NETWORK-NOT-FOUND
SSID-TEMP-DISABLED SSID-REENABLED SCAN-FAILED
""".split())
DISABLE_REASONS = frozenset(["WRONG_KEY", "AUTH_FAILED", "CONN_FAILED", "NO_SUITABLE_NETWORK"])


def control_event(data):
    """Discard identifiers, quoted strings, free text and unknown events."""
    match = re.match(rb'^<[0-9]+>CTRL-EVENT-([A-Z-]+)(?: |$)', data)
    if not match:
        return None
    name = match[1].decode('ascii')
    if name not in EVENTS:
        return None
    fields = {'event': name}
    if name in {'DISCONNECTED', 'AUTH-REJECT', 'ASSOC-REJECT'}:
        for key in ('reason', 'status_code', 'locally_generated'):
            number = re.search(rb'(?:^| )' + key.encode() + rb'=([0-9]{1,5})(?= |$)', data)
            if number:
                fields[key] = int(number[1])
    if name == 'SSID-TEMP-DISABLED':
        # The final field is supplied by the daemon, after the quoted SSID.
        reason = data.rsplit(b' reason=', 1)[-1].strip().decode('ascii', errors='replace')
        if reason in DISABLE_REASONS:
            fields['reason'] = reason
    return fields


def regulatory_countries(output, phy_index):
    """Return only the global domain and the domain for the boot interface."""
    scope = None
    countries = {}
    for line in output.splitlines():
        line = line.strip()
        if line == 'global':
            scope = 'global_country'
        elif line.startswith('phy#'):
            match = re.fullmatch(r'phy#(\d+)(?:\s+.*)?', line)
            scope = 'phy_country' if match and match[1] == phy_index else None
        elif scope:
            match = re.fullmatch(r'country ([A-Z]{2}|[0-9]{2}):.*', line)
            if match:
                countries[scope] = match[1]
                scope = None
    return countries


class BootTrace:
    def __init__(self, directory, image_id, boot_id):
        self.path = Path(directory) / 'boot-trace.json'
        self.document = {'image_id': image_id, 'boot_id': boot_id, 'events': []}
        self.dirty = False
        self.last_write = 0.0
        try:
            with self.path.open('rb') as source:
                old = json.loads(source.read(TRACE_LIMIT + 1))
            if old['boot_id'] == boot_id and old['image_id'] == image_id and isinstance(old['events'], list):
                self.document['events'] = old['events']
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def record(self, **fields):
        self.document['events'].append({'ms': int(time.monotonic() * 1000), **fields})
        self.dirty = True
        # Bound memory even when many control messages arrive between writes.
        if len(self.document['events']) > 128:
            del self.document['events'][1]

    def flush(self, force=False):
        if not self.dirty or (not force and time.monotonic() - self.last_write < 10):
            return
        self.last_write = time.monotonic()
        events = self.document['events']
        while True:
            content = json.dumps(self.document, separators=(',', ':')) + '\n'
            if len(content.encode()) <= TRACE_LIMIT:
                break
            del events[1]
        try:
            atomic_write(self.path, content)
            self.dirty = False
        except OSError:
            pass  # Diagnostics must not prevent root selection.

    @contextmanager
    def step(self, name):
        self.record(step=name, phase='start')
        self.flush(force=True)
        try:
            yield
        except Exception:
            self.record(step=name, phase='failed')
            raise
        else:
            self.record(step=name, phase='done')
        finally:
            self.flush(force=True)


class AssociationMonitor:
    """Subscribe through the shared control socket throughout initial association."""
    def __init__(self, control, trace):
        self.control = Path(control)
        self.local = self.control.parent.parent / ('wifi-monitor-' + str(os.getpid()))
        self.trace = trace
        self.client = None
        self.server_inode = None
        self.last_state = None
        self.attached = False

    def close(self):
        if self.client is not None:
            self.client.close()
            self.client = None
            try:
                self.local.unlink(missing_ok=True)
            except OSError:
                pass
        self.attached = False

    def poll(self):
        try:
            inode = self.control.stat().st_ino
            if self.client is None or self.server_inode != inode:
                self.close()
                self.client = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
                self.client.setblocking(False)
                self.local.unlink(missing_ok=True)
                self.client.bind(str(self.local))
                self.client.connect(str(self.control))
                self.client.send(b'ATTACH')
                self.server_inode = inode
            for _ in range(64):
                data = self.client.recv(4096)
                if data.strip() == b'OK':
                    self.attached = True
                    self.trace.record(monitor='attached')
                elif data.strip() == b'FAIL':
                    self.close()
                    return
                else:
                    fields = control_event(data)
                    if fields:
                        self.trace.record(**fields)
        except BlockingIOError:
            pass
        except OSError:
            self.close()

    def status(self, lines):
        self.poll()
        state = next((line[10:] for line in lines if line.startswith('wpa_state=')), None)
        if state in STATES and state != self.last_state:
            self.trace.record(wpa_state=state)
            self.last_state = state
        self.trace.flush()
        return state == 'COMPLETED'

    def __enter__(self):
        self.poll()
        return self

    def __exit__(self, *exc):
        self.poll()
        if not self.attached:
            self.trace.record(monitor='unavailable')
        self.close()
        self.trace.flush(force=True)
