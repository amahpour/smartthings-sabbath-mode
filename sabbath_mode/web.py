"""Read-only web page: fridge status, scheduled timers, command history, and a
12-month calendar of the Hebcal times with the on/off times derived from them.

    sabbath-mode web --host 127.0.0.1 --port 8765

It never sends commands or changes timers. Stdlib only.
"""

from __future__ import annotations

import calendar
import datetime as dt
import html
import json
import logging
import os
import subprocess
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

from . import hebcal, oauth, smartthings, state, systemd
from .config import Config

log = logging.getLogger(__name__)
STATUS_TTL = 60
_status_cache: Dict[str, object] = {}


# ---------------------------------------------------------------- data

year_data = hebcal.year_data


def _access_token(cfg: Config) -> str:
    override = os.environ.get("SMARTTHINGS_ACCESS_TOKEN")
    if override:
        return override
    tok = oauth.load_tokens(cfg.token_file)
    if tok.access_valid_for() > 300:
        return tok.access_token        # don't rotate the refresh token on every page view
    return oauth.refresh(cfg.token_file).access_token


def fridge_status(cfg: Config) -> dict:
    if time.time() - float(_status_cache.get("at", 0)) < STATUS_TTL:
        return _status_cache["value"]  # type: ignore[return-value]
    try:
        st = smartthings.Client(_access_token(cfg)).sabbath_status(cfg.require_device(), cfg.component)
        val = {"ok": True, **st}
    except Exception as exc:  # show the problem on the page rather than crash
        val = {"ok": False, "error": str(exc)[:300]}
    _status_cache.update(at=time.time(), value=val)
    return val


def token_info(cfg: Config) -> dict:
    if os.environ.get("SMARTTHINGS_ACCESS_TOKEN"):
        return {"mode": "personal access token (testing)"}
    try:
        t = oauth.load_tokens(cfg.token_file)
    except Exception as exc:
        return {"mode": "missing", "error": str(exc)}
    return {"mode": "oauth", "refreshed": dt.datetime.fromtimestamp(t.refreshed_at).astimezone().isoformat(timespec="minutes"),
            "access_hours_left": round(t.access_valid_for() / 3600, 1)}


def installed_timers(cfg: Config) -> Dict[str, str]:
    """{unit name without suffix: 'active'|'inactive'|...}"""
    names = [p.stem for p in systemd.existing_units(cfg) if p.suffix == ".timer"]
    if not names:
        return {}
    cmd = ["systemctl"] + (["--user"] if cfg.systemd_scope == "user" else []) + ["is-active"] + [n + ".timer" for n in names]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.split()
    except (OSError, subprocess.SubprocessError):
        out = []
    return {n: (out[i] if i < len(out) else "unknown") for i, n in enumerate(names)}


def _unit_active(cfg: Config, unit: str) -> str:
    cmd = ["systemctl"] + (["--user"] if cfg.systemd_scope == "user" else []) + ["is-active", unit]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def build(cfg: Config) -> dict:
    cached = year_data(cfg)
    data = cached["data"]
    tz = ZoneInfo(data.get("location", {}).get("tzid") or "UTC")
    now = dt.datetime.now(tz)
    on_off = dt.timedelta(minutes=cfg.on_offset_minutes)
    off_off = dt.timedelta(minutes=cfg.off_offset_minutes)
    timers = installed_timers(cfg)

    rows = []
    for w in hebcal.windows(data, tz):
        if w.start is None or w.end + off_off < now - dt.timedelta(days=1):
            continue
        on_at, off_at = w.start - on_off, w.end + off_off
        on_name = f"{systemd.PREFIX}{on_at:%Y%m%d-%H%M}-on"
        off_name = f"{systemd.PREFIX}{off_at:%Y%m%d-%H%M}-off"
        rows.append({"label": w.label, "start": w.start, "end": w.end, "on": on_at, "off": off_at,
                     "candles": w.candle_times,
                     "on_timer": timers.get(on_name), "off_timer": timers.get(off_name),
                     "now": w.start - on_off <= now <= off_at})
    return {
        "now": now, "tz": tz, "location": data.get("location", {}).get("title", ""),
        "fetched": dt.datetime.fromtimestamp(cached["fetched"], tz),
        "items": data.get("items", []), "windows": rows, "timers": timers,
        "fridge": fridge_status(cfg), "token": token_info(cfg),
        "watch": state.read("watch.json", {}) or {}, "watch_timer": _unit_active(cfg, "sabbath-mode-watch.timer"),
        "last_plan": state.read("last-plan.json"), "commands": list(reversed(state.read("commands.json", [])))[:15],
    }


