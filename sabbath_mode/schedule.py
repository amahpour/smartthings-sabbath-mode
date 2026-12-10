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


# ---------------------------------------------------------------- watchdog

@dataclass
class Expectation:
    state: Optional[str]            # "on" | "off" | None (outside the watch period)
    window: Optional[Window] = None
    on_at: Optional[dt.datetime] = None
    off_at: Optional[dt.datetime] = None
    defer: bool = False             # the off timer is about to fire: leave it alone


def expected(windows: List[Window], now: dt.datetime, on_offset: dt.timedelta,
             off_offset: dt.timedelta, after: dt.timedelta,
             guard: dt.timedelta = dt.timedelta(minutes=5)) -> Expectation:
    """What Sabbath mode should read right now, for the watchdog.

    "on" from the on-time until the off-time; "off" for `after` past the
    off-time; None otherwise. Within `guard` before the off-time the answer is
    "on" with defer=True, so the watchdog never races the scheduled off command.
    """
    for w in windows:
        on_at = w.start - on_offset if w.start else None
        off_at = w.end + off_offset
        if (on_at is None or on_at <= now) and now < off_at:
            return Expectation("on", w, on_at, off_at, defer=off_at - now < guard)
        if off_at <= now < off_at + after:
            return Expectation("off", w, on_at, off_at)
    return Expectation(None)
