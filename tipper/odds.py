"""Live bookmaker odds from The Odds API (free tier: 500 credits/month).

One call costs 2 credits (markets h2h + totals, region eu) and returns every
upcoming Bundesliga match, so the bot only calls it when a kickoff is near.
"""
from __future__ import annotations

import re
import statistics
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from difflib import SequenceMatcher

import requests

from .fixtures import Match
from .model import devig

URL = "https://api.the-odds-api.com/v4/sports/soccer_germany_bundesliga/odds"
SHARP = "pinnacle"  # sharpest bookmaker; used when available
EXCHANGE = "betfair_ex_eu"  # Betfair Exchange: the other sharp price source
SHARP_SOURCES = {SHARP: "Pinnacle", EXCHANGE: "Betfair Exchange"}
MAX_EXCHANGE_OVERROUND = 1.05  # ignore the exchange when its market is too thin


@dataclass
class MarketOdds:
    p_home: float
    p_draw: float
    p_away: float
    p_over: float | None
    source: str
    remaining_credits: str | None = None

    def as_decimal(self):
        """Fair decimal odds (margin already removed)."""
        o = (1 / self.p_home, 1 / self.p_draw, 1 / self.p_away)
        ou = (1 / self.p_over, 1 / (1 - self.p_over)) if self.p_over else (None, None)
        return (*o, *ou)


def fetch_events(api_key: str) -> tuple[list[dict], str | None]:
    r = requests.get(URL, timeout=30, params={
        "apiKey": api_key, "regions": "eu", "markets": "h2h,totals", "oddsFormat": "decimal"})
    r.raise_for_status()
    return r.json(), r.headers.get("x-requests-remaining")


_DROP = {"fc", "sv", "vfl", "vfb", "tsg", "fsv", "sc", "1", "04", "05", "07", "1846", "1899",
         "1848", "1860", "bayer", "borussia", "rb", "ssv", "spvgg", "de", "e", "v"}
_ALIAS = {"munich": "munchen", "cologne": "koln", "mgladbach": "monchengladbach",
          "gladbach": "monchengladbach", "leverkusen": "leverkusen"}


def norm(name: str) -> str:
    s = name.replace("ß", "ss").lower()
    s = s.replace("ü", "u").replace("ö", "o").replace("ä", "a")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    words = [_ALIAS.get(w, w) for w in re.split(r"[^a-z0-9]+", s) if w]
    kept = [w for w in words if w not in _DROP]
    return " ".join(kept or words)


def _sim(a: str, b: str) -> float:
    return SequenceMatcher(None, norm(a), norm(b)).ratio()


def find_event(match: Match, events: list[dict]) -> dict | None:
    best, best_score = None, 0.0
    for ev in events:
        t = datetime.fromisoformat(ev["commence_time"].replace("Z", "+00:00"))
        if abs(t - match.kickoff) > timedelta(hours=3):
            continue
        score = _sim(match.home, ev["home_team"]) + _sim(match.away, ev["away_team"])
        if score > best_score:
            best, best_score = ev, score
    return best if best_score >= 0.9 else None


def market_odds(ev: dict) -> MarketOdds | None:
    """Fair probabilities: mean of Pinnacle and Betfair Exchange if present, else median over all."""
    h2h, over = {}, {}
    for bm in ev.get("bookmakers", []):
        for mk in bm.get("markets", []):
            if mk["key"] == "h2h":
                prices = {o["name"]: o["price"] for o in mk["outcomes"]}
                try:
                    trio = (prices[ev["home_team"]], prices["Draw"], prices[ev["away_team"]])
                except KeyError:
                    continue
                if bm["key"] == EXCHANGE and sum(1 / o for o in trio) > MAX_EXCHANGE_OVERROUND:
                    continue
                h2h[bm["key"]] = devig(*trio)
            elif mk["key"] == "totals":
                pr = {o["name"]: o["price"] for o in mk["outcomes"] if o.get("point") == 2.5}
                if "Over" in pr and "Under" in pr:
                    over[bm["key"]] = devig(pr["Over"], pr["Under"])[0]
    if not h2h:
        return None
    sharp = [k for k in SHARP_SOURCES if k in h2h]
    if sharp:  # average of Pinnacle and Betfair Exchange (whichever are present)
        ph, pd, pa = (sum(h2h[k][i] for k in sharp) / len(sharp) for i in range(3))
        src = " + ".join(SHARP_SOURCES[k] for k in sharp)
    else:
        ph, pd, pa = (statistics.median(p[i] for p in h2h.values()) for i in range(3))
        tot = ph + pd + pa
        ph, pd, pa = ph / tot, pd / tot, pa / tot
        src = f"median of {len(h2h)} bookmakers"
    sharp_over = [over[k] for k in SHARP_SOURCES if k in over]
    po = (sum(sharp_over) / len(sharp_over) if sharp_over
          else statistics.median(over.values()) if over else None)
    return MarketOdds(ph, pd, pa, po, src)
