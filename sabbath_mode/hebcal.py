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

from . import net
from .config import Config

API = "https://www.hebcal.com/hebcal"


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
