"""Small JSON state files the web page reads: last plan run, command history,
and a cached year of Hebcal times. Nothing secret is stored here."""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Optional

STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "sabbath-mode"
HISTORY_MAX = 200


def _path(name: str) -> Path:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    return STATE_DIR / name


def read(name: str, default=None):
    p = STATE_DIR / name
    try:
        return json.loads(p.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write(name: str, data) -> None:
    p = _path(name)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, default=str))
    os.replace(tmp, p)


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def record_command(action: str, outcome: str, detail: str = "") -> None:
    """outcome: ok | failed | skipped | dry-run"""
    hist = read("commands.json", [])
    hist.append({"at": now_iso(), "action": action, "outcome": outcome, "detail": detail})
    write("commands.json", hist[-HISTORY_MAX:])


def record_plan(result: str, events: list, inside: Optional[str] = None, error: str = "") -> None:
    write("last-plan.json", {"at": now_iso(), "result": result, "inside": inside,
                             "events": events, "error": error})


def record_watch(entry: dict) -> None:
    """Every run updates `last`; runs inside a watch period also go in `history`."""
    doc = read("watch.json", {}) or {}
    entry = {"at": now_iso(), **entry}
    doc["last"] = entry
    if entry.get("result") != "idle":
        doc["history"] = (doc.get("history", []) + [entry])[-HISTORY_MAX:]
    write("watch.json", doc)