# ---------------------------------------------------------------- html

CSS = """
body{font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;background:#f6f5f2;color:#1d1d1f}
main{max-width:1100px;margin:0 auto;padding:24px}
h1{font-size:22px;margin:0 0 4px} h2{font-size:17px;margin:28px 0 10px}
.muted{color:#6b6b6b;font-size:13px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px;margin-top:16px}
.card{background:#fff;border:1px solid #e3e1dc;border-radius:10px;padding:12px 14px}
.card b{display:block;font-size:20px;margin-top:2px}
.on{color:#0a7d32}.off{color:#555}.bad{color:#b3261e}
table{border-collapse:collapse;width:100%;background:#fff;border:1px solid #e3e1dc;border-radius:10px;overflow:hidden}
th,td{padding:7px 10px;border-bottom:1px solid #eeece8;text-align:left;font-size:14px;white-space:nowrap}
th{background:#faf9f7;font-weight:600;font-size:13px;color:#555}
tr.cur td{background:#eef7f0}
.pill{display:inline-block;padding:1px 8px;border-radius:99px;font-size:12px;background:#eee}
.pill.ok{background:#dff3e4;color:#0a7d32}.pill.no{background:#f1f0ed;color:#777}.pill.err{background:#fbe2e0;color:#b3261e}
.months{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:12px}
.month{background:#fff;border:1px solid #e3e1dc;border-radius:10px;padding:10px}
.month h3{margin:0 0 6px;font-size:14px}
.month table{border:0} .month td,.month th{padding:2px;text-align:center;border:0;font-size:12px;height:30px;vertical-align:top}
.month td.w{background:#e6f0ff;border-radius:4px} .month td.today{outline:2px solid #1d1d1f;border-radius:4px}
.month small{display:block;font-size:9.5px;color:#3a5a8c;line-height:1.1}
"""


def _t(d: Optional[dt.datetime], fmt: str = "%a %b %-d, %-I:%M %p") -> str:
    return d.strftime(fmt) if d else "—"


def _pill(status: Optional[str]) -> str:
    if status == "active":
        return '<span class="pill ok">timer set</span>'
    if status:
        return f'<span class="pill err">{html.escape(status)}</span>'
    return '<span class="pill no">not yet</span>'


def _months(v: dict) -> str:
    tz, today = v["tz"], v["now"].date()
    shaded: Dict[dt.date, List[str]] = {}
    for w in v["windows"]:
        d = w["start"].date()
        while d <= w["end"].date():
            shaded.setdefault(d, [])
            d += dt.timedelta(days=1)
    notes: Dict[dt.date, List[str]] = {}
    for it in v["items"]:
        if it.get("category") in ("candles", "havdalah"):
            when = dt.datetime.fromisoformat(it["date"]).astimezone(tz)
            tag = "🕯" if it["category"] == "candles" else "✦"
            notes.setdefault(when.date(), []).append(f"{tag}{when:%-I:%M}")
    out = []
    y, m = today.year, today.month
    for _ in range(12):
        cal = calendar.Calendar(firstweekday=6)  # Sunday first
        rows = []
        for week in cal.monthdatescalendar(y, m):
            cells = []
            for d in week:
                if d.month != m:
                    cells.append("<td></td>")
                    continue
                cls = " ".join(c for c in ("w" if d in shaded else "", "today" if d == today else "") if c)
                note = "".join(f"<small>{html.escape(n)}</small>" for n in notes.get(d, []))
                cells.append(f'<td class="{cls}">{d.day}{note}</td>')
            rows.append("<tr>" + "".join(cells) + "</tr>")
        head = "".join(f"<th>{c}</th>" for c in "SMTWTFS")
        out.append(f'<div class="month"><h3>{calendar.month_name[m]} {y}</h3><table><tr>{head}</tr>{"".join(rows)}</table></div>')
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return '<div class="months">' + "".join(out) + "</div>"


