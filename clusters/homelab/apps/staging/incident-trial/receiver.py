"""Staging-only dry run of the Grafana/Alertmanager incident lifecycle."""
import datetime as dt
import json
import logging
import os
import re
from pathlib import Path
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen

UTC = dt.timezone.utc
RULE = "TelemetryScrapeUnavailable"
LEGACY_KEY = "staging/observability/telemetry/scrape"


def target_binding(raw):
    if raw is None:
        return LEGACY_KEY, ""
    row = json.loads(raw)
    fields = ("site", "environment", "subject", "signal")
    if not all(isinstance(row.get(k), str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", row[k]) for k in fields):
        raise ValueError("invalid catalog subject")
    if (row["environment"], row["subject"], row["signal"], row.get("uptime")) != ("staging", "telemetry", "scrape", "always"):
        raise ValueError("unexpected trial subject")
    host = row.get("inventory_host")
    if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", host):
        raise ValueError("invalid catalog host")
    return "/".join(row[k] for k in fields), host


KEY, DEVICE = target_binding(os.getenv("INCIDENT_TARGET_JSON"))
TARGET = "stg のテレメトリ収集"
STATE_TEXT = {"firing": "取得失敗", "resolved": "取得再開"}
DB = os.environ.get("INCIDENT_DB", "/var/lib/incident/trial.db")


def timestamp(value):
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.year < 2000:
        raise ValueError("invalid alert timestamp")
    return parsed.astimezone(UTC).isoformat(timespec="microseconds")


def events(payload):
    alerts = payload["alerts"]
    if not isinstance(alerts, list) or len(alerts) > 64:
        raise ValueError("invalid alert batch")
    result = set()
    for alert in alerts:
        labels = alert["labels"]
        if labels.get("alertname") != RULE or labels.get("environment") != "staging":
            continue
        state = alert["status"]
        if state not in STATE_TEXT:
            raise ValueError("unknown alert state")
        start = timestamp(alert["startsAt"])
        end = timestamp(alert["endsAt"]) if state == "resolved" else start
        if end < start:
            raise ValueError("invalid resolution")
        result.add((start, state, end))
    return sorted(result)


def draft(state, endpoint):
    fallback = {"issue": f"{TARGET}で{STATE_TEXT[state]}を観測しました。",
                "slack": f"{TARGET}：{STATE_TEXT[state]}"}
    if not endpoint:
        return fallback, "template"
    facts = {"対象": TARGET, "観測": STATE_TEXT[state]}
    request = {"messages": [
        {"role": "system", "content": "短い日本語で要約。JSON の issue と slack は各20字程度。例：{\"issue\":\"収集の再開を確認。\",\"slack\":\"収集再開\"}。入力の観測事実に従う。"},
        {"role": "user", "content": json.dumps(facts, ensure_ascii=False)}],
        "temperature": 0, "max_tokens": 100, "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_schema", "json_schema": {"name": "drafts", "schema": {
            "type": "object", "properties": {key: {"type": "string"} for key in fallback},
            "required": list(fallback), "additionalProperties": False}}}}
    try:
        req = Request(endpoint, data=json.dumps(request).encode(),
                      headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=75) as response:
            body = json.loads(response.read(32768))
        fields = json.loads(body["choices"][0]["message"]["content"])
        if set(fields) != set(fallback) or not all(isinstance(v, str) and 0 < len(v.strip()) <= 240
                and not any(marker in v for marker in ("@", "<", "://")) for v in fields.values()):
            raise ValueError("invalid generated draft")
        return fields, "local-llm"
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return fallback, "template"


def initialize(path):
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS incidents(
              id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE,
              episode TEXT NOT NULL, state TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(
              incident_id INTEGER NOT NULL REFERENCES incidents(id), episode TEXT NOT NULL,
              state TEXT NOT NULL, observed_at TEXT NOT NULL, action TEXT NOT NULL,
              issue TEXT NOT NULL, slack TEXT NOT NULL, writer TEXT NOT NULL,
              UNIQUE(incident_id, episode, state));
        """)
        if "device" not in {r[1] for r in db.execute("PRAGMA table_info(events)")}:
            db.execute("ALTER TABLE events ADD COLUMN device TEXT NOT NULL DEFAULT ''")
        if KEY != LEGACY_KEY:
            db.execute("UPDATE incidents SET key=? WHERE key=?", (KEY, LEGACY_KEY))
        elif db.execute("SELECT 1 FROM incidents WHERE key != ?", (LEGACY_KEY,)).fetchone():
            raise ValueError("restore the inventory binding before starting this receiver")


def receive(path, payload, endpoint=None):
    batch = events(payload)
    inserted = 0
    with sqlite3.connect(path, timeout=25) as db:
        db.execute("BEGIN IMMEDIATE")
        for start, state, observed in batch:
            previous = db.execute("SELECT id,episode,state FROM incidents WHERE key=?", (KEY,)).fetchone()
            if previous:
                ref, episode, old_state = previous
                if start < episode or (start == episode and (state == old_state or old_state == "resolved")):
                    continue
                has_issue = db.execute(
                    "SELECT 1 FROM events WHERE incident_id=? AND action='create' LIMIT 1", (ref,)
                ).fetchone()
                if state == "resolved":
                    action = "resolve" if has_issue else "record-resolution"
                elif not has_issue:
                    action = "create"
                else:
                    action = "reopen" if old_state == "resolved" else "update"
                db.execute("UPDATE incidents SET episode=?,state=? WHERE id=?", (start, state, ref))
            else:
                ref = db.execute("INSERT INTO incidents(key,episode,state) VALUES(?,?,?)",
                                 (KEY, start, state)).lastrowid
                # A resolution can arrive before the initial firing. Keep a tombstone.
                action = "record-resolution" if state == "resolved" else "create"
            fields, writer = draft(state, None)
            if endpoint:
                writer = "pending"
            db.execute("INSERT INTO events(incident_id,episode,state,observed_at,action,issue,slack,writer,device) VALUES(?,?,?,?,?,?,?,?,?)",
                       (ref, start, state, observed, action, fields["issue"], fields["slack"], writer, DEVICE))
            inserted += 1
    return inserted


def generate_next(path, endpoint):
    # Only one worker runs in this single-replica Deployment. No database lock
    # is held during inference, and pending drafts survive a process restart.
    with sqlite3.connect(path) as db:
        row = db.execute("SELECT rowid,state FROM events WHERE writer='pending' ORDER BY rowid LIMIT 1").fetchone()
        if row is None:
            return False
        fields, writer = draft(row[1], endpoint)
        db.execute("UPDATE events SET issue=?,slack=?,writer=? WHERE rowid=? AND writer='pending'",
                   (fields["issue"], fields["slack"], writer, row[0]))
    return True


def generate_drafts():
    while True:
        try:
            if generate_next(DB, os.getenv("LOCAL_CHAT_URL")):
                continue
        except sqlite3.Error:
            logging.exception("Unable to update draft")
        time.sleep(2)


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200 if self.path == "/healthz" else 404)
        self.end_headers()

    def do_POST(self):
        if self.path != "/alerts":
            return self.send_error(404)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 131072:
                return self.send_error(413)
            added = receive(DB, json.loads(self.rfile.read(length)), os.getenv("LOCAL_CHAT_URL"))
        except (KeyError, ValueError, TypeError, AttributeError):
            return self.send_error(400, "Invalid alert batch")
        except sqlite3.Error:
            logging.exception("Incident storage unavailable")
            return self.send_error(503)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"mode": "dry-run", "recorded": added}).encode())


if __name__ == "__main__":
    if sys.argv[1:] == ["summary"]:
        with sqlite3.connect(Path(DB).resolve().as_uri() + "?mode=ro", uri=True) as db:
            print(json.dumps(db.execute("SELECT action,writer,count(*) FROM events GROUP BY action,writer").fetchall()))
    else:
        initialize(DB)
        threading.Thread(target=generate_drafts, daemon=True).start()
        ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
