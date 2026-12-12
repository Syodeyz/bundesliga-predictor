"""Turn bookmaker odds into a score tip that maximises expected Tippspiel points.

Steps:
1. Remove the bookmaker margin from the odds -> fair probabilities.
2. Find expected goals (home, away) and a Dixon-Coles low-score correction
   whose score distribution reproduces those probabilities.
3. For every candidate tip, sum points over all possible results weighted by
   their probability, and pick the tip with the highest expected points.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize
from scipy.stats import poisson

MAX_GOALS = 10  # score grid 0..10 per team (probability beyond is negligible)

# CHECK24 Tippspiel scoring
PTS_EXACT = 4
PTS_DIFF = 3  # correct goal difference, including any draw when a draw was tipped
PTS_TENDENCY = 2


def points(tip_h: int, tip_a: int, res_h: int, res_a: int) -> int:
    if tip_h == res_h and tip_a == res_a:
        return PTS_EXACT
    if tip_h - tip_a == res_h - res_a:
        return PTS_DIFF
    if np.sign(tip_h - tip_a) == np.sign(res_h - res_a):
        return PTS_TENDENCY
    return 0


_G = np.arange(MAX_GOALS + 1)
# points table P[tip_h, tip_a, res_h, res_a], built once
_POINTS = np.zeros((MAX_GOALS + 1,) * 4)
for th in _G:
    for ta in _G:
        for rh in _G:
            for ra in _G:
                _POINTS[th, ta, rh, ra] = points(th, ta, rh, ra)


def devig(*odds: float) -> np.ndarray:
    """Decimal odds -> fair probabilities (proportional margin removal)."""
    inv = 1.0 / np.asarray(odds, dtype=float)
    return inv / inv.sum()


def score_matrix(lam_h: float, lam_a: float, rho: float = 0.0) -> np.ndarray:
    """P[h, a] for a Dixon-Coles model (rho=0 gives independent Poisson)."""
    m = np.outer(poisson.pmf(_G, lam_h), poisson.pmf(_G, lam_a))
    if rho:
        m[0, 0] *= 1 - lam_h * lam_a * rho
        m[0, 1] *= 1 + lam_h * rho
        m[1, 0] *= 1 + lam_a * rho
        m[1, 1] *= 1 - rho
        m = np.clip(m, 0, None)
    return m / m.sum()


def outcome_probs(m: np.ndarray) -> tuple[float, float, float, float]:
    """(home, draw, away, over 2.5) from a score matrix."""
    h, a = np.meshgrid(_G, _G, indexing="ij")
    return (
        float(m[h > a].sum()),
        float(m[h == a].sum()),
        float(m[h < a].sum()),
        float(m[h + a > 2].sum()),
    )


def fit(p_home: float, p_draw: float, p_away: float, p_over: float | None = None,
        fit_rho: bool = True) -> tuple[float, float, float]:
    """Find (lam_h, lam_a, rho) matching the market probabilities."""
    target = np.array([p_home, p_draw, p_away])

    def loss(x):
        lh, la = np.exp(x[0]), np.exp(x[1])
        rho = x[2] if fit_rho else 0.0
        ph, pd, pa, po = outcome_probs(score_matrix(lh, la, rho))
        err = np.sum((np.array([ph, pd, pa]) - target) ** 2)
        if p_over is not None:
            err += (po - p_over) ** 2
        return err

    # start: total goals ~2.9, split by strength
    x0 = [np.log(1.6), np.log(1.2), -0.05]
    bounds = [(np.log(0.1), np.log(6)), (np.log(0.1), np.log(6)), (-0.25, 0.15)]
    if not fit_rho:
        x0, bounds = x0[:2] + [0.0], bounds[:2] + [(0.0, 0.0)]
    # without O/U info there are only 2 free targets: keep rho at a typical value
    if p_over is None and fit_rho:
        bounds[2] = (-0.06, -0.06)
        x0[2] = -0.06
    res = minimize(loss, x0, bounds=bounds, method="L-BFGS-B")
    return float(np.exp(res.x[0])), float(np.exp(res.x[1])), float(res.x[2])


@dataclass
class Tip:
    home_goals: int
    away_goals: int
    expected_points: float
    p_home: float
    p_draw: float
    p_away: float
    lam_home: float
    lam_away: float
    runner_up: tuple[int, int, float] | None = None

    @property
    def score(self) -> str:
        return f"{self.home_goals}:{self.away_goals}"


def expected_points_table(m: np.ndarray) -> np.ndarray:
    """E[points] for every tip (h, a) given score matrix m."""
    return np.tensordot(_POINTS, m, axes=([2, 3], [0, 1]))


def best_tip(m: np.ndarray, max_tip_goals: int = 5) -> Tip:
    ev = expected_points_table(m)[: max_tip_goals + 1, : max_tip_goals + 1]
    order = np.argsort(ev, axis=None)[::-1]
    (bh, ba), (rh, ra) = (np.unravel_index(i, ev.shape) for i in order[:2])
    ph, pd, pa, _ = outcome_probs(m)
    h, a = np.meshgrid(_G, _G, indexing="ij")
    return Tip(int(bh), int(ba), float(ev[bh, ba]), ph, pd, pa,
               float((m * h).sum()), float((m * a).sum()),
               runner_up=(int(rh), int(ra), float(ev[rh, ra])))


def analyse(p_home: float, p_draw: float, p_away: float,
            p_over: float | None = None) -> tuple[Tip, np.ndarray]:
    """Best tip plus the expected-points table EV[tip_h, tip_a] from fair probabilities."""
    m = score_matrix(*fit(p_home, p_draw, p_away, p_over))
    return best_tip(m), expected_points_table(m)


def tip_from_odds(odd_home: float, odd_draw: float, odd_away: float,
                  odd_over: float | None = None, odd_under: float | None = None) -> Tip:
    ph, pd, pa = devig(odd_home, odd_draw, odd_away)
    p_over = devig(odd_over, odd_under)[0] if odd_over and odd_under else None
    lh, la, rho = fit(ph, pd, pa, p_over)
    return best_tip(score_matrix(lh, la, rho))
