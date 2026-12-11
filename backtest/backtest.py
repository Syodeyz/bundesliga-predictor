"""Backtest tip strategies on past Bundesliga seasons with CHECK24 scoring.

Data: football-data.co.uk (results + closing odds). Downloaded on first run.
Usage:  python -m backtest.backtest            # real data (needs open internet)
        python -m backtest.backtest --synthetic # self-test without internet
"""
from __future__ import annotations

import argparse
import csv
import io
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import requests

from tipper.model import best_tip, devig, fit, outcome_probs, points, score_matrix

SEASONS = ["1920", "2021", "2122", "2223", "2324", "2425", "2526", "2627"]
URL = "https://www.football-data.co.uk/mmz4281/{s}/D1.csv"
CACHE = Path(__file__).resolve().parent.parent / "data" / "football-data"


def _num(row, *cols):
    for c in cols:
        try:
            v = float(row.get(c) or "")
            if v > 1:
                return v
        except ValueError:
            pass
    return None


def load_season(season: str) -> list[dict]:
    path = CACHE / f"D1_{season}.csv"
    if not path.exists():
        r = requests.get(URL.format(s=season), timeout=30)
        if r.status_code != 200:
            print(f"season {season}: download failed ({r.status_code})", file=sys.stderr)
            return []
        CACHE.mkdir(parents=True, exist_ok=True)
        path.write_bytes(r.content)
    text = path.read_bytes().decode("utf-8-sig", errors="replace")
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        if not row.get("FTHG"):
            continue  # not played yet
        h = (_num(row, "PSCH", "AvgCH", "PSH", "AvgH"),
             _num(row, "PSCD", "AvgCD", "PSD", "AvgD"),
             _num(row, "PSCA", "AvgCA", "PSA", "AvgA"))
        ou = (_num(row, "PC>2.5", "AvgC>2.5", "P>2.5", "Avg>2.5"),
              _num(row, "PC<2.5", "AvgC<2.5", "P<2.5", "Avg<2.5"))
        if None in h:
            continue
        out.append({"season": season, "hg": int(row["FTHG"]), "ag": int(row["FTAG"]),
                    "odds": h, "ou": ou if None not in ou else None})
    return out


def synthetic(n=1500, seed=1) -> list[dict]:
    """Matches drawn from the model itself, with odds carrying a 5% margin."""
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        lh, la = rng.uniform(0.7, 2.8), rng.uniform(0.5, 2.0)
        m = score_matrix(lh, la, -0.06)
        ph, pd, pa, po = outcome_probs(m)
        idx = rng.choice(m.size, p=m.ravel())
        hg, ag = np.unravel_index(idx, m.shape)
        out.append({"season": "synthetic", "hg": int(hg), "ag": int(ag),
                    "odds": tuple(1 / (p * 1.05) for p in (ph, pd, pa)),
                    "ou": (1 / (po * 1.05), 1 / ((1 - po) * 1.05))})
    return out


def strategies(match: dict) -> dict[str, tuple[int, int]]:
    ph, pd, pa = devig(*match["odds"])
    po = devig(*match["ou"])[0] if match["ou"] else None
    tips = {}

    dc = score_matrix(*fit(ph, pd, pa, po))
    tips["A  EV-max, Dixon-Coles, 1X2 + O/U  (bot)"] = _hv(best_tip(dc))
    pois = score_matrix(*fit(ph, pd, pa, po, fit_rho=False))
    tips["B  EV-max, plain Poisson, 1X2 + O/U"] = _hv(best_tip(pois))
    only1x2 = score_matrix(*fit(ph, pd, pa, None))
    tips["C  EV-max, 1X2 odds only"] = _hv(best_tip(only1x2))
    ml = np.unravel_index(np.argmax(dc[:6, :6]), (6, 6))
    tips["D  most likely exact score"] = (int(ml[0]), int(ml[1]))
    fav_home = ph >= pa
    tips["E  favourite wins 2:1"] = (2, 1) if fav_home else (1, 2)
    tips["F  always 2:1 home"] = (2, 1)
    tips["G  always 1:1"] = (1, 1)
    return tips


def _hv(tip):
    return (tip.home_goals, tip.away_goals)


def run(matches: list[dict]) -> str:
    total = defaultdict(float)
    by_season = defaultdict(lambda: defaultdict(float))
    n_season = Counter()
    hit = defaultdict(Counter)
    bot_tips = Counter()
    for mt in matches:
        n_season[mt["season"]] += 1
        for name, (th, ta) in strategies(mt).items():
            p = points(th, ta, mt["hg"], mt["ag"])
            total[name] += p
            by_season[name][mt["season"]] += p
            hit[name][p] += 1
            if name.startswith("A"):
                bot_tips[f"{th}:{ta}"] += 1
    n = len(matches)
    seasons = sorted(n_season)
    lines = [f"Matches: {n}  (seasons: {', '.join(f'{s}={n_season[s]}' for s in seasons)})", ""]
    head = f"{'strategy':42s} {'pts/match':>9s} {'4pt':>6s} {'3pt':>6s} {'2pt':>6s} {'0pt':>6s}  per 306-match season"
    lines += [head, "-" * len(head)]
    for name in sorted(total):
        c = hit[name]
        lines.append(f"{name:42s} {total[name] / n:9.3f} "
                     + " ".join(f"{c[k] / n:6.1%}" for k in (4, 3, 2, 0))
                     + f"  {total[name] / n * 306:7.0f}")
    lines += ["", "Points per match by season:", f"{'strategy':42s} " + " ".join(f"{s:>6s}" for s in seasons)]
    for name in sorted(total):
        lines.append(f"{name:42s} " + " ".join(
            f"{by_season[name][s] / n_season[s]:6.2f}" for s in seasons))
    lines += ["", "Tips the bot (A) chose: " + ", ".join(f"{k} x{v}" for k, v in bot_tips.most_common())]
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--synthetic", action="store_true")
    args = ap.parse_args()
    data = synthetic() if args.synthetic else [m for s in SEASONS for m in load_season(s)]
    if not data:
        sys.exit("no data")
    report = run(data)
    print(report)
    Path("backtest_report.txt").write_text(report, encoding="utf-8")
