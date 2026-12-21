"""Weekly review: what the bot tipped vs. the real results, in CHECK24 points."""
from __future__ import annotations

from datetime import datetime, timedelta

from .fixtures import Match
from .model import analyse, points
from .timing import BERLIN, covered, week_key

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
    lines = [f"📊 <b>Weekly review · KW {week.split('-W')[1]}</b> ({', '.join(matchdays)})", ""]
    for m in wk:
        e = sent.get(str(m.id), {})
        name = f"{m.home_short} – {m.away_short}"
        res = f"{m.home_goals}:{m.away_goals}"
        if "tip" not in e:
            lines.append(f"{name}: no tip sent · result {res}")
            continue
        pts = points(*e["tip"], m.home_goals, m.away_goals)
        tip = f"{e['tip'][0]}:{e['tip'][1]}"
        first = e.get("first_tip", e["tip"])
        note = f" (first {first[0]}:{first[1]})" if first != e["tip"] else ""
        lines.append(f"{ICON[pts]} {name}: tip <b>{tip}</b>{note} · result {res} · <b>{pts}</b>")

    w = score_entries(wk, sent)
    lines.append("")
    if w["n"]:
        h = w["hits"]
        diff = w["pts"] - w["exp"]
        lines += [
            f"<b>Week: {w['pts']} pts from {w['n']} games (Ø {w['pts'] / w['n']:.2f})</b>",
            f"🎯 {h[4]} exact · ✅ {h[3]} goal diff · ☑️ {h[2]} winner · ❌ {h[0]}",
            f"Expected {w['exp']:.1f} pts → {diff:+.1f} ({'luckier' if diff >= 0 else 'unluckier'} than average)",
            f"\"Favourite wins 2:1\" would have scored {w['fav']} pts",
        ]
        if w["changed"]:
            lines.append(f"Late updates: {w['changed']} tip(s) changed → {w['pts'] - w['first']:+d} pts vs. the first tips")

    season = score_entries([m for m in all_matches if m.has_result], sent)
    if season["n"]:
        lines.append(f"Season so far: {season['pts']} pts from {season['n']} tipped games "
                     f"(Ø {season['pts'] / season['n']:.2f})")

    upcoming = sorted((m for m in all_matches if not m.finished and m.kickoff > now), key=lambda m: m.kickoff)
    if upcoming:
        nxt = upcoming[0].kickoff.astimezone(BERLIN)
        lines.append("")
        if upcoming[0].kickoff - now > timedelta(days=10):
            lines.append(f"⏸ Break: next game {nxt:%a %d.%m. %H:%M}. You can pause the cron job until "
                         f"{(nxt - timedelta(days=1)):%d.%m.}")
        else:
            soon = [m for m in upcoming if m.kickoff - now <= timedelta(days=8)]
            bad = [m for m in soon if not covered(m.kickoff)]
            lines.append(f"Next game {nxt:%a %d.%m. %H:%M} · "
                         + (f"all {len(soon)} kickoffs in the next 8 days are covered by the timer ✓" if not bad
                            else f"⚠️ {len(bad)} kickoff(s) NOT covered by the timer"))
    return "\n".join(lines)
