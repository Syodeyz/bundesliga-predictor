"""Run every ~10 minutes. Sends the tips for matches kicking off soon.

Environment:
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_IDS (comma separated)
  ODDS_API_KEY
  CALLMEBOT_RECIPIENTS  optional, "+4917...:apikey,+4915...:apikey"
  LEAD_MIN / LEAD_MAX   optional window in minutes before kickoff (default 8 / 35)

CLI:
  python -m tipper.main --dry-run           print instead of sending, keep state
  python -m tipper.main --now 2026-12-12T14:00:00Z --dry-run   simulate a time
  python -m tipper.main --demo --dry-run    invented odds (no API key needed)
  python -m tipper.main --test-message      send a hello to check the setup
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import fixtures, notify, odds
from .model import tip_from_odds

STATE_FILE = Path(__file__).resolve().parent.parent / "state" / "sent.json"
BERLIN = ZoneInfo("Europe/Berlin")
# Long-run Bundesliga average when no odds can be fetched
FALLBACK = odds.MarketOdds(0.44, 0.25, 0.31, 0.55, "⚠️ NO ODDS found, league-average guess, check manually")


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"sent": {}, "heartbeat": ""}


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    # keep only the last 400 entries
    state["sent"] = dict(sorted(state["sent"].items(), key=lambda kv: kv[1])[-400:])
    STATE_FILE.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def pct(p: float) -> str:
    return f"{round(p * 100)}%"


def format_message(kickoff: datetime, lines: list[str], matchday: str, source_note: str) -> str:
    local = kickoff.astimezone(BERLIN)
    head = f"⚽ <b>Bundesliga · {matchday} · {local:%a %d.%m. %H:%M}</b>"
    return "\n".join([head, "", *lines, "", f"<i>{source_note}</i>"])


def match_line(m: fixtures.Match, mo: odds.MarketOdds) -> str:
    tip = tip_from_odds(*mo.as_decimal())
    line = (f"{m.home_short} – {m.away_short}:  <b>{tip.score}</b>\n"
            f"   1 {pct(tip.p_home)} · X {pct(tip.p_draw)} · 2 {pct(tip.p_away)}"
            f" · Ø goals {tip.lam_home:.1f}–{tip.lam_away:.1f} · exp. {tip.expected_points:.2f} pts")
    if tip.runner_up and tip.expected_points - tip.runner_up[2] < 0.03:
        line += f"\n   (almost as good: {tip.runner_up[0]}:{tip.runner_up[1]})"
    return line


def demo_odds(m: fixtures.Match) -> odds.MarketOdds:
    rnd = random.Random(m.id)
    ph = rnd.uniform(0.15, 0.75)
    pd = min(0.3, (1 - ph) * 0.45)
    return odds.MarketOdds(ph, pd, 1 - ph - pd, rnd.uniform(0.4, 0.7), "DEMO odds (invented)")


def run(now: datetime, dry_run: bool, demo: bool) -> int:
    lead_min = int(os.getenv("LEAD_MIN", "8"))
    lead_max = int(os.getenv("LEAD_MAX", "35"))
    state = load_state()
    changed = False

    # monthly heartbeat commit keeps GitHub from pausing the schedule in the summer break
    month = now.strftime("%Y-%m")
    if state.get("heartbeat") != month:
        state["heartbeat"] = month
        changed = True

    due = [m for m in fixtures.get_matches(now)
           if not m.finished and str(m.id) not in state["sent"]
           and now + timedelta(minutes=lead_min) <= m.kickoff <= now + timedelta(minutes=lead_max)]
    print(f"{now:%Y-%m-%d %H:%M} UTC: {len(due)} match(es) due")

    if due:
        events, remaining, err = [], None, None
        if not demo:
            key = os.getenv("ODDS_API_KEY", "")
            try:
                if not key:
                    raise RuntimeError("ODDS_API_KEY not set")
                events, remaining = odds.fetch_events(key)
            except Exception as e:  # still send a tip, clearly marked
                err = str(e)[:150]
                print("odds error:", err, file=sys.stderr)

        by_kickoff = defaultdict(list)
        for m in due:
            by_kickoff[m.kickoff].append(m)

        errors = []
        for kickoff, group in sorted(by_kickoff.items()):
            lines, sources = [], set()
            for m in group:
                if demo:
                    mo = demo_odds(m)
                else:
                    ev = odds.find_event(m, events)
                    mo = odds.market_odds(ev) if ev else None
                    if mo is None:
                        mo = FALLBACK
                        print(f"no odds for {m.home} - {m.away}", file=sys.stderr)
                sources.add(mo.source)
                lines.append(match_line(m, mo))
            note = "Odds: " + ", ".join(sorted(sources))
            if err:
                note += f" · odds error: {err}"
            if remaining:
                note += f" · API credits left: {remaining}"
            text = format_message(kickoff, lines, group[0].matchday, note)
            print(text, "\n")
            if not dry_run:
                errs = send(text)
                errors += errs
                n_recipients = len(chat_ids()) + len(callmebot_recipients())
                if errs and len(errs) >= n_recipients:
                    continue  # reached nobody: not marked as sent, next run retries
            for m in group:
                state["sent"][str(m.id)] = now.isoformat(timespec="minutes")
            changed = True
        if errors:
            print("\n".join(errors), file=sys.stderr)

    if changed and not dry_run:
        save_state(state)
    return 0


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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--now", help="simulate this UTC time, e.g. 2026-12-12T14:00:00Z")
    ap.add_argument("--next", action="store_true", help="simulate 20 min before the next kickoff")
    ap.add_argument("--test-message", action="store_true")
    a = ap.parse_args()
    if a.test_message:
        errs = send("✅ Bundesliga tip bot is connected. Tips arrive ~30 min before each kickoff.")
        print("\n".join(errs) or "sent")
        return 1 if errs else 0
    now = (datetime.fromisoformat(a.now.replace("Z", "+00:00")) if a.now
           else datetime.now(timezone.utc))
    if a.next:  # pretend it is 20 minutes before the next kickoff
        upcoming = [m.kickoff for m in fixtures.get_matches(now) if not m.finished and m.kickoff > now]
        if upcoming:
            now = min(upcoming) - timedelta(minutes=20)
    return run(now, a.dry_run, a.demo)


if __name__ == "__main__":
    sys.exit(main())
