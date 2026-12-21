"""Weekly review: what the bot tipped vs. the real results, in CHECK24 points."""
from __future__ import annotations

from datetime import datetime, timedelta

from . import fmt
from .fixtures import Match
from .model import analyse, points
from .timing import BERLIN, week_key

ICON = {4: "🎯", 3: "✅", 2: "☑️", 0: "❌"}


def expected_points(entry: dict) -> float | None:
    """Expected points of the final tip (stored, or recomputed from the stored probabilities)."""
    if "exp" in entry:
        return entry["exp"]
    if "p" not in entry or "tip" not in entry:
        return None
    _, ev = analyse(*entry["p"])
    return float(ev[entry["tip"][0], entry["tip"][1]])


def favourite_21(entry: dict) -> tuple[int, int]:
    p = entry["p"]
    return (2, 1) if p[0] >= p[2] else (1, 2)


def score_entries(matches: list[Match], sent: dict) -> dict:
    """Points of the bot, the first tips and the 'favourite 2:1' baseline."""
    s = {"n": 0, "pts": 0, "exp": 0.0, "fav": 0, "first": 0, "changed": 0, "hits": {4: 0, 3: 0, 2: 0, 0: 0}}
    for m in matches:
        e = sent.get(str(m.id), {})
        if "tip" not in e or not m.has_result:
            continue
        res = (m.home_goals, m.away_goals)
        pts = points(*e["tip"], *res)
        s["n"] += 1
        s["pts"] += pts
        s["hits"][pts] += 1
        s["exp"] += expected_points(e) or 0
        s["fav"] += points(*favourite_21(e), *res)
        first = e.get("first_tip", e["tip"])
        s["first"] += points(*first, *res)
        s["changed"] += first != e["tip"]
    return s


def build(week: str, all_matches: list[Match], sent: dict, now: datetime) -> str:
    wk = sorted((m for m in all_matches if week_key(m.kickoff) == week), key=lambda m: m.kickoff)
    matchdays = sorted({m.matchday for m in wk}, key=lambda x: int(x.split(".")[0]) if x[0].isdigit() else 0)
    lines = [f"📊 <b>Review KW {week.split('-W')[1]}</b> · {', '.join(matchdays)}", ""]

    rows, changed = [], False
    for m in wk:
        e = sent.get(str(m.id), {})
        game = f"{fmt.short(m.home_short, 7)}–{fmt.short(m.away_short, 7)}"
        res = f"{m.home_goals}:{m.away_goals}"
        if "tip" not in e:
            rows.append((game, " -  ", res, " ", "➖"))
            continue
        pts = points(*e["tip"], m.home_goals, m.away_goals)
        star = "*" if e.get("first_tip", e["tip"]) != e["tip"] else " "
        changed |= star == "*"
        rows.append((game, f"{e['tip'][0]}:{e['tip'][1]}{star}", res, str(pts), ICON[pts]))
    gw = max([len(r[0]) for r in rows] + [4])
    table = [f"{'Game':<{gw}}  Tip  Res  Pts"]
    table += [f"{g:<{gw}}  {t:<4} {r:<4} {p:>2}  {i}" for g, t, r, p, i in rows]
    lines.append(fmt.pre(table))
    if changed:
        lines.append("<i>* changed by a late update</i>")

    w = score_entries(wk, sent)
    lines.append("")
    if w["n"]:
        h = w["hits"]
        diff = w["pts"] - w["exp"]
        lines += [
            f"<b>Week</b>  {w['pts']} pts · {w['n']} games · Ø {w['pts'] / w['n']:.2f}",
            f"<b>Hits</b>  🎯 {h[4]} · ✅ {h[3]} · ☑️ {h[2]} · ❌ {h[0]}",
            f"<b>Luck</b>  {diff:+.1f} vs. expected {w['exp']:.1f}",
            f"<b>Simple</b>  \"favourite wins 2:1\" scored {w['fav']}",
        ]
        if w["changed"]:
            lines.append(f"<b>Updates</b>  {w['pts'] - w['first']:+d} pts vs. the first tips")

    season = score_entries([m for m in all_matches if m.has_result], sent)
    if season["n"]:
        lines.append(f"<b>Season</b>  {season['pts']} pts · {season['n']} games · Ø {season['pts'] / season['n']:.2f}")

    upcoming = sorted((m for m in all_matches if not m.finished and m.kickoff > now), key=lambda m: m.kickoff)
    if upcoming:
        nxt = upcoming[0].kickoff.astimezone(BERLIN)
        gap = upcoming[0].kickoff - now
        lines += ["", f"{'⏸ Break · ' if gap > timedelta(days=10) else ''}Next game {nxt:%a %d.%m. %H:%M}"]
    return "\n".join(lines)
