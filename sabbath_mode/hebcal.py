"""Candle-lighting / Havdalah times from the Hebcal API, merged into windows.

A *window* runs from the first candle lighting to the next Havdalah. Hebcal
lists a "Candle lighting" for the second night of Yom Tov and for Shabbos that
follows Yom Tov, but no Havdalah in between, so a multi-day chag that runs into
Shabbos (e.g. Pesach Wed night -> Motzei Shabbos) comes out as ONE window.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import List, Optional

import json
import logging
import time

from . import net, state
from .config import Config

API = "https://www.hebcal.com/hebcal"
YEAR_CACHE = "hebcal-year.json"
CACHE_TTL = 24 * 3600

log = logging.getLogger(__name__)


@dataclass
class Window:
    start: Optional[dt.datetime]   # first candle lighting (None = began before the data range)
    end: dt.datetime               # Havdalah
    candle_times: List[dt.datetime] = field(default_factory=list)
    holidays: List[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        names = list(self.holidays)
        if self.start:
            day = self.start.date() + dt.timedelta(days=1)
            while day <= self.end.date():
                if day.weekday() == 5:
                    names.append("Shabbos")
                    break
                day += dt.timedelta(days=1)
        return " + ".join(names) or "Shabbos/Yom Tov"


def fetch(cfg: Config, start: dt.date, end: dt.date) -> dict:
    params = {
        "v": "1", "cfg": "json",
        "c": "on",        # candle lighting + havdalah
        "maj": "on",      # major holidays (needed for Yom Tov candle lighting)
        "min": "off", "mod": "off", "nx": "off", "ss": "off", "mf": "off", "s": "off",
        "leyning": "off",
        "b": str(cfg.candle_minutes),
        "i": "on" if cfg.israel else "off",
        "start": start.isoformat(), "end": end.isoformat(),
        **cfg.location_params(),
    }
    if cfg.havdalah_minutes is not None:
        params["m"] = str(cfg.havdalah_minutes)
    else:
        params["M"] = "on"   # tzeit hakochavim (sun 8.5 deg below horizon)
    return net.request("GET", API, params=params)


def _settings_key(cfg: Config) -> str:
    return json.dumps([cfg.zip, cfg.geonameid, cfg.candle_minutes, cfg.havdalah_minutes, cfg.israel])


def year_data(cfg: Config, force: bool = False) -> dict:
    """12 months of times, cached on disk and refreshed daily.

    If Hebcal can't be reached, a stale cache for the same settings is used.
    """
    cached = state.read(YEAR_CACHE)
    usable = bool(cached and cached.get("key") == _settings_key(cfg))
    if not force and usable and time.time() - cached.get("fetched", 0) < CACHE_TTL:
        return cached
    today = dt.date.today()
    try:
        data = fetch(cfg, today - dt.timedelta(days=7), today + dt.timedelta(days=380))
    except (net.HTTPError, OSError) as exc:
        if usable:
            log.warning("Hebcal unreachable (%s); using cached times from %s", exc,
                        dt.datetime.fromtimestamp(cached["fetched"]).isoformat(timespec="minutes"))
            return cached
        raise
    cached = {"key": _settings_key(cfg), "fetched": time.time(), "data": data}
    state.write(YEAR_CACHE, cached)
    return cached


def _parse(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s)


def windows(data: dict, tz: Optional[dt.tzinfo] = None) -> List[Window]:
    """Merge candle-lighting / Havdalah items into continuous windows.

    `tz` (e.g. the location's ZoneInfo) only changes how times display.
    """
    timed = []
    yomtov = {}
    for item in data.get("items", []):
        cat = item.get("category")
        if cat in ("candles", "havdalah"):
            when = _parse(item["date"])
            timed.append((when.astimezone(tz) if tz else when, cat))
        elif item.get("yomtov"):
            yomtov.setdefault(item["date"][:10], []).append(item["title"])
    timed.sort()

    out: List[Window] = []
    cur: Optional[Window] = None
    for when, cat in timed:
        if cat == "candles":
            if cur is None:
                cur = Window(start=when, end=when)
            cur.candle_times.append(when)
        else:  # havdalah
            if cur is None:
                cur = Window(start=None, end=when)  # began before our data
            cur.end = when
            out.append(cur)
            cur = None
    # A trailing window with no Havdalah yet is incomplete: drop it.
    for w in out:
        lo = (w.start or w.end).date()
        day = lo
        while day <= w.end.date():
            for title in yomtov.get(day.isoformat(), []):
                if title not in w.holidays:
                    w.holidays.append(title)
            day += dt.timedelta(days=1)
    return out
