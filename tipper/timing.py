"""Calendar weeks. Standard library only, so the fast pre-check in the workflow
can import it without installing numpy/scipy."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")


def week_key(kickoff: datetime) -> str:
    """ISO calendar week in German time, e.g. '2026-W51'."""
    y, w, _ = kickoff.astimezone(BERLIN).isocalendar()
    return f"{y}-W{w:02d}"
