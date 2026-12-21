"""Bundesliga fixtures from OpenLigaDB (free, no API key)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import requests

URL = "https://api.openligadb.de/getmatchdata/bl1/{season}"


@dataclass
class Match:
    id: int
    kickoff: datetime  # UTC
    matchday: str
    home: str
    away: str
    home_short: str
    away_short: str
    finished: bool
    home_goals: int | None = None  # final result (after 90 minutes), when known
    away_goals: int | None = None

    @property
    def has_result(self) -> bool:
        return self.finished and self.home_goals is not None


def current_season(now: datetime) -> int:
    """OpenLigaDB season key: 2026 means 2026/27."""
    return now.year if now.month >= 7 else now.year - 1


def get_matches(now: datetime) -> list[Match]:
    r = requests.get(URL.format(season=current_season(now)), timeout=30)
    r.raise_for_status()
    out = []
    for m in r.json():
        final = [x for x in m.get("matchResults") or [] if x.get("resultTypeID") == 2]
        hg, ag = (final[0]["pointsTeam1"], final[0]["pointsTeam2"]) if final else (None, None)
        out.append(Match(
            id=m["matchID"],
            kickoff=datetime.fromisoformat(m["matchDateTimeUTC"].replace("Z", "+00:00")).astimezone(timezone.utc),
            matchday=m["group"]["groupName"],
            home=m["team1"]["teamName"], away=m["team2"]["teamName"],
            home_short=m["team1"].get("shortName") or m["team1"]["teamName"],
            away_short=m["team2"].get("shortName") or m["team2"]["teamName"],
            finished=bool(m["matchIsFinished"]),
            home_goals=hg, away_goals=ag,
        ))
    return out
