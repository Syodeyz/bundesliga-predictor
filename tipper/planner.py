"""Books the bot's own cron-job.org runs at exact times taken from the fixture list.

For every kickoff time K: runs at K-30, K-20, K-10 (first tip, two re-checks).
For every calendar week: review runs 115/125/135/150 min after its last kickoff.
Plus one fixed planner job (Mon + Thu 09:00) that keeps all of this up to date.

All jobs copy URL, method, headers and body from a disabled template job the user
set up by hand (title TEMPLATE_TITLE), so the GitHub token is never stored here.
Jobs the bot owns have titles starting with PREFIX; nothing else is touched.

Environment: CRONJOB_API_KEY (cron-job.org → Settings → API key, no IP restriction)
"""
from __future__ import annotations

import json
import os
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

import requests

from .fixtures import Match
from .timing import BERLIN, week_key

API = "https://api.cron-job.org"
TEMPLATE_TITLE = "BL-template"
PREFIX = "BL-auto"
PLANNER_TITLE = f"{PREFIX} planner (Mon+Thu 09:00)"
HORIZON = timedelta(days=9)            # book runs for kickoffs this far ahead
TIP_RUNS = (30, 20, 10)                # minutes before kickoff
REVIEW_RUNS = (115, 125, 135, 150)     # minutes after the week's last kickoff
CREATE_PAUSE = 13                      # seconds between creates (limit: 5 per minute)
COPY_FIELDS = ("url", "requestMethod", "extendedData", "auth", "requestTimeout",
               "redirectSuccess", "notification")


@dataclass(frozen=True)
class Slot:
    """One cron-job.org job: one date, every hour x every minute listed (Berlin time)."""
    date: tuple[int, int, int]     # (year, month, day)
    hours: tuple[int, ...]
    minutes: tuple[int, ...]

    @property
    def title(self) -> str:
        y, mo, d = self.date
        times = ",".join(f"{h:02d}" for h in self.hours) + ":" + "/".join(f"{m:02d}" for m in self.minutes)
        return f"{PREFIX} {y}-{mo:02d}-{d:02d} {times}"

    def last_run(self) -> datetime:
        y, mo, d = self.date
        return datetime(y, mo, d, max(self.hours), max(self.minutes), tzinfo=BERLIN)


def run_times(matches: list[Match], now: datetime) -> tuple[list[datetime], dict[str, datetime]]:
    """Berlin times the bot should run, and the planned review start per week."""
    soon = [m for m in matches if not m.finished and now < m.kickoff <= now + HORIZON]
    times = {(m.kickoff - timedelta(minutes=b)).astimezone(BERLIN) for m in soon for b in TIP_RUNS}
    reviews = {}
    for week in {week_key(m.kickoff) for m in soon}:
        games = [m for m in matches if week_key(m.kickoff) == week]
        last = max(m.kickoff for m in games)
        if last <= now + HORIZON:  # the whole week is visible
            reviews[week] = (last + timedelta(minutes=REVIEW_RUNS[0])).astimezone(BERLIN)
            times |= {(last + timedelta(minutes=a)).astimezone(BERLIN) for a in REVIEW_RUNS}
    # Past times are kept on purpose: job titles then stay the same all day (no needless re-creating)
    return sorted(t.replace(second=0, microsecond=0) for t in times), reviews


def to_slots(times: list[datetime]) -> list[Slot]:
    """Fewest jobs whose runs are exactly these times: per date, hours sharing the same minutes."""
    by_date = defaultdict(lambda: defaultdict(set))
    for t in times:
        by_date[(t.year, t.month, t.day)][t.hour].add(t.minute)
    slots = []
    for date, hours in sorted(by_date.items()):
        by_minutes = defaultdict(list)
        for h, mins in hours.items():
            by_minutes[tuple(sorted(mins))].append(h)
        for mins, hs in sorted(by_minutes.items(), key=lambda kv: min(kv[1])):
            slots.append(Slot(date, tuple(sorted(hs)), mins))
    return slots


def schedule_of(slot: Slot) -> dict:
    y, mo, d = slot.date
    # 3 h margin: correct whether cron-job.org reads expiresAt as Berlin time or UTC
    exp = slot.last_run() + timedelta(hours=3)
    return {"timezone": "Europe/Berlin", "expiresAt": int(exp.strftime("%Y%m%d%H%M%S")),
            "hours": list(slot.hours), "mdays": [d], "months": [mo], "minutes": list(slot.minutes),
            "wdays": [-1]}


PLANNER_SCHEDULE = {"timezone": "Europe/Berlin", "expiresAt": 0, "hours": [9], "mdays": [-1],
                    "months": [-1], "minutes": [0], "wdays": [1, 4]}


