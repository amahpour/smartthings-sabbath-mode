"""Command-line interface: setup, devices, status, set, plan, watch, refresh, web."""

from __future__ import annotations

import argparse
import datetime as dt
import getpass
import http.server as httpserver
import logging
import os
import sys
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

from . import __version__, hebcal, net, oauth, schedule, smartthings, state, systemd
from .config import Config, ConfigError, load

log = logging.getLogger("sabbath_mode")

# For quick testing only: a SmartThings personal access token (they expire after 24h).
ACCESS_TOKEN_ENV = "SMARTTHINGS_ACCESS_TOKEN"


def _token(cfg: Config, reuse: bool = False) -> str:
    return oauth.access_token(cfg.token_file, override=os.environ.get(ACCESS_TOKEN_ENV), reuse=reuse)


def _client(cfg: Config, reuse: bool = False) -> smartthings.Client:
    return smartthings.Client(_token(cfg, reuse))


# ---------------------------------------------------------------- setup

def _local_listener(redirect_uri: str, state: str) -> Optional[str]:
    """If the redirect URI is http://localhost:PORT/..., catch the code ourselves."""
    u = urllib.parse.urlparse(redirect_uri)
    if u.scheme != "http" or u.hostname not in ("localhost", "127.0.0.1"):
        return None
    box = {}

    class Handler(httpserver.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            box["url"] = self.path
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Authorized. You can close this tab and return to the terminal.\n")

        def log_message(self, *a):
            pass

    srv = httpserver.HTTPServer((u.hostname, u.port or 80), Handler)
    t = threading.Thread(target=srv.handle_request, daemon=True)
    t.start()
    print(f"Waiting for the browser to return to {redirect_uri} ...")
    t.join(timeout=600)
    srv.server_close()
    return box.get("url")


def cmd_setup(cfg: Config, args) -> int:
    print("SmartThings OAuth setup. You need the Client ID and Client Secret of an OAuth app")
    print("you created yourself (see README: 'Create your SmartThings OAuth app').\n")
    client_id = args.client_id or os.environ.get("SMARTTHINGS_CLIENT_ID") or input("Client ID: ").strip()
    client_secret = os.environ.get("SMARTTHINGS_CLIENT_SECRET") or getpass.getpass("Client Secret (hidden): ").strip()
    redirect_uri = args.redirect_uri
    if not client_id or not client_secret:
        print("Client ID and secret are required.", file=sys.stderr)
        return 2

    state = oauth.new_state()
    url = oauth.authorize_url(client_id, redirect_uri, state, args.scopes)
    print("\n1. Open this URL in a browser and sign in to Samsung yourself:\n")
    print(f"   {url}\n")
    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    pasted = _local_listener(redirect_uri, state)
    if pasted is None:
        print("2. After you approve, the browser lands on the redirect URI. Copy the FULL")
        print("   address from the address bar (it contains code=...) and paste it here.\n")
        pasted = input("Redirected URL: ")
    code = oauth.parse_redirect(pasted, state)
    data = oauth.exchange_code(cfg.token_file, client_id, client_secret, redirect_uri, code)
    print(f"\nSaved refresh token to {cfg.token_file} (mode 600). Scope: {data.scope or args.scopes}")

    client = smartthings.Client(data.access_token)
    devs = client.sabbath_devices()
    if devs:
        print("\nDevices that support Sabbath mode:")
        for d in devs:
            print(f"  {d['deviceId']}  {d.get('label') or d.get('name')}")
        if not cfg.device_id:
            print("\nPut the right deviceId in your config as device_id.")
    else:
        print("\nNo devices with samsungce.sabbathMode were found on this account.")
    return 0


def cmd_login(cfg: Config, args) -> int:
    """Sign in the way Samsung's SmartThings CLI does: no app, no paid plan."""
    verifier, challenge = oauth.pkce_pair()
    url = oauth.cli_authorize_url(challenge)
    print("Open this URL in a browser and sign in to Samsung yourself:\n")
    print(f"   {url}\n")
    print("After you approve, the browser goes to http://localhost:61973/finish?code=...")
    print("If this runs on another machine, that page won't load: that's expected.")
    print("Copy the FULL address from the address bar and paste it here.\n")
    pasted = input("Redirected URL: ").strip()
    code = urllib.parse.parse_qs(urllib.parse.urlparse(pasted).query).get("code", [pasted])[0]
    data = oauth.cli_exchange_code(cfg.token_file, code, verifier)
    print(f"\nSaved login to {cfg.token_file} (mode 600); access valid {data.access_valid_for() / 3600:.1f}h, "
          "renewed automatically on every run.")
    return 0


def cmd_import_cli(cfg: Config, args) -> int:
    data = oauth.import_cli_credentials(cfg.token_file, Path(args.path).expanduser(), args.profile)
    print(f"Imported SmartThings CLI login into {cfg.token_file} (mode 600)")
    data = oauth.refresh(cfg.token_file)
    print(f"Refreshed OK; access valid {data.access_valid_for() / 3600:.1f}h. "
          "The CLI on the source machine will need `smartthings login` again.")
    return 0


# ---------------------------------------------------------------- devices / status

def cmd_devices(cfg: Config, args) -> int:
    for d in _client(cfg).sabbath_devices():
        print(f"{d['deviceId']}  {d.get('label') or d.get('name')}  ({d.get('manufacturerName', '')})")
    return 0


def cmd_status(cfg: Config, args) -> int:
    device_id = cfg.require_device()
    client = _client(cfg)
    dev = client.device(device_id)
    st = client.sabbath_status(device_id, cfg.component)
    disabled = smartthings.CAPABILITY in client.disabled_capabilities(device_id, cfg.component)
    print(f"Device:       {dev.get('label') or dev.get('name')} ({device_id})")
    print(f"Sabbath mode: {st['value']}   (since {st['timestamp']})")
    print(f"Supported:    {', '.join(st['supported'] or [])}{'   [DISABLED on this device]' if disabled else ''}")
    if not os.environ.get(ACCESS_TOKEN_ENV) and cfg.token_file.exists():
        t = oauth.load_tokens(cfg.token_file)
        print(f"OAuth token:  access valid {t.access_valid_for() / 3600:.1f}h; refresh token rotated "
              f"{dt.datetime.fromtimestamp(t.refreshed_at):%Y-%m-%d %H:%M}")
    timers = systemd.list_scheduled(cfg)
    print("Scheduled:    " + ("\n              ".join(timers) if timers else "(no timers)"))
    return 0


# ---------------------------------------------------------------- set

def cmd_set(cfg: Config, args) -> int:
    device_id = cfg.require_device()
    label = args.action + (" (watchdog)" if getattr(args, "source", "") == "watchdog" else "")
    now = dt.datetime.now(dt.timezone.utc)
    if args.not_after and now > dt.datetime.fromisoformat(args.not_after):
        log.warning("Skipping '%s': it is past --not-after %s (stale catch-up after downtime)",
                    args.action, args.not_after)
        state.record_command(label, "skipped", f"past --not-after {args.not_after}")
        return 0
    if args.dry_run:
        print(f"[dry-run] would POST {args.action} to device {device_id} and verify")
        return 0

    attempts = max(1, cfg.retries)
    last_error = ""
    for attempt in range(1, attempts + 1):
        try:
            st = _client(cfg).set_and_verify(device_id, args.action, cfg.component)
            log.info("Sabbath mode is %s (verified, status timestamp %s)", st["value"], st["timestamp"])
            state.record_command(label, "ok", f"verified {st['value']} (attempt {attempt})")
            return 0
        except oauth.AuthError as exc:
            state.record_command(label, "failed", str(exc))
            raise
        except (net.HTTPError, smartthings.CommandFailed, OSError) as exc:
            log.error("Attempt %d/%d failed: %s", attempt, attempts, exc)
            last_error = str(exc)
            if attempt < attempts:
                time.sleep(cfg.retry_delay_seconds)
    log.error("Giving up: Sabbath mode NOT set to %s", args.action)
    state.record_command(label, "failed", f"{attempts} attempts; last: {last_error}")
    return 1


# ---------------------------------------------------------------- watch

def _read_status(client: smartthings.Client, cfg: Config, tries: int = 3) -> dict:
    for attempt in range(1, tries + 1):
        try:
            return client.sabbath_status(cfg.require_device(), cfg.component)
        except (net.HTTPError, OSError) as exc:
            if attempt == tries:
                raise
            log.warning("Status read failed (%s); retrying in 20s", exc)
            time.sleep(20)
    raise AssertionError("unreachable")


def cmd_watch(cfg: Config, args) -> int:
    """Failsafe, run every 30 minutes: during a window (and for a while after),
    read the fridge and set Sabbath mode back if it isn't what it should be."""
    now = dt.datetime.fromisoformat(args.now) if args.now else dt.datetime.now().astimezone()
    data = hebcal.year_data(cfg)["data"]
    tz = ZoneInfo(data.get("location", {}).get("tzid") or "UTC")
    now = now.astimezone(tz)
    exp = schedule.expected(hebcal.windows(data, tz), now,
                            on_offset=dt.timedelta(minutes=cfg.on_offset_minutes),
                            off_offset=dt.timedelta(minutes=cfg.off_offset_minutes),
                            after=dt.timedelta(minutes=cfg.watch_after_minutes))
    record = (lambda **kw: None) if args.dry_run else (lambda **kw: state.record_watch(kw))

    if exp.state is None:
        print("Outside every watch period; nothing to check.")
        record(result="idle")
        return 0
    where = (f"{exp.window.label}: on {exp.on_at:%a %-I:%M %p} -> off {exp.off_at:%a %-I:%M %p}"
             if exp.on_at else f"{exp.window.label}: off {exp.off_at:%a %-I:%M %p}")
    if exp.defer:
        print(f"The off timer fires at {exp.off_at:%-I:%M %p}; leaving it to that ({where}).")
        record(expected="on", result="deferred", detail=where)
        return 0

    try:
        actual = _read_status(_client(cfg, reuse=True), cfg)["value"]
    except (net.HTTPError, OSError, oauth.AuthError) as exc:
        log.error("Could not read the fridge: %s", exc)
        record(expected=exp.state, result="error", detail=str(exc)[:300])
        return 1
    print(f"Expected {exp.state.upper()}, fridge reads {str(actual).upper()}  ({where})")
    if actual == exp.state:
        record(expected=exp.state, actual=actual, result="ok", detail=where)
        return 0

    if args.dry_run:
        print(f"[dry-run] would set Sabbath mode {exp.state} and verify")
        return 0
    log.warning("Sabbath mode reads %r but should be %r: correcting", actual, exp.state)
    rc = cmd_set(cfg, argparse.Namespace(action=exp.state, dry_run=False, not_after=None, source="watchdog"))
    record(expected=exp.state, actual=actual, result="corrected" if rc == 0 else "failed", detail=where)
    return rc


# ---------------------------------------------------------------- plan

def _fmt_window(w: hebcal.Window, tz) -> str:
    s = f"{w.start.astimezone(tz):%a %b %-d %-I:%M %p}" if w.start else "(earlier)"
    return f"{s} -> {w.end.astimezone(tz):%a %b %-d %-I:%M %p}  {w.label}"


def cmd_plan(cfg: Config, args) -> int:
    now = dt.datetime.fromisoformat(args.now) if args.now else dt.datetime.now().astimezone()
    if now.tzinfo is None:
        raise SystemExit("--now needs a UTC offset, e.g. 2026-12-11T09:00:00-08:00")
    data = hebcal.fetch(cfg, (now - dt.timedelta(days=7)).date(),
                        (now + dt.timedelta(days=cfg.horizon_days + 10)).date())
    tz = ZoneInfo(data.get("location", {}).get("tzid") or "UTC")
    now = now.astimezone(tz)
    wins = hebcal.windows(data, tz)
    plan = schedule.build(wins, now,
                          on_offset=dt.timedelta(minutes=cfg.on_offset_minutes),
                          off_offset=dt.timedelta(minutes=cfg.off_offset_minutes),
                          horizon=dt.timedelta(days=cfg.horizon_days))

    print(f"Location: {data.get('location', {}).get('title')}   now: {now:%a %Y-%m-%d %-I:%M %p %Z}")
    print(f"Offsets: on {cfg.on_offset_minutes} min before candle lighting, "
          f"off {cfg.off_offset_minutes} min after Havdalah\n")

    if plan.inside:
        print(f"Inside a window now ({_fmt_window(plan.inside, tz)}).")
        print("Nothing is scheduled or changed during Shabbos/Yom Tov; existing timers stay as they are.")
        if not args.dry_run:
            state.record_plan("inside-window", [], inside=_fmt_window(plan.inside, tz))
        return 0

    if plan.turn_on_now:
        print(f"On-time already passed but candle lighting hasn't: turning on now for {plan.turn_on_now.label}")
    for ev in plan.events:
        print("  " + ev.describe())
    if not plan.events:
        print("  (no windows in the next %d days)" % cfg.horizon_days)

    if args.dry_run:
        print("\n[dry-run] no timers written, no commands sent.")
        return 0

    described = [ev.describe() for ev in plan.events]
    try:
        _token(cfg)  # refresh now, so the refresh token is rotated at least weekly
        if plan.turn_on_now:
            rc = cmd_set(cfg, argparse.Namespace(action="on", dry_run=False, not_after=None))
            if rc:
                state.record_plan("failed", described, error="immediate 'on' failed")
                return rc
        timers = systemd.install(plan.events, cfg, now)
    except Exception as exc:
        state.record_plan("failed", described, error=str(exc))
        raise
    state.record_plan("ok", described)
    print(f"\nInstalled {len(timers)} timer(s) in {cfg.unit_dir}")
    return 0


def cmd_web(cfg: Config, args) -> int:
    from . import web
    web.serve(cfg, args.host, args.port)
    return 0


def cmd_refresh(cfg: Config, args) -> int:
    t = oauth.refresh(cfg.token_file)
    print(f"Refreshed; access token valid {t.access_valid_for() / 3600:.1f}h")
    return 0


# ---------------------------------------------------------------- main

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="sabbath-mode",
                                description="Turn a SmartThings fridge's Sabbath mode on before Shabbos/Yom Tov and off after.")
    p.add_argument("--config", type=Path, help="config file (default ~/.config/sabbath-mode/config.ini)")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("setup", help="one-time OAuth authorization; stores the refresh token")
    s.add_argument("--client-id")
    s.add_argument("--redirect-uri", default=oauth.DEFAULT_REDIRECT_URI,
                   help=f"must match the app's registered redirect URI (default {oauth.DEFAULT_REDIRECT_URI})")
    s.add_argument("--scopes", default=oauth.DEFAULT_SCOPES)
    s.add_argument("--no-browser", action="store_true", help="just print the URL")
    s.set_defaults(func=cmd_setup)

    sub.add_parser("login", help="sign in like the SmartThings CLI (no OAuth app or paid plan needed)").set_defaults(func=cmd_login)

    s = sub.add_parser("import-cli", help="take over a SmartThings CLI login (credentials.json)")
    s.add_argument("path", help="e.g. ~/.config/@smartthings/cli/credentials.json (Linux) or "
                                "'~/Library/Application Support/@smartthings/cli/credentials.json' (macOS)")
    s.add_argument("--profile", default="default")
    s.set_defaults(func=cmd_import_cli)

    sub.add_parser("devices", help="list devices that support Sabbath mode").set_defaults(func=cmd_devices)
    sub.add_parser("status", help="show Sabbath mode, token and scheduled timers").set_defaults(func=cmd_status)
    sub.add_parser("refresh", help="refresh the OAuth token only").set_defaults(func=cmd_refresh)

    s = sub.add_parser("set", help="turn Sabbath mode on or off now, and verify")
    s.add_argument("action", choices=["on", "off"])
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--not-after", help="ISO time; do nothing if it is later than this (used by timers)")
    s.set_defaults(func=cmd_set)

    s = sub.add_parser("plan", help="fetch Hebcal times and (re)write the systemd timers")
    s.add_argument("--dry-run", action="store_true", help="print the schedule only")
    s.add_argument("--now", help="pretend it is this ISO time (testing)")
    s.set_defaults(func=cmd_plan)

    s = sub.add_parser("watch", help="failsafe check (every 30 min): set Sabbath mode back if it's wrong")
    s.add_argument("--dry-run", action="store_true", help="check only; never send a command")
    s.add_argument("--now", help="pretend it is this ISO time (testing)")
    s.set_defaults(func=cmd_watch)

    s = sub.add_parser("web", help="read-only web page: status, timers, 12-month Hebcal calendar")
    s.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to reach it from other machines (default 127.0.0.1)")
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(func=cmd_web)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    try:
        cfg = load(args.config)
        return args.func(cfg, args)
    except (ConfigError, oauth.AuthError) as exc:
        log.error("%s", exc)
        return 2
    except net.HTTPError as exc:
        log.error("%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
