"""Fast check (standard library only) whether a timer-triggered run has anything to do.

Writes go=true/false to $GITHUB_OUTPUT so the workflow can skip installing
numpy/scipy when nothing is due. On any error it says go=true (fail open).
"""
from __future__ import annotations

import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

STATE_FILE = Path(__file__).resolve().parent.parent / "state" / "sent.json"
URL = "https://api.openligadb.de/getmatchdata/bl1/{season}"


def reason(now: datetime) -> str | None:
    from .timing import covered, week_key  # inside: an import problem must also fail open

    season = now.year if now.month >= 7 else now.year - 1
    with urllib.request.urlopen(URL.format(season=season), timeout=30) as r:
        raw = json.load(r)
    state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
    reviews, warned = state.get("reviews", {}), state.get("warned", {})

    games = []
    for m in raw:
        ko = datetime.fromisoformat(m["matchDateTimeUTC"].replace("Z", "+00:00"))
        has_result = m["matchIsFinished"] and any(x.get("resultTypeID") == 2 for x in m.get("matchResults") or [])
        games.append((m["matchID"], ko, m["matchIsFinished"], has_result))

    for mid, ko, fin, _ in games:
        if not fin and timedelta(0) <= ko - now <= timedelta(minutes=60):
            return f"kickoff soon (match {mid})"
    recent = {week_key(ko) for _, ko, fin, _ in games if fin and timedelta(0) <= now - ko <= timedelta(days=4)}
    for week in recent - set(reviews):
        if all(res for _, ko, _, res in games if week_key(ko) == week):
            return f"review due ({week})"
    for mid, ko, fin, _ in games:
        if not fin and timedelta(0) < ko - now <= timedelta(days=8) and str(mid) not in warned and not covered(ko):
            return f"kickoff outside schedule (match {mid})"
    return None


def main() -> None:
    try:
        why = reason(datetime.now(timezone.utc))
    except Exception as e:  # fail open: let the full run decide
        why = f"pre-check error: {e}"
    go = why is not None
    print(f"go={str(go).lower()}: {why or 'nothing due'}")
    out = os.getenv("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"go={str(go).lower()}\n")


if __name__ == "__main__":
    main()
