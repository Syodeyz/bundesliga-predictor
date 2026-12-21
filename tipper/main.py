"""Triggered by cron-job.org jobs the bot books itself (see planner.py), or by hand.

- First tip: when a match kicks off within LEAD_MAX minutes (default 30).
- Re-check: later runs fetch fresh odds for matches already tipped and send an
  UPDATE when the best tip changes clearly, or the 1/X/2 probabilities move a lot.
- Nothing is sent less than LEAD_MIN minutes before kickoff (default 5).

Environment:
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_IDS (comma separated)
  ODDS_API_KEY
  CALLMEBOT_RECIPIENTS  optional, "+4917...:apikey,+4915...:apikey"
  LEAD_MIN / LEAD_MAX   optional window in minutes before kickoff (default 5 / 30)
  CRONJOB_API_KEY       cron-job.org API key, for --plan

CLI:
  python -m tipper.main --dry-run           print instead of sending, keep state
  python -m tipper.main --now 2026-12-12T14:00:00Z --dry-run   simulate a time
  python -m tipper.main --next --demo --dry-run   invented odds (no API key needed)
  python -m tipper.main --test-message      send a hello to check the setup
  python -m tipper.main --plan [--dry-run]  book the timer runs for the next days
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import random
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import fixtures, fmt, notify, odds, planner, review
from .model import analyse
from .timing import week_key

STATE_FILE = Path(__file__).resolve().parent.parent / "state" / "sent.json"
BERLIN = ZoneInfo("Europe/Berlin")
# Long-run Bundesliga average when no odds can be fetched
FALLBACK = odds.MarketOdds(0.44, 0.25, 0.31, 0.55, "⚠️ NO ODDS found, league-average guess, check manually")

MIN_GAIN = 0.03      # switch the tip only if the new one is worth this many more expected points
SWING = 0.08         # report a 1/X/2 probability move of 8 percentage points or more
RECHECK_GAP = timedelta(minutes=6)  # don't re-check the same match twice within this time
REVIEW_LOOKBACK = timedelta(days=4)  # review a week only if its games ended this recently


# ---------------------------------------------------------------- state
def load_state() -> dict:
    state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
    state.setdefault("sent", {})
    state.setdefault("reviews", {})   # calendar week -> when the review was sent
    for old in ("heartbeat", "warned"):  # no longer used
        state.pop(old, None)
    for mid, v in state["sent"].items():  # old format: just a timestamp
        if isinstance(v, str):
            state["sent"][mid] = {"at": v}
    return state


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    state["sent"] = dict(sorted(state["sent"].items(), key=lambda kv: kv[1]["at"])[-400:])
    STATE_FILE.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- formatting
def header(kickoff: datetime, matchday: str) -> str:
    local = kickoff.astimezone(BERLIN)
    return f"⚽ <b>{local:%a %d.%m. · %H:%M}</b> · {matchday}"


def tip_message(kickoff: datetime, items: list, footer: str) -> str:
    """items: (match, tip, odds). Aligned tips on top, details folded away."""
    rows, info = [], ["<b>Details</b>"]
    for m, tip, mo in items:
        note = []
        if tip.runner_up and tip.expected_points - tip.runner_up[2] < MIN_GAIN:
            note.append(f"or {tip.runner_up[0]}:{tip.runner_up[1]}")
        if max(tip.p_home, tip.p_draw, tip.p_away) < fmt.CLOSE:
            note.append("⚖️")
        rows.append((m.home_short, m.away_short, tip.score, " ".join(note)))
        info += ["", f"<b>{m.home_short} – {m.away_short}</b>",
                 fmt.outcomes((tip.p_home, tip.p_draw, tip.p_away)),
                 f"Goals expected {tip.lam_home:.1f} : {tip.lam_away:.1f} · {tip.expected_points:.2f} pts"]
    out = [header(kickoff, items[0][0].matchday), "", fmt.pre(fmt.tip_rows(rows))]
    if any(mo is FALLBACK for _, _, mo in items):
        out.append("⚠️ <b>No odds</b> for some games: league-average guess, check manually")
    if any(fmt.CLOSE > max(t.p_home, t.p_draw, t.p_away) for _, t, _ in items):
        out.append("⚖️ = close game")
    return "\n".join(out + [fmt.details(info + ["", footer])])


def demo_odds(m: fixtures.Match) -> odds.MarketOdds:
    rnd = random.Random(m.id)
    ph = rnd.uniform(0.15, 0.75)
    pd = min(0.3, (1 - ph) * 0.45)
    return odds.MarketOdds(ph, pd, 1 - ph - pd, rnd.uniform(0.4, 0.7), "DEMO odds (invented)")


# ---------------------------------------------------------------- sending
def chat_ids() -> list[str]:
    return [c.strip() for c in os.getenv("TELEGRAM_CHAT_IDS", "").split(",") if c.strip()]


def callmebot_recipients() -> list[tuple[str, str]]:
    out = []
    for item in os.getenv("CALLMEBOT_RECIPIENTS", "").split(","):
        if ":" in item:
            phone, key = item.strip().rsplit(":", 1)
            out.append((phone, key))
    return out


def send(text: str) -> list[str]:
    errors = []
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    if token and chat_ids():
        errors += notify.send_telegram(token, chat_ids(), text)
    if callmebot_recipients():
        errors += notify.send_callmebot(callmebot_recipients(), text)
    if not (token and chat_ids()) and not callmebot_recipients():
        errors.append("no recipients configured")
    return errors


def deliver(text: str, dry_run: bool) -> bool:
    """True if at least one recipient got the message (always True in a dry run)."""
    print(text, "\n")
    if dry_run:
        return True
    errs = send(text)
    if errs:
        print("\n".join(errs), file=sys.stderr)
    return len(errs) < max(1, len(chat_ids()) + len(callmebot_recipients()))


# ---------------------------------------------------------------- main logic
class OddsSource:
    """Fetches odds at most once per run, only when needed."""

    def __init__(self, demo: bool):
        self.demo, self.events, self.error, self.remaining, self.loaded = demo, [], None, None, False

    def get(self, m: fixtures.Match) -> odds.MarketOdds | None:
        if self.demo:
            return demo_odds(m)
        if not self.loaded:
            self.loaded = True
            try:
                key = os.getenv("ODDS_API_KEY", "")
                if not key:
                    raise RuntimeError("ODDS_API_KEY not set")
                self.events, self.remaining = odds.fetch_events(key)
            except Exception as e:
                self.error = str(e)[:150]
                print("odds error:", self.error, file=sys.stderr)
        ev = odds.find_event(m, self.events)
        mo = odds.market_odds(ev) if ev else None
        if mo is None:
            print(f"no odds for {m.home} - {m.away}", file=sys.stderr)
        return mo

    def footer(self, sources: set[str]) -> str:
        note = "Odds: " + ", ".join(sorted(sources))
        if self.error:
            note += f" · odds error: {self.error}"
        if self.remaining:
            note += f" · API credits left: {self.remaining}"
        return f"<i>{note}</i>"


def run(now: datetime, dry_run: bool, demo: bool) -> int:
    lead_min = float(os.getenv("LEAD_MIN", "5"))
    lead_max = float(os.getenv("LEAD_MAX", "30"))
    state = load_state()
    sent = state["sent"]
    changed = False

    def in_window(m):
        mins = (m.kickoff - now).total_seconds() / 60
        return not m.finished and lead_min <= mins <= lead_max

    all_matches = fixtures.get_matches(now)
    matches = [m for m in all_matches if in_window(m)]
    new = [m for m in matches if str(m.id) not in sent]
    recheck = [m for m in matches if "tip" in sent.get(str(m.id), {})
               and now - datetime.fromisoformat(sent[str(m.id)]["checked"]) >= RECHECK_GAP]
    print(f"{now:%Y-%m-%d %H:%M} UTC: {len(new)} new, {len(recheck)} to re-check")
    src = OddsSource(demo)

    # ---- first tips, one message per kickoff time
    groups = defaultdict(list)
    for m in new:
        groups[m.kickoff].append(m)
    for kickoff, group in sorted(groups.items()):
        items, sources, entries = [], set(), {}
        for m in group:
            mo = src.get(m) or FALLBACK
            tip, _ = analyse(mo.p_home, mo.p_draw, mo.p_away, mo.p_over)
            sources.add(mo.source)
            items.append((m, tip, mo))
            entries[str(m.id)] = {
                "at": now.isoformat(timespec="minutes"), "checked": now.isoformat(timespec="minutes"),
                "tip": [tip.home_goals, tip.away_goals], "first_tip": [tip.home_goals, tip.away_goals],
                "exp": round(tip.expected_points, 4),
                "p": [round(tip.p_home, 4), round(tip.p_draw, 4), round(tip.p_away, 4)],
                "fallback": mo is FALLBACK}
        text = tip_message(kickoff, items, src.footer(sources))
        if deliver(text, dry_run):
            sent.update(entries)
            changed = True

    # ---- re-checks: only report clear changes
    groups = defaultdict(list)
    for m in recheck:
        entry = copy.deepcopy(sent[str(m.id)])
        entry["checked"] = now.isoformat(timespec="minutes")
        mo = src.get(m)
        line = None
        if mo is not None:
            tip, ev = analyse(mo.p_home, mo.p_draw, mo.p_away, mo.p_over)
            old_h, old_a = entry["tip"]
            new_p = [tip.p_home, tip.p_draw, tip.p_away]
            moved = max(abs(a - b) for a, b in zip(new_p, entry["p"]))
            gain = tip.expected_points - ev[old_h, old_a]
            name = f"<b>{m.home_short} – {m.away_short}</b>"
            same = (tip.home_goals, tip.away_goals) == (old_h, old_a)
            if entry.get("fallback"):
                change = f"keep <b>{tip.score}</b>" if same else f"<s>{old_h}:{old_a}</s> ➜ <b>{tip.score}</b>"
                line = f"{name}   {change}\nNow based on real odds: {fmt.outcomes(new_p)}"
            elif not same and gain >= MIN_GAIN:
                line = (f"{name}   <s>{old_h}:{old_a}</s> ➜ <b>{tip.score}</b>\n"
                        f"{fmt.move(new_p, entry['p'], (tip.home_goals, tip.away_goals))}")
            elif moved >= SWING:
                line = (f"ℹ️ {name}: keep <b>{old_h}:{old_a}</b> · "
                        f"{fmt.move(new_p, entry['p'])}")
                entry["p"] = [round(x, 4) for x in new_p]
            if line and not line.startswith("ℹ️"):
                entry.setdefault("first_tip", [old_h, old_a])
                entry.update(tip=[tip.home_goals, tip.away_goals], fallback=False,
                             p=[round(x, 4) for x in new_p], exp=round(tip.expected_points, 4))
            groups[m.kickoff].append((m, line, entry, mo.source))
        else:
            sent[str(m.id)]["checked"] = entry["checked"]
            changed = True
    for kickoff, items in sorted(groups.items()):
        lines = [line for _, line, _, _ in items if line]
        ok = True
        if lines:
            sources = {s for _, line, _, s in items if line}
            when = f"{kickoff.astimezone(BERLIN):%H:%M}"
            top = (f"🔄 <b>CHANGE YOUR TIP</b> · {when} games" if any(not x.startswith("ℹ️") for x in lines)
                   else f"ℹ️ <b>Odds moved</b> · {when} games, tips stay")
            text = "\n".join([top, "", "\n\n".join(lines), "", src.footer(sources)])
            ok = deliver(text, dry_run)
        for m, line, entry, _ in items:
            if ok or not line:
                sent[str(m.id)] = entry
            else:  # update reached nobody: only record the check time, retry next run
                sent[str(m.id)]["checked"] = sent[str(m.id)].get("checked", entry["checked"])
            changed = True
        if not lines:
            print(f"re-check {kickoff:%H:%M}: no significant change")

    # ---- weekly review once every game of a calendar week is finished
    for week in due_reviews(all_matches, state, now):
        week_games = [m for m in all_matches if week_key(m.kickoff) == week]
        if not any("tip" in sent.get(str(m.id), {}) for m in week_games):
            state["reviews"][week] = "skipped: no tips"
            changed = True
            continue
        if deliver(review.build(week, all_matches, sent, now), dry_run):
            state["reviews"][week] = now.isoformat(timespec="minutes")
            changed = True

    if changed and not dry_run:
        save_state(state)
    return 0


def due_reviews(all_matches, state, now) -> list[str]:
    """Calendar weeks with a recently finished game whose games are all done and not yet reviewed."""
    recent = {week_key(m.kickoff) for m in all_matches
              if m.finished and timedelta(0) <= now - m.kickoff <= REVIEW_LOOKBACK}
    due = []
    for week in sorted(recent - set(state["reviews"])):
        games = [m for m in all_matches if week_key(m.kickoff) == week]
        if all(m.has_result for m in games):
            due.append(week)
    return due


def send_review(now: datetime, week: str | None, dry_run: bool) -> int:
    """Send a review on demand (ignores whether it was already sent)."""
    state = load_state()
    all_matches = fixtures.get_matches(now)
    if not week:  # latest week with a finished game
        done = [m for m in all_matches if m.has_result]
        if not done:
            print("no finished games yet")
            return 1
        week = week_key(max(done, key=lambda m: m.kickoff).kickoff)
    return 0 if deliver(review.build(week, all_matches, state["sent"], now), dry_run) else 1


def run_plan(now: datetime, dry_run: bool) -> int:
    """Send any due review, then book the cron-job.org runs for the coming days."""
    run(now, dry_run, demo=False)
    matches = fixtures.get_matches(now)
    try:
        if dry_run and not os.getenv("CRONJOB_API_KEY"):
            res = planner.plan(matches, now, dry_run=True)
        else:
            res = planner.plan(matches, now, dry_run=dry_run)
    except Exception as e:
        print("planning failed:", e, file=sys.stderr)
        deliver("⚠️ <b>Timer planning failed</b>\n\n" + str(e)[:300] + "\n\nTips will NOT arrive "
                "automatically until this is fixed. Run the workflow with mode <b>plan</b> again, or "
                "mode <b>run</b> 5–55 min before each kickoff.", dry_run)
        return 1
    for label, items in (("created", res.created), ("deleted", res.deleted), ("kept", res.kept)):
        for t in items:
            print(f"{label}: {t}")
    print(f"cron-job.org API calls: {res.api_calls}")
    if res.created or dry_run:
        deliver(planner.summary(res, matches, now), dry_run)
    return 0


def preview(now: datetime, dry_run: bool) -> bool:
    """Layout preview: the next kickoff time with invented odds."""
    upcoming = [m for m in fixtures.get_matches(now) if not m.finished and m.kickoff > now]
    if not upcoming:
        return True
    ko = min(m.kickoff for m in upcoming)
    items = []
    for m in (m for m in upcoming if m.kickoff == ko):
        mo = demo_odds(m)
        items.append((m, analyse(mo.p_home, mo.p_draw, mo.p_away, mo.p_over)[0], mo))
    text = tip_message(ko, items, "<i>Odds: invented for this preview</i>")
    return deliver("👀 <b>PREVIEW</b> · invented odds, not a real tip\n\n" + text, dry_run)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--now", help="simulate this UTC time, e.g. 2026-12-12T14:00:00Z")
    ap.add_argument("--next", action="store_true", help="simulate 20 min before the next kickoff")
    ap.add_argument("--test-message", action="store_true")
    ap.add_argument("--plan", action="store_true", help="book the cron-job.org runs for the next days")
    ap.add_argument("--review", nargs="?", const="latest", help="send the review of a week now, e.g. 2026-W51")
    a = ap.parse_args()
    if a.test_message:
        ok = deliver("✅ Bundesliga tip bot is connected. Tips arrive ~20–30 min before each kickoff.", a.dry_run)
        return 0 if ok and preview(datetime.now(timezone.utc), a.dry_run) else 1
    now = (datetime.fromisoformat(a.now.replace("Z", "+00:00")) if a.now
           else datetime.now(timezone.utc))
    if a.plan:
        return run_plan(now, a.dry_run)
    if a.review:
        return send_review(now, None if a.review == "latest" else a.review, a.dry_run)
    if a.next:  # pretend it is 20 minutes before the next kickoff
        upcoming = [m.kickoff for m in fixtures.get_matches(now) if not m.finished and m.kickoff > now]
        if upcoming:
            now = min(upcoming) - timedelta(minutes=20)
    return run(now, a.dry_run, a.demo)


if __name__ == "__main__":
    sys.exit(main())
