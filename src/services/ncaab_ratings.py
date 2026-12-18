"""Men's college basketball team ratings (research sport ``ncaab``).

Opponent- and venue-adjusted efficiency, the public KenPom/Torvik method
rebuilt from its published description (no code copied):

- Each game gives two observations, one per offense:
  ``100 * points / possessions = mean + off[team] + def[opponent] + home_edge * venue``
  with venue +1 for the home offense, -1 for the away offense and 0 at a
  neutral site. ``def`` is points *allowed* above average, so lower is better.
- Possessions come from the team box score
  (``FGA - OREB + TOV + 0.475 * FTA``, averaged over both teams). Tempo is
  fitted the same way on possessions per 40 minutes:
  ``poss40 = mean_tempo + tempo[home] + tempo[away]``.
- Both are weighted ridge regressions pulled toward a prior: last season's
  final rating times ``carryover`` (roster turnover makes college ratings
  regress hard), worth ``prior_games`` games of evidence. Recent games can
  be weighted up with ``half_life_days``.
- Blowouts can be damped (``blowout_cap``): beyond the cap, only
  ``blowout_slope`` of a game's per-100 margin counts, split evenly between
  the two offenses, so garbage time does not inflate a rating.
- A game prediction is the expected margin at the expected pace;
  ``P(win) = Phi(margin / sigma)``.

Games without a box score (a few percent, mostly ESPN gaps) still count:
their possessions are imputed from the tempo fit.

Pure numpy/scipy, no database access - the loader lives in
``scripts/research_ncaab_model.py`` and callers pass ``GameRow`` lists, so
backtests replay exactly the math a live forecast would use.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np
from scipy import sparse

from src.utils.odds_math import normal_cdf

FT_WEIGHT = 0.475  # share of free-throw attempts that end a possession
REGULATION_MINUTES = 40
OT_MINUTES = 5


def possessions(fga: float, oreb: float, tov: float, fta: float) -> float:
    return fga - oreb + tov + FT_WEIGHT * fta


@dataclass(frozen=True)
class GameRow:
    game_id: str
    season: int
    day: date  # local (US Eastern) game date
    home: str
    away: str
    home_pts: int
    away_pts: int
    neutral: bool
    poss: float | None = None  # mean of both teams' possession estimates
    periods: int = 2  # 2 halves + one per overtime
    note: str | None = None


@dataclass(frozen=True)
class Params:
    prior_games: float = 5.0  # ridge strength toward the prior, in games of evidence
    carryover: float = 0.6  # share of last season's (relative) rating kept as this season's prior
    half_life_days: float | None = None  # None = every game counts equally
    sigma: float = 11.0  # sd of the final margin around the prediction
    blowout_cap: float | None = None  # per-100 margin beyond which a game's margin is damped
    blowout_slope: float = 0.5  # share of the margin beyond the cap that still counts (0 = hard cap)


@dataclass(frozen=True)
class TeamRating:
    off: float  # adjusted points scored per 100 possessions vs an average defense
    dfn: float  # adjusted points allowed per 100 possessions vs an average offense
    tempo: float  # adjusted possessions per 40 minutes vs an average opponent
    games: int

    @property
    def net(self) -> float:
        return self.off - self.dfn


@dataclass
class Ratings:
    as_of: date
    mean_eff: float
    home_edge: float  # per-100 efficiency boost for the home offense (and drag on the away one)
    mean_tempo: float
    teams: dict[str, TeamRating] = field(default_factory=dict)
    sigma: float = 11.0

    def team(self, team: str) -> TeamRating:
        return self.teams.get(team) or TeamRating(self.mean_eff, self.mean_eff, self.mean_tempo, 0)

    def predict(self, home: str, away: str, neutral: bool = True) -> tuple[float, float, float]:
        """(home margin, total points, possessions) expected for one game."""
        h, a = self.team(home), self.team(away)
        venue = 0.0 if neutral else self.home_edge
        poss = h.tempo + a.tempo - self.mean_tempo
        eff_h = h.off + a.dfn - self.mean_eff + venue
        eff_a = a.off + h.dfn - self.mean_eff - venue
        return (eff_h - eff_a) * poss / 100.0, (eff_h + eff_a) * poss / 100.0, poss

    def win_prob(self, team: str, opponent: str, *, neutral: bool = True) -> float:
        """P(team beats opponent); ``team`` is the home side when not neutral."""
        margin, _, _ = self.predict(team, opponent, neutral)
        return normal_cdf(margin / self.sigma)

    def relative(self) -> dict[str, tuple[float, float, float]]:
        """Each team's (off, def, tempo) deviation from the mean - what carries into next season's prior."""
        return {
            t: (r.off - self.mean_eff, r.dfn - self.mean_eff, r.tempo - self.mean_tempo)
            for t, r in self.teams.items()
        }

    def ranked(self) -> list[tuple[str, TeamRating]]:
        return sorted(self.teams.items(), key=lambda kv: kv[1].net, reverse=True)


def _ridge(rows: list[tuple[list[int], list[float]]], y: np.ndarray, w: np.ndarray,
           n_params: int, penalty: np.ndarray, target: np.ndarray) -> np.ndarray:
    """Solve (X'WX + diag(penalty)) b = X'Wy + penalty * target for a sparse X."""
    data, ri, ci = [], [], []
    for i, (cols, vals) in enumerate(rows):
        ri.extend([i] * len(cols))
        ci.extend(cols)
        data.extend(vals)
    x = sparse.csr_matrix((data, (ri, ci)), shape=(len(rows), n_params))
    xw = x.T.multiply(w)  # n_params x n_rows
    lhs = (xw @ x).toarray() + np.diag(penalty)
    rhs = xw @ y + penalty * target
    return np.linalg.solve(lhs, rhs)


def fit(games: list[GameRow], as_of: date, params: Params = Params(), prior: Ratings | None = None) -> Ratings:
    """Ratings from every game strictly before ``as_of`` (no lookahead)."""
    played = [g for g in games if g.day < as_of]
    prior_rel = prior.relative() if prior is not None else {}
    names = sorted({g.home for g in played} | {g.away for g in played} | set(prior_rel))
    if not names:
        return Ratings(as_of, 100.0, 0.0, 68.0, {}, params.sigma)
    idx = {t: i for i, t in enumerate(names)}
    n = len(names)
    if played:
        age = np.array([(as_of - g.day).days for g in played], dtype=float)
        recency = 0.5 ** (age / params.half_life_days) if params.half_life_days else np.ones(len(played))
    else:
        recency = np.ones(0)
    games_played = {t: 0 for t in names}
    for g in played:
        games_played[g.home] += 1
        games_played[g.away] += 1
    k = params.carryover
    lam = params.prior_games

    # Tempo: [mean_tempo, tempo_0..tempo_n-1]
    t_rows, t_y, t_w = [], [], []
    for g, wt in zip(played, recency):
        if g.poss is None:
            continue
        minutes = REGULATION_MINUTES + OT_MINUTES * max(0, g.periods - 2)
        t_rows.append(([0, 1 + idx[g.home], 1 + idx[g.away]], [1.0, 1.0, 1.0]))
        t_y.append(g.poss * REGULATION_MINUTES / minutes)
        t_w.append(wt)
    t_target = np.zeros(n + 1)
    t_pen = np.full(n + 1, lam)
    t_pen[0] = 0.0  # league means are unpenalised; the team ridge identifies them
    for t, (_, _, tr) in prior_rel.items():
        t_target[1 + idx[t]] = k * tr
    if t_rows:
        tb = _ridge(t_rows, np.array(t_y), np.array(t_w), n + 1, t_pen, t_target)
    else:
        tb = t_target.copy()
        tb[0] = prior.mean_tempo if prior is not None else 68.0
    mean_tempo = float(tb[0])

    # Efficiency: [mean_eff, home_edge, off_0..off_n-1, def_0..def_n-1]
    e_rows, e_y, e_w = [], [], []
    for g, wt in zip(played, recency):
        hi, ai = idx[g.home], idx[g.away]
        poss = g.poss if g.poss is not None else float(tb[0] + tb[1 + hi] + tb[1 + ai])
        if poss <= 0:
            continue
        venue = 0.0 if g.neutral else 1.0
        h_eff, a_eff = 100.0 * g.home_pts / poss, 100.0 * g.away_pts / poss
        if params.blowout_cap is not None and abs(h_eff - a_eff) > params.blowout_cap:
            margin = h_eff - a_eff
            damped = np.sign(margin) * (params.blowout_cap + (abs(margin) - params.blowout_cap) * params.blowout_slope)
            mid = (h_eff + a_eff) / 2
            h_eff, a_eff = mid + damped / 2, mid - damped / 2
        e_rows.append(([0, 1, 2 + hi, 2 + n + ai], [1.0, venue, 1.0, 1.0]))
        e_y.append(h_eff)
        e_rows.append(([0, 1, 2 + ai, 2 + n + hi], [1.0, -venue, 1.0, 1.0]))
        e_y.append(a_eff)
        e_w.extend([wt, wt])
    e_target = np.zeros(2 * n + 2)
    e_pen = np.full(2 * n + 2, lam)
    e_pen[0] = 0.0
    e_pen[1] = 1e-6  # pins home_edge to 0 when every game is neutral
    for t, (o, d, _) in prior_rel.items():
        e_target[2 + idx[t]] = k * o
        e_target[2 + n + idx[t]] = k * d
    if e_rows:
        eb = _ridge(e_rows, np.array(e_y), np.array(e_w), 2 * n + 2, e_pen, e_target)
    else:
        eb = e_target.copy()
        eb[0] = prior.mean_eff if prior is not None else 100.0
        eb[1] = prior.home_edge if prior is not None else 0.0
    mean_eff, home_edge = float(eb[0]), float(eb[1])

    teams = {
        t: TeamRating(
            off=mean_eff + float(eb[2 + i]),
            dfn=mean_eff + float(eb[2 + n + i]),
            tempo=mean_tempo + float(tb[1 + i]),
            games=games_played[t],
        )
        for t, i in idx.items()
    }
    return Ratings(as_of, mean_eff, home_edge, mean_tempo, teams, params.sigma)
