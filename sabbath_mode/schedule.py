"""Turn windows into on/off events, deciding what may be scheduled right now.

Rule: nothing is set up once a window has begun. The planner only creates
timers while it is *before* candle lighting; if it runs mid-Shabbos it does
nothing and leaves the timers it created earlier alone.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import List, Optional

from .hebcal import Window

OFF_STALE_AFTER = dt.timedelta(hours=12)


@dataclass
class Event:
    when: dt.datetime
    action: str                 # "on" | "off"
    window: Window
    not_after: dt.datetime      # the command refuses to run after this (stale catch-up)

    def describe(self) -> str:
        w = self.window
        if self.action == "on":
            zman = f"candle lighting {w.start:%a %b %-d %-I:%M %p}"
        else:
            zman = f"Havdalah {w.end:%a %b %-d %-I:%M %p}"
        return f"{self.action.upper():3} {self.when:%a %Y-%m-%d %-I:%M %p %Z}  ({zman}; {w.label})"


@dataclass
class Plan:
    events: List[Event]
    inside: Optional[Window] = None      # set if `now` is inside a window: schedule nothing
    turn_on_now: Optional[Window] = None  # on-time already passed but candle lighting hasn't


def build(windows: List[Window], now: dt.datetime, on_offset: dt.timedelta,
          off_offset: dt.timedelta, horizon: dt.timedelta) -> Plan:
    plan = Plan(events=[])
    for w in windows:
        off_at = w.end + off_offset
        if off_at <= now:
            continue                                   # over
        if w.start is None or w.start <= now:
            plan.inside = w                            # Shabbos/Yom Tov has begun
            plan.events = []
            return plan
        if w.start - now > horizon:
            continue
        on_at = w.start - on_offset
        if on_at <= now:
            plan.turn_on_now = w                       # late, but still before candle lighting
        else:
            plan.events.append(Event(on_at, "on", w, not_after=off_at))
        plan.events.append(Event(off_at, "off", w, not_after=off_at + OFF_STALE_AFTER))
    return plan