def render(v: dict, cfg: Config) -> str:
    f = v["fridge"]
    if f.get("ok"):
        fridge = f'<b class="{"on" if f["value"] == "on" else "off"}">Sabbath mode {html.escape(str(f["value"]).upper())}</b>' \
                 f'<span class="muted">since {html.escape(str(f.get("timestamp", "")))}</span>'
    else:
        fridge = f'<b class="bad">unavailable</b><span class="muted">{html.escape(f.get("error", ""))}</span>'
    tk = v["token"]
    if tk["mode"] == "oauth":
        token = f'<b class="on">OAuth OK</b><span class="muted">rotated {html.escape(tk["refreshed"])}</span>'
    elif tk["mode"] == "missing":
        token = '<b class="bad">not set up</b><span class="muted">run <code>sabbath-mode setup</code></span>'
    else:
        token = f'<b>{html.escape(tk["mode"])}</b>'
    lp = v["last_plan"] or {}
    plan = (f'<b class="{"bad" if lp.get("result") == "failed" else "on"}">{html.escape(lp.get("result", "never run"))}</b>'
            f'<span class="muted">{html.escape(lp.get("at", ""))} {html.escape(lp.get("error", "") or "")}</span>')
    hav = f"{cfg.havdalah_minutes} min after sunset" if cfg.havdalah_minutes is not None else "tzeit (8.5°)"
    settings = (f'<b>{cfg.on_offset_minutes} min before / {cfg.off_offset_minutes} min after</b>'
                f'<span class="muted">candles {cfg.candle_minutes} min before sunset; Havdalah {hav}</span>')

    wd = v["watch"]
    last = wd.get("last") or {}
    if v["watch_timer"] != "active":
        watch = f'<b class="bad">timer {html.escape(v["watch_timer"])}</b><span class="muted">enable sabbath-mode-watch.timer</span>'
    elif not last:
        watch = '<b>armed</b><span class="muted">no checks yet</span>'
    else:
        res = last.get("result", "")
        cls = "bad" if res in ("error", "failed") else "on"
        text = {"idle": "armed, idle", "ok": f'checked: {last.get("actual", "")} ✓'}.get(res, res)
        watch = (f'<b class="{cls}">{html.escape(text)}</b>'
                 f'<span class="muted">last run {html.escape(last.get("at", ""))} · every :00 and :30</span>')
    watch_rows = "".join(
        f'<tr><td>{html.escape(c["at"])}</td><td>{html.escape(c.get("expected", ""))}</td>'
        f'<td>{html.escape(str(c.get("actual", "")))}</td>'
        f'<td><span class="pill {"ok" if c["result"] in ("ok", "corrected") else "err" if c["result"] in ("error", "failed") else "no"}">{html.escape(c["result"])}</span></td>'
        f'<td class="muted">{html.escape(c.get("detail", ""))}</td></tr>'
        for c in list(reversed(wd.get("history", [])))[:12]
    ) or '<tr><td colspan="5" class="muted">No checks during Shabbos/Yom Tov yet.</td></tr>'

    win_rows = []
    for w in v["windows"][:60]:
        win_rows.append(
            f'<tr class="{"cur" if w["now"] else ""}"><td>{html.escape(w["label"])}</td>'
            f'<td><b>{_t(w["on"])}</b><br>{_pill(w["on_timer"])}</td><td>{_t(w["start"])}</td>'
            f'<td>{_t(w["end"])}</td><td><b>{_t(w["off"])}</b><br>{_pill(w["off_timer"])}</td></tr>')
    cmd_rows = "".join(
        f'<tr><td>{html.escape(c["at"])}</td><td>{html.escape(c["action"])}</td>'
        f'<td><span class="pill {"ok" if c["outcome"] == "ok" else "err" if c["outcome"] == "failed" else "no"}">{html.escape(c["outcome"])}</span></td>'
        f'<td class="muted">{html.escape(c.get("detail", ""))}</td></tr>' for c in v["commands"]
    ) or '<tr><td colspan="4" class="muted">No commands have run yet.</td></tr>'

    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="300">