class CronJobs:
    def __init__(self, key: str):
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        self.calls = 0

    def _req(self, method: str, path: str, body: dict | None = None) -> dict:
        self.calls += 1
        r = self.s.request(method, API + path, data=json.dumps(body) if body is not None else None, timeout=30)
        if r.status_code >= 400:
            raise RuntimeError(f"cron-job.org {method} {path}: HTTP {r.status_code} {r.text[:200]}")
        return r.json() if r.content else {}

    def jobs(self) -> list[dict]:
        return self._req("GET", "/jobs").get("jobs", [])

    def details(self, job_id: int) -> dict:
        return self._req("GET", f"/jobs/{job_id}")["jobDetails"]

    def create(self, job: dict) -> int:
        return self._req("PUT", "/jobs", {"job": job})["jobId"]

    def delete(self, job_id: int) -> None:
        self._req("DELETE", f"/jobs/{job_id}")


def with_mode(extended: dict, mode: str) -> dict:
    """Copy of the template's request data with inputs.mode replaced."""
    ext = json.loads(json.dumps(extended or {}))
    try:
        body = json.loads(ext.get("body") or "{}")
        body.setdefault("inputs", {})["mode"] = mode
        ext["body"] = json.dumps(body)
    except ValueError:
        raise RuntimeError("template body is not JSON like {\"ref\":\"main\",\"inputs\":{\"mode\":\"scheduled\"}}")
    return ext


@dataclass
class PlanResult:
    created: list[str]
    deleted: list[str]
    kept: list[str]
    reviews: dict[str, datetime]
    api_calls: int


def plan(matches: list[Match], now: datetime, dry_run: bool = False, api: CronJobs | None = None) -> PlanResult:
    times, reviews = run_times(matches, now)
    wanted = {s.title: s for s in to_slots(times)}
    if dry_run and api is None:
        return PlanResult(sorted(wanted), [], [], reviews, 0)

    api = api or CronJobs(os.environ["CRONJOB_API_KEY"])
    existing = api.jobs()
    template = [j for j in existing if j.get("title", "").strip() == TEMPLATE_TITLE]
    if not template:
        raise RuntimeError(f"no cron-job.org job titled '{TEMPLATE_TITLE}' found (rename your tip job to it)")
    tpl = api.details(template[0]["jobId"])
    base = {k: tpl[k] for k in COPY_FIELDS if k in tpl}

    def job(title: str, schedule: dict, mode: str) -> dict:
        return {**base, "extendedData": with_mode(base.get("extendedData", {}), mode),
                "title": title, "enabled": True, "saveResponses": False, "schedule": schedule}

    ours = {j["title"]: j for j in existing if j.get("title", "").startswith(PREFIX)}
    res = PlanResult([], [], [], reviews, 0)
    for title, j in ours.items():
        if title != PLANNER_TITLE and title not in wanted:
            if not dry_run:
                api.delete(j["jobId"])
            res.deleted.append(title)
    todo = [(t, schedule_of(s), "scheduled") for t, s in wanted.items() if t not in ours]
    if PLANNER_TITLE not in ours:
        todo.insert(0, (PLANNER_TITLE, PLANNER_SCHEDULE, "plan"))
    res.kept = sorted(t for t in ours if t in wanted)
    for i, (title, schedule, mode) in enumerate(todo):
        if not dry_run:
            if i:
                time.sleep(CREATE_PAUSE)
            api.create(job(title, schedule, mode))
        res.created.append(title)
    res.api_calls = api.calls
    return res


def summary(res: PlanResult, matches: list[Match], now: datetime) -> str:
    soon = sorted({m.kickoff for m in matches if not m.finished and now < m.kickoff <= now + HORIZON})
    lines = ["🗓 <b>Timer planned</b>", ""]
    if soon:
        days = defaultdict(list)
        for k in soon:
            k = k.astimezone(BERLIN)
            days[k.date()].append(f"{k:%H:%M}")
        for week, t in res.reviews.items():
            days[t.date()].append(f"📊 ~{t:%H:%M}")
        for day, items in sorted(days.items()):
            lines.append(f"<b>{day:%a %d.%m.}</b>  " + " · ".join(items))
        lines += ["", "Tips ~30 min before each kickoff · 📊 = weekly review"]
    else:
        upcoming = [m.kickoff for m in matches if not m.finished and m.kickoff > now]
        nxt = f"{min(upcoming).astimezone(BERLIN):%a %d.%m. %H:%M}" if upcoming else "not scheduled yet"
        lines.append(f"No games in the next {HORIZON.days} days (next: {nxt}). Only the planner runs (Mon+Thu).")
    lines += ["", f"<i>{len(res.created)} jobs created, {len(res.deleted)} removed, {len(res.kept)} kept</i>"]
    return "\n".join(lines)
