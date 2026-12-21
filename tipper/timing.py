"""Calendar weeks and trigger-schedule coverage. Standard library only, so the
fast pre-check in the workflow can import it without installing numpy/scipy."""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")
LEAD_MAX = 30          # first tip at most this many minutes before kickoff
CUTOFF = 5             # nothing is sent later than this before kickoff
STARTUP = timedelta(minutes=1)  # a triggered run needs about a minute to get going
# Must match the cron-job.org schedule (time zone Europe/Berlin)
DEFAULT_SCHEDULE = "0,10,20 13-23 * * 0,2,3,5,6"


def week_key(kickoff: datetime) -> str:
    """ISO calendar week in German time, e.g. '2026-W51'."""
    y, w, _ = kickoff.astimezone(BERLIN).isocalendar()
    return f"{y}-W{w:02d}"


def _field(spec: str, lo: int, hi: int) -> set[int]:
    if spec == "*":
        return set(range(lo, hi + 1))
    out = set()
    for part in spec.split(","):
        step = 1
        if "/" in part:
            part, step = part.split("/")
            step = int(step)
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            a, b = map(int, part.split("-"))
        else:
            a = b = int(part)
        out.update(range(a, b + 1, step))
    return out


def schedule() -> tuple[set[int], set[int], set[int]]:
    """(minutes, hours, weekdays as cron numbers 0=Sun..6=Sat) from CRON_SCHEDULE."""
    minute, hour, _dom, _mon, dow = os.getenv("CRON_SCHEDULE", DEFAULT_SCHEDULE).split()
    days = {d % 7 for d in _field(dow, 0, 7)}
    return _field(minute, 0, 59), _field(hour, 0, 23), days


def covered(kickoff: datetime) -> bool:
    """True if some scheduled run sees this kickoff 5-30 minutes ahead."""
    minutes, hours, days = schedule()
    ko = kickoff.astimezone(BERLIN)
    for day_offset in (0, -1):  # a run late the evening before could matter for 00:xx kickoffs
        day = (ko + timedelta(days=day_offset)).date()
        if (day.isoweekday() % 7) not in days:
            continue
        for h in hours:
            for mi in minutes:
                run = datetime(day.year, day.month, day.day, h, mi, tzinfo=BERLIN) + STARTUP
                ahead = (ko - run).total_seconds() / 60
                if CUTOFF <= ahead <= LEAD_MAX:
                    return True
    return False