<title>Sabbath mode</title><style>{CSS}</style></head><body><main>
<h1>Sabbath mode schedule</h1>
<div class="muted">{html.escape(v["location"])} · now {_t(v["now"], "%a %b %-d %Y, %-I:%M %p %Z")} · Hebcal times fetched {_t(v["fetched"])} (12 months, refreshed daily)</div>
<div class="cards">
 <div class="card"><span class="muted">Fridge</span>{fridge}</div>
 <div class="card"><span class="muted">Settings</span>{settings}</div>
 <div class="card"><span class="muted">Last weekly plan</span>{plan}</div>
 <div class="card"><span class="muted">SmartThings sign-in</span>{token}</div>
 <div class="card"><span class="muted">Watchdog</span>{watch}</div>
</div>
<h2>Upcoming Shabbos &amp; Yom Tov</h2>
<p class="muted">Timers are written up to {cfg.horizon_days} days ahead by the weekly plan; later dates show "not yet".</p>
<table><tr><th>Window</th><th>Sabbath mode ON</th><th>Candle lighting</th><th>Havdalah</th><th>Sabbath mode OFF</th></tr>
{"".join(win_rows[:8])}</table>
<details style="margin-top:8px"><summary class="muted">Show all {len(win_rows)} for the next 12 months</summary>
<table><tr><th>Window</th><th>Sabbath mode ON</th><th>Candle lighting</th><th>Havdalah</th><th>Sabbath mode OFF</th></tr>
{"".join(win_rows[8:])}</table></details>
<h2>Recent commands</h2>
<table><tr><th>When</th><th>Action</th><th>Result</th><th>Detail</th></tr>{cmd_rows}</table>
<h2>Watchdog checks</h2>
<p class="muted">Every 30 minutes from the on-time until {cfg.watch_after_minutes} min after the off-time: reads the fridge and sets it back if it's wrong.</p>
<table><tr><th>When</th><th>Expected</th><th>Fridge read</th><th>Result</th><th>Detail</th></tr>{watch_rows}</table>
<h2>Calendar</h2>
<p class="muted">Shaded = Shabbos/Yom Tov. 🕯 candle lighting · ✦ Havdalah.</p>
{_months(v)}
</main></body></html>"""


def _json(v: dict) -> str:
    out = {k: v[k] for k in ("location", "fridge", "token", "watch", "last_plan", "commands")}
    out["now"] = v["now"].isoformat()
    out["windows"] = [{k: (x.isoformat() if isinstance(x, dt.datetime) else x) for k, x in w.items() if k != "candles"}
                      for w in v["windows"]]
    return json.dumps(out, indent=2, default=str)


def serve(cfg: Config, host: str, port: int) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            try:
                if self.path.startswith("/api"):
                    body, ctype = _json(build(cfg)), "application/json"
                elif self.path in ("/", "/index.html"):
                    body, ctype = render(build(cfg), cfg), "text/html; charset=utf-8"
                else:
                    self.send_error(404)
                    return
            except Exception as exc:
                log.exception("page failed")
                body, ctype = f"Error: {html.escape(str(exc))}", "text/plain; charset=utf-8"
            data = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt, *args):
            log.debug("web: " + fmt, *args)

    srv = ThreadingHTTPServer((host, port), Handler)
    log.info("Serving read-only page on http://%s:%d/", host, port)
    srv.serve_forever()
