"""MLB batter and starting-pitcher prop engine, v0 (research; nothing served).

Per plate appearance, seven outcomes: strikeout, walk (incl. HBP), single,
double, triple, home run, other out.

- **Rates.** A batter's rates (per PA) and a pitcher's allowed rates (per
  batter faced) come from this season's and earlier seasons' games, older
  seasons down-weighted by ``season_decay``; each outcome is shrunk toward
  the league rate by its own prior strength (``BAT_PRIOR`` / ``PITCH_PRIOR``
  x ``prior_scale``): strikeout rates stabilise in ~60 PA, singles take
  hundreds. Pitchers' hits allowed are split into singles/doubles/triples by
  the league mix (box scores carry no split, and pitchers barely control it).
- **Matchup.** Odds-ratio combination: q_o ~ batter_o x pitcher_o / league_o
  x park_o, normalised over the seven outcomes. Park factors are each
  venue's outcome rates over the league's, shrunk by ``PARK_PRIOR`` PA.
- **Starter vs bullpen.** The batter in lineup slot s takes the team's PAs
  s, s+9, ...; PA i is against the opposing starter with P(starter's batters
  faced >= i), from a normal around the starter's shrunk mean batters faced.
  Bullpen PAs use all relievers' allowed rates (x park); starters shrink
  toward all starters' rates, not the league's (v0 used the league for both
  and ran ~1.5 points high on hits and 0.17 high on starter strikeouts).
- **Distributions.** Plate appearances per game come from the empirical
  distribution for the lineup slot (home/away); each stat's distribution is
  an exact convolution over PAs, so P(over) at any line reads off directly.
  Starter strikeouts: P(K = k) over batters faced, each faced batter's K
  chance from the opposing lineup in order.

Not yet in v0: platoon splits (need play-by-play), weather, umpires,
lineup uncertainty before lineups post.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import numpy as np

OUTCOMES = ("so", "bb", "s1", "s2", "s3", "hr", "out")
SO, BB, S1, S2, S3, HR, OUT = range(7)
BASES = np.array([0, 0, 1, 2, 3, 4, 0])
HIT = np.array([0, 0, 1, 1, 1, 1, 0])
# Prior strength in PA (batters) / batters faced (pitchers), per outcome except "out".
BAT_PRIOR = np.array([60, 120, 600, 900, 900, 170])
PITCH_PRIOR = np.array([70, 170, 1200, 1200, 1200, 600])
PARK_PRIOR = 4000.0
START_BF_PRIOR = 6.0  # starts of evidence toward the league's starter batters-faced mean
MAX_PA = 7
RATE_FLOOR = 1e-6


@dataclass(frozen=True)
class Params:
    season_decay: float = 0.6  # weight of last season's counts vs this season's
    prior_scale: float = 1.0
    bf_sd: float = 4.5  # spread of a starter's batters faced around his expectation


def batter_counts(line: dict) -> np.ndarray:
    singles = line["h"] - line["d"] - line["t"] - line["hr"]
    c = np.array([line["so"], line["bb"] + line["hbp"], singles, line["d"], line["t"], line["hr"], 0.0])
    c[OUT] = max(line["pa"] - c[:OUT].sum(), 0.0)
    return c


def pitcher_counts(line: dict) -> np.ndarray:
    """[bf, so, bb+hbp, non-HR hits, hr]."""
    return np.array([line["bf"], line["so"], line["bb"] + line["hbp"], line["h"] - line["hr"], line["hr"]], float)


class State:
    """Running counts, updated a date at a time so no game sees its own date's results."""

    def __init__(self, params: Params = Params()) -> None:
        self.params = params
        self.bat: dict[tuple[str, int], np.ndarray] = defaultdict(lambda: np.zeros(7))
        self.pitch: dict[tuple[str, int], np.ndarray] = defaultdict(lambda: np.zeros(5))
        self.starts: dict[tuple[str, int], list[int]] = defaultdict(list)
        self.league: dict[int, np.ndarray] = defaultdict(lambda: np.zeros(7))
        self.venue: dict[tuple[int, int], np.ndarray] = defaultdict(lambda: np.zeros(7))
        self.slot_pa: dict[tuple[int, bool], np.ndarray] = defaultdict(lambda: np.zeros(MAX_PA + 1))
        self.start_bf: dict[int, list[int]] = defaultdict(list)
        self.role: dict[tuple[int, bool], np.ndarray] = defaultdict(lambda: np.zeros(5))  # (season, starter)

    # ------------------------------------------------------------ updates
    def add(self, game: dict) -> None:
        season = game["season"]
        for side, home in (("home", True), ("away", False)):
            team = game[side]
            for pid, line in team["batters"].items():
                c = batter_counts(line)
                self.bat[(pid, season)] += c
                self.league[season] += c
                self.venue[(game["venue"], season)] += c
                order = line.get("order")
                if order and order % 100 == 0:  # started in this slot
                    self.slot_pa[(order // 100, home)][min(line["pa"], MAX_PA)] += 1
            for pid, line in team["pitchers"].items():
                self.pitch[(pid, season)] += pitcher_counts(line)
                self.role[(season, line["seq"] == 0)] += pitcher_counts(line)
                if line["seq"] == 0 and line["bf"] > 0:
                    self.starts[(pid, season)].append(line["bf"])
                    self.start_bf[season].append(line["bf"])

    # -------------------------------------------------------------- rates
    def _weighted(self, table, key: str, season: int, size: int) -> np.ndarray:
        d = self.params.season_decay
        return table.get((key, season), np.zeros(size)) + d * table.get((key, season - 1), np.zeros(size)) \
            + d * d * table.get((key, season - 2), np.zeros(size))

    def league_rate(self, season: int) -> np.ndarray:
        c = self.league.get(season)
        if c is None or c.sum() < 5000:  # early in a season: lean on last season
            c = (c if c is not None else 0) + self.league.get(season - 1, np.zeros(7))
        return c / c.sum()

    def batter_rate(self, pid: str, season: int, league: np.ndarray) -> np.ndarray:
        c = self._weighted(self.bat, pid, season, 7)
        n = c.sum()
        k = BAT_PRIOR * self.params.prior_scale
        r = (c[:OUT] + k * league[:OUT]) / (n + k)
        return np.append(r, max(1 - r.sum(), 0.05))

    def role_rate(self, season: int, starter: bool, league: np.ndarray) -> np.ndarray:
        """Allowed rates of all starters (or all relievers): relievers strike out more and allow fewer hits."""
        c = self.role.get((season, starter), np.zeros(5))
        if c[0] < 5000:
            c = c + self.role.get((season - 1, starter), np.zeros(5))
        if c[0] == 0:
            return league
        mix = league[S1:HR] / league[S1:HR].sum()
        r = np.array([c[1] / c[0], c[2] / c[0], *(c[3] / c[0] * mix), c[4] / c[0]])
        return np.append(r, max(1 - r.sum(), 0.05))

    def pitcher_rate(self, pid: str, season: int, league: np.ndarray, prior: np.ndarray | None = None) -> np.ndarray:
        """A pitcher's allowed rates, shrunk toward ``prior`` (default: the league; starters: all starters)."""
        prior = league if prior is None else prior
        c = self._weighted(self.pitch, pid, season, 5)
        bf = c[0]
        k = PITCH_PRIOR * self.params.prior_scale
        lg_hits = prior[S1:HR].sum()
        so = (c[1] + k[0] * prior[SO]) / (bf + k[0])
        bb = (c[2] + k[1] * prior[BB]) / (bf + k[1])
        hits = (c[3] + k[2] * lg_hits) / (bf + k[2])
        hr = (c[4] + k[5] * prior[HR]) / (bf + k[5])
        mix = league[S1:HR] / league[S1:HR].sum()
        r = np.array([so, bb, *(hits * mix), hr])
        return np.append(r, max(1 - r.sum(), 0.05))

    def park(self, venue: int | None, season: int, league: np.ndarray) -> np.ndarray:
        c = self.venue.get((venue, season), np.zeros(7)) + self.venue.get((venue, season - 1), np.zeros(7))
        n = c.sum()
        return ((c + PARK_PRIOR * league) / (n + PARK_PRIOR)) / np.maximum(league, RATE_FLOOR)

    def starter_bf(self, pid: str, season: int) -> float:
        lg = self.start_bf.get(season) or self.start_bf.get(season - 1) or [22]
        mean = float(np.mean(lg[-3000:]))
        mine = self.starts.get((pid, season), []) + self.starts.get((pid, season - 1), [])[-10:]
        return (sum(mine) + START_BF_PRIOR * mean) / (len(mine) + START_BF_PRIOR)

    def pa_dist(self, slot: int, home: bool) -> np.ndarray:
        h = self.slot_pa.get((slot, home))
        if h is None or h.sum() < 50:
            h = np.zeros(MAX_PA + 1)
            h[4] = 1.0
        return h / h.sum()


def matchup(b: np.ndarray, p: np.ndarray, league: np.ndarray, park: np.ndarray) -> np.ndarray:
    q = b * p / np.maximum(league, RATE_FLOOR) * park
    return q / q.sum()


def stat_dist(per_pa: list[np.ndarray], values: np.ndarray, pa_dist: np.ndarray, size: int = 17) -> np.ndarray:
    """P(stat = k) where PA j has outcome probabilities per_pa[j] and value values[outcome]."""
    out = np.zeros(size)
    cur = np.zeros(size)
    cur[0] = 1.0
    if pa_dist[0]:
        out += pa_dist[0] * cur
    for j in range(1, len(pa_dist)):
        q = per_pa[j - 1]
        nxt = np.zeros(size)
        for v in np.unique(values):
            pv = q[values == v].sum()
            if pv:
                nxt[v:] += pv * cur[: size - v]
        cur = nxt
        out += pa_dist[j] * cur
    return out


def bf_dist(mean: float, sd: float, top: int = 45) -> np.ndarray:
    """P(batters faced = n), n = 0..top, a discretised normal floored at 3."""
    n = np.arange(top + 1)
    w = np.exp(-0.5 * ((n - mean) / sd) ** 2)
    w[:3] = 0
    return w / w.sum()


@dataclass
class BatterForecast:
    hits: np.ndarray  # P(hits = k)
    total_bases: np.ndarray
    home_runs: np.ndarray
    strikeouts: np.ndarray
    walks: np.ndarray

    @staticmethod
    def over(dist: np.ndarray, line: float) -> float:
        return float(dist[int(np.floor(line)) + 1:].sum())


def forecast_batter(state: State, pid: str, slot: int, home: bool, opp_starter: str | None,
                    venue: int | None, season: int) -> BatterForecast:
    league = state.league_rate(season)
    park = state.park(venue, season, league)
    b = state.batter_rate(pid, season, league)
    vs_pen = matchup(b, state.role_rate(season, False, league), league, park)
    if opp_starter is not None:
        sp = state.pitcher_rate(opp_starter, season, league, state.role_rate(season, True, league))
        vs_sp = matchup(b, sp, league, park)
        bf = bf_dist(state.starter_bf(opp_starter, season), state.params.bf_sd)
        survive = 1 - np.cumsum(bf)  # P(BF > n)
    else:
        vs_sp, survive = vs_pen, np.zeros(46)
    per_pa = []
    for j in range(MAX_PA):
        i = slot + 9 * j  # the team's PA number
        s = float(survive[i - 1]) if i - 1 < len(survive) else 0.0  # P(BF >= i)
        per_pa.append(s * vs_sp + (1 - s) * vs_pen)
    pa = state.pa_dist(slot, home)
    ind = lambda o: (np.arange(7) == o).astype(int)  # noqa: E731
    return BatterForecast(stat_dist(per_pa, HIT, pa), stat_dist(per_pa, BASES, pa), stat_dist(per_pa, ind(HR), pa),
                          stat_dist(per_pa, ind(SO), pa), stat_dist(per_pa, ind(BB), pa))


def forecast_starter_k(state: State, pid: str, lineup: list[str], venue: int | None, season: int,
                       size: int = 21) -> np.ndarray:
    """P(strikeouts = k) for a starting pitcher against a lineup (batting order)."""
    league = state.league_rate(season)
    park = state.park(venue, season, league)
    p = state.pitcher_rate(pid, season, league, state.role_rate(season, True, league))
    q_k = [matchup(state.batter_rate(b, season, league), p, league, park)[SO] for b in lineup] or [league[SO]]
    bf = bf_dist(state.starter_bf(pid, season), state.params.bf_sd)
    out, cur = np.zeros(size), np.zeros(size)
    cur[0] = 1.0
    for n in range(1, len(bf)):
        q = q_k[(n - 1) % len(q_k)]
        cur = np.concatenate([[cur[0] * (1 - q)], cur[1:] * (1 - q) + cur[:-1] * q])
        out += bf[n] * cur
    return out / out.sum()
