"""Message layout for Telegram (HTML). Kept short so it reads well on a phone."""
from __future__ import annotations

from html import escape

NAME_MAX = 11      # team name width in the aligned lists
CLOSE = 0.40       # no outcome above this probability → ⚖️ close game


def short(name: str, width: int = NAME_MAX) -> str:
    return name if len(name) <= width else name[:width - 1].rstrip() + "."


def pct(p: float) -> str:
    return f"{round(p * 100)}%"


def outcomes(p) -> str:
    return f"Home {pct(p[0])} · Draw {pct(p[1])} · Away {pct(p[2])}"


def pre(lines: list[str]) -> str:
    return "<pre>" + escape("\n".join(lines)) + "</pre>"


def details(lines: list[str]) -> str:
    """Folded section; Telegram shows the first line and opens the rest on tap."""
    return "<blockquote expandable>" + "\n".join(lines) + "</blockquote>"


def tip_rows(rows: list[tuple[str, str, str, str]]) -> list[str]:
    """rows: (home, away, tip, note) → aligned 'Home – Away   1:0  note' lines."""
    hw = max(len(short(h)) for h, _, _, _ in rows)
    aw = max(len(short(a)) for _, a, _, _ in rows)
    return [f"{short(h):<{hw}} – {short(a):<{aw}}  {t}{'  ' + n if n else ''}" for h, a, t, n in rows]


def move(new, old, tip: tuple[int, int] | None = None) -> str:
    """'Away win now 48% (was 36%)': the outcome of the new tip, else the one that moved most."""
    names = ("Home win", "Draw", "Away win")
    if tip:
        i = 0 if tip[0] > tip[1] else 1 if tip[0] == tip[1] else 2
    else:
        i = max(range(3), key=lambda k: abs(new[k] - old[k]))
    return f"{names[i]} now {pct(new[i])} (was {pct(old[i])})"
