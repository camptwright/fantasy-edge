"""MLB batter and starting-pitcher prop engine, v2 (research; nothing served).

Per plate appearance, seven outcomes: strikeout, walk (incl. HBP), single,
double, triple, home run, other out.

- **Rates.** A batter's rates (per PA) and a pitcher's allowed rates (per
  batter faced) come from this season's and earlier seasons' games, older
  seasons down-weighted by ``season_decay`` and rescaled to this season's
  league environment (v0 carried them raw and ran ~3% high on strikeouts
  as league K rates fell); each outcome is shrunk toward the league rate by
  its own prior strength (``BAT_PRIOR`` / ``PITCH_PRIOR`` x ``prior_scale``).
  Pitchers' hits allowed are split into singles/doubles/triples by the
  league mix (box scores carry no split, and pitchers barely control it).
- **Matchup.** Odds-ratio combination: q_o ~ batter_o x pitcher_o / league_o
  x park_o, normalised over the seven outcomes. Park factors are each
  venue's outcome rates over the league's, shrunk by ``PARK_PRIOR`` PA.
- **Platoon (v2, strikeouts only).** It improved strikeout forecasts but not
  hits, total bases or home runs (2024 and 2025-26), so only batter and
  starter strikeouts use it. League rates by batter type (L/R/switch) x pitcher hand
  turn q_o into a left/right matchup: the cell's rate over what each side's
  overall rate already contains, given the mix of hands he has actually
  faced. ``platoon_prior`` adds each player's own split, shrunk toward the
  league's by that many PA. Bullpen PAs use the hands relievers of that
  league actually show to that batter type.
- **Starter vs bullpen.** The batter in lineup slot s takes the team's PAs
  s, s+9, ...; PA i is against the opposing starter with P(starter's batters
  faced >= i). Bullpen PAs use all relievers' allowed rates; starters shrink
  toward all starters' rates.
- **Starter workload.** Expected batters faced blends the pitcher's last
  starts, each rescaled to today's league workload (April pitch limits),
  with a prior that is the league's current workload, or an opener's for
  pitchers who mostly relieve. The spread is the empirical distribution of
  actual/expected batters faced (left-skewed: early exits), not a normal.
- **Game environment (v1).** v0 drew a batter's PA count independently of
  his per-PA results, but both rise with the team's offence that day: a
  starter with 2 PA went hitless 72% of the time vs 61% predicted, with 5
  PA 22% vs 28%. Batter forecasts now mix over the team's plate
  appearances in the game (``T_BINS``): each bin has its own PA
  distribution for the slot and its own outcome-rate multiplier, the bin
  weights tilt toward more PAs for a lineup expected to reach base more,
  and multipliers are renormalised so the matchup's mean is kept.
- **Distributions.** Each stat's distribution is an exact convolution over
  PAs, so P(over) at any line reads off directly. Starter strikeouts: P(K =
  k) over batters faced, each faced batter's K chance from the opposing
  lineup in order.

Not yet: weather, umpires, lineup
uncertainty before lineups post.
"""

from __future__ import annotations

from collections import defaultdict, deque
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
START_BF_PRIOR = 6.0  # starts of evidence toward the workload prior
OWN_STARTS = 12  # a starter's most recent starts used for his workload
LOCAL_STARTS = 450  # league starts in the "current workload" window (~3 weeks)
EARLY_STARTS = 300  # below this many starts this season, last season's same stretch fills in
RESID_MIN = 300  # actual/expected BF ratios needed before the empirical spread replaces the normal
MAX_PA = 7
MAX_BF = 45
RATE_FLOOR = 1e-6
MIX_PRIOR = 100.0  # PA of league-typical hand mix behind a player's own
PLATOON_MIN = 20000  # plate appearances needed before platoon rates are used
T_BINS = 8  # team plate appearances in the game: <=31, 32-34, ..., 47-49, >=50


def t_bin(team_pa: int) -> int:
    return int(min(max((team_pa - 29) // 3, 0), T_BINS - 1))


@dataclass(frozen=True)
class Params:
    season_decay: float = 0.6  # weight of last season's counts vs this season's
    prior_scale: float = 1.0
    bf_sd: float = 4.5  # normal spread of batters faced until enough empirical ratios exist
    environment: bool = True  # v1: mix batter forecasts over the team's game environment
    platoon: bool = True  # v2: left/right matchups, for strikeouts
    platoon_prior: float | None = 1500.0  # PA of league split behind a player's own split; None = league split only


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

    def __init__(self, params: Params = Params(), people: dict[str, list[str | None]] | None = None) -> None:
        self.params = params
        self.people = people or {}  # {id: [bats, throws]}
        self.cell: dict[tuple[str, str], np.ndarray] = defaultdict(lambda: np.zeros(7))  # (batter type, hand)
        self.bat_split: dict[tuple[str, str], np.ndarray] = defaultdict(lambda: np.zeros(7))  # (batter, hand)
        self.pitch_split: dict[tuple[str, str], np.ndarray] = defaultdict(lambda: np.zeros(7))  # (pitcher, type)
        self.pen_hands: dict[tuple[str, str], float] = defaultdict(float)  # (type, hand) PAs against relievers
        self.bat: dict[tuple[str, int], np.ndarray] = defaultdict(lambda: np.zeros(7))
        self.pitch: dict[tuple[str, int], np.ndarray] = defaultdict(lambda: np.zeros(5))
        self.league: dict[int, np.ndarray] = defaultdict(lambda: np.zeros(7))
        self.venue: dict[tuple[int, int], np.ndarray] = defaultdict(lambda: np.zeros(7))
        self.slot_pa: dict[tuple[int, bool], np.ndarray] = defaultdict(lambda: np.zeros(MAX_PA + 1))
        self.role: dict[tuple[int, bool], np.ndarray] = defaultdict(lambda: np.zeros(5))  # (season, starter)
        # starter workload
        self.starts: dict[str, list[tuple[int, float]]] = defaultdict(list)  # (BF, league workload at the time)
        self.apps: dict[str, deque] = defaultdict(lambda: deque(maxlen=10))  # recent appearances, True = start
        self.season_starts: dict[int, list[int]] = defaultdict(list)  # league starters' BF in date order
        self.opener_bf: deque = deque(maxlen=500)  # BF in starts by pitchers who mostly relieve
        self.bf_ratio: dict[bool, deque] = {False: deque(maxlen=3000), True: deque(maxlen=3000)}  # key: expected < 15
        # game environment (team plate appearances)
        self.team_pa: dict[bool, np.ndarray] = defaultdict(lambda: np.zeros(T_BINS))  # home -> team-games per bin
        self.t_sum, self.t_n = np.zeros(T_BINS), np.zeros(T_BINS)
        self.slot_pa_t: dict[tuple[int, int], np.ndarray] = defaultdict(lambda: np.zeros(MAX_PA + 1))
        self.env = np.zeros((T_BINS, 7))  # outcome counts per bin

    # ------------------------------------------------------------ updates
    def add(self, game: dict) -> None:
        season = game["season"]
        starters = {game["home"]["starter"], game["away"]["starter"]}
        for batter, pitcher, _, _, outcome in game.get("plays") or []:
            t, h = self.bats(batter), self.throws(pitcher)
            if t and h:
                self.cell[(t, h)][outcome] += 1
                self.bat_split[(batter, h)][outcome] += 1
                self.pitch_split[(pitcher, t)][outcome] += 1
                if pitcher not in starters:
                    self.pen_hands[(t, h)] += 1
        for side, home in (("home", True), ("away", False)):
            team = game[side]
            team_pa = sum(line["pa"] for line in team["batters"].values())
            tb = t_bin(team_pa)
            self.team_pa[home][tb] += 1
            self.t_sum[tb] += team_pa
            self.t_n[tb] += 1
            for pid, line in team["batters"].items():
                c = batter_counts(line)
                self.bat[(pid, season)] += c
                self.league[season] += c
                self.venue[(game["venue"], season)] += c
                self.env[tb] += c
                order = line.get("order")
                if order and order % 100 == 0:  # started in this slot
                    self.slot_pa[(order // 100, home)][min(line["pa"], MAX_PA)] += 1
                    self.slot_pa_t[(order // 100, tb)][min(line["pa"], MAX_PA)] += 1
            for pid, line in team["pitchers"].items():
                start = line["seq"] == 0
                if start and line["bf"] > 0:
                    expected = self.starter_bf(pid, season)
                    self.bf_ratio[expected < 15].append(line["bf"] / expected)
                    if self.relief_share(pid) >= 0.5:
                        self.opener_bf.append(line["bf"])
                    self.starts[pid].append((line["bf"], self.workload(season)))
                    self.season_starts[season].append(line["bf"])
                self.pitch[(pid, season)] += pitcher_counts(line)
                self.role[(season, start)] += pitcher_counts(line)
                self.apps[pid].append(start)

    # -------------------------------------------------------------- rates
    def _era(self, season: int, back: int, size: int) -> np.ndarray:
        """Multiplier taking a past season's counts to this season's league environment."""
        then = self.league.get(season - back)
        if then is None or then.sum() == 0:
            return np.ones(size)
        now, then = self.league_rate(season), then / then.sum()
        r = now / np.maximum(then, RATE_FLOOR)
        if size == 7:
            return r
        return np.array([1.0, r[SO], r[BB], now[S1:HR].sum() / max(then[S1:HR].sum(), RATE_FLOOR), r[HR]])

    def _weighted(self, table, key: str, season: int, size: int) -> np.ndarray:
        d = self.params.season_decay
        out = np.array(table.get((key, season), np.zeros(size)), dtype=float)
        for back in (1, 2):
            c = table.get((key, season - back))
            if c is not None:
                out += d ** back * c * self._era(season, back, size)
        return out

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
            c = c + self.role.get((season - 1, starter), np.zeros(5)) * self._era(season, 1, 5)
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

    # ------------------------------------------------------------ platoon
    def bats(self, pid: str) -> str | None:
        t = (self.people.get(pid) or [None, None])[0]
        return t if t in ("L", "R", "S") else None

    def throws(self, pid: str) -> str | None:
        h = (self.people.get(pid) or [None, None])[1]
        return h if h in ("L", "R") else None

    def _split(self, own: dict[str, np.ndarray], cells: dict[str, np.ndarray], key: str) -> np.ndarray:
        """One player's rate multiplier against ``key`` (a hand or batter type) relative to his overall rate.

        ``own``/``cells``: his and the league's outcome counts against each key."""
        n = {k: own[k].sum() for k in cells}
        rate = {k: np.maximum(c / c.sum(), RATE_FLOOR) for k, c in cells.items()}
        league_n = sum(c.sum() for c in cells.values())
        total = sum(n.values()) + MIX_PRIOR
        mix = {k: (n[k] + MIX_PRIOR * cells[k].sum() / league_n) / total for k in cells}
        f = rate[key] / sum(mix[k] * rate[k] for k in cells)
        prior = self.params.platoon_prior
        if prior is not None and n[key]:
            # Own split: outcomes seen against this key vs expected from his overall rate and the league split.
            overall = sum(own.values()) / sum(n.values())
            seen = sum(n[k] * rate[k] for k in cells) / sum(n.values())
            f = f * (own[key] + prior * rate[key]) / (n[key] * overall * rate[key] / seen + prior * rate[key])
        return f

    def platoon(self, batter: str, pitcher: str | None) -> np.ndarray:
        """Multiplier on the hand-blind matchup; ``pitcher`` None = a typical reliever for this batter type."""
        t = self.bats(batter)
        if not self.params.platoon or t is None or sum(c.sum() for c in self.cell.values()) < PLATOON_MIN:
            return np.ones(7)
        cells = {h: self.cell[(t, h)] for h in "LR"}
        own = {h: self.bat_split.get((batter, h), np.zeros(7)) for h in "LR"}
        if pitcher is None:
            seen = sum(self.pen_hands[(t, h)] for h in "LR")
            return sum(self.pen_hands[(t, h)] / seen * self._split(own, cells, h) for h in "LR")
        h = self.throws(pitcher)
        if h is None:
            return np.ones(7)
        by_type = {k: self.cell[(k, h)] for k in "LRS"}
        theirs = {k: self.pitch_split.get((pitcher, k), np.zeros(7)) for k in "LRS"}
        # batter split x pitcher split counts the cell's rate twice: divide one out, as league_o is in matchup().
        pooled = sum(self.cell.values())
        cell = np.maximum(cells[h] / cells[h].sum(), RATE_FLOOR)
        return self._split(own, cells, h) * self._split(theirs, by_type, t) * (pooled / pooled.sum()) / cell

    # ----------------------------------------------------------- workload
    def workload(self, season: int) -> float:
        """League mean starter BF now: recent starts, or early on, last season's same stretch fills in."""
        now = self.season_starts.get(season, [])
        if len(now) >= EARLY_STARTS:
            return float(np.mean(now[-LOCAL_STARTS:]))
        pool = now + self.season_starts.get(season - 1, [])[len(now):EARLY_STARTS]
        return float(np.mean(pool)) if pool else 22.0

    def relief_share(self, pid: str) -> float:
        apps = self.apps.get(pid)
        if not apps or len(apps) < 3:
            return 0.0
        return 1.0 - sum(apps) / len(apps)

    def starter_bf(self, pid: str, season: int) -> float:
        local = self.workload(season)
        rf = self.relief_share(pid)
        opener = float(np.mean(self.opener_bf)) if len(self.opener_bf) >= 30 else 9.0
        prior = (1 - rf) * local + rf * opener
        mine = self.starts.get(pid, [])[-OWN_STARTS:]
        own = sum(bf * local / then for bf, then in mine)
        return (own + START_BF_PRIOR * prior) / (len(mine) + START_BF_PRIOR)

    def bf_dist(self, pid: str, season: int) -> np.ndarray:
        """P(batters faced = n), n = 0..MAX_BF: expected BF times the empirical actual/expected ratios."""
        mean = self.starter_bf(pid, season)
        ratios = self.bf_ratio[mean < 15]
        if len(ratios) < RESID_MIN:
            return bf_dist(mean, self.params.bf_sd, MAX_BF)
        n = np.clip(np.rint(mean * np.asarray(ratios)), 1, MAX_BF).astype(int)
        h = np.bincount(n, minlength=MAX_BF + 1).astype(float)
        return h / h.sum()

    # ---------------------------------------------------- plate appearances
    def pa_dist(self, slot: int, home: bool) -> np.ndarray:
        h = self.slot_pa.get((slot, home))
        if h is None or h.sum() < 50:
            h = np.zeros(MAX_PA + 1)
            h[4] = 1.0
        return h / h.sum()

    def pa_dist_t(self, slot: int, b: int, mid: float) -> np.ndarray:
        h = self.slot_pa_t.get((slot, b))
        if h is None or h.sum() < 30:
            h = np.zeros(MAX_PA + 1)
            h[min(int((mid - slot) // 9) + 1, MAX_PA)] = 1.0
        return h / h.sum()

    def environments(self, slot: int, home: bool, team_reach: float | None,
                     league: np.ndarray) -> list[tuple[float, np.ndarray, np.ndarray]]:
        """[(weight, PA distribution, outcome multiplier)] over team-PA bins for this slot."""
        counts = self.team_pa.get(home)
        if not self.params.environment or counts is None or counts.sum() < 500:
            return [(1.0, self.pa_dist(slot, home), np.ones(7))]
        w = counts / counts.sum()
        mids = np.where(self.t_n > 0, self.t_sum / np.maximum(self.t_n, 1), 30.0 + 3 * np.arange(T_BINS))
        if team_reach is not None:
            lg_reach = 1 - league[SO] - league[OUT]
            w = tilt(w, mids, (w * mids).sum() * (1 - lg_reach) / max(1 - team_reach, 0.3))
        pas = [self.pa_dist_t(slot, b, mids[b]) for b in range(T_BINS)]
        epa = np.array([(p * np.arange(MAX_PA + 1)).sum() for p in pas])
        totals = self.env.sum(axis=1)
        m = (self.env / np.maximum(totals[:, None], 1)) / np.maximum(self.env.sum(axis=0) / self.env.sum(), RATE_FLOOR)
        m[totals == 0] = 1.0
        # Keep the matchup's mean: the PA-weighted multiplier averages 1 over this game's bin weights.
        norm = (w[:, None] * epa[:, None] * m).sum(axis=0) / max((w * epa).sum(), RATE_FLOOR)
        m = m / np.maximum(norm, RATE_FLOOR)
        return [(float(w[b]), pas[b], m[b]) for b in range(T_BINS) if w[b] > 1e-4]


def tilt(w: np.ndarray, x: np.ndarray, target: float) -> np.ndarray:
    """Exponentially tilt weights w over values x so their mean is target (clamped to x's range)."""
    z = (x - x.mean()) / max(float(x.std()), 1e-9)
    lo, hi = -8.0, 8.0
    v = w
    for _ in range(60):
        th = (lo + hi) / 2
        v = w * np.exp(th * z)
        v = v / v.sum()
        if (v * x).sum() < target:
            lo = th
        else:
            hi = th
    return v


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


def pa_rates(state: State, pid: str, slot: int, opp_starter: str | None, venue: int | None,
             season: int, platoon: bool = False) -> list[np.ndarray]:
    """Outcome probabilities for the batter's 1st, 2nd, ... plate appearance (starter, then bullpen)."""
    hands = state.platoon if platoon else (lambda batter, pitcher: np.ones(7))
    league = state.league_rate(season)
    park = state.park(venue, season, league)
    b = state.batter_rate(pid, season, league)
    vs_pen = matchup(b, state.role_rate(season, False, league), league, park * hands(pid, None))
    if opp_starter is not None:
        sp = state.pitcher_rate(opp_starter, season, league, state.role_rate(season, True, league))
        vs_sp = matchup(b, sp, league, park * hands(pid, opp_starter))
        bf = state.bf_dist(opp_starter, season)
        survive = 1 - np.cumsum(bf)  # P(BF > n)
    else:
        vs_sp, survive = vs_pen, np.zeros(MAX_BF + 1)
    per_pa = []
    for j in range(MAX_PA):
        i = slot + 9 * j  # the team's PA number
        s = float(survive[i - 1]) if i - 1 < len(survive) else 0.0  # P(BF >= i)
        per_pa.append(s * vs_sp + (1 - s) * vs_pen)
    return per_pa


def forecast_batter(state: State, pid: str, slot: int, home: bool, opp_starter: str | None,
                    venue: int | None, season: int, team_reach: float | None = None,
                    per_pa: list[np.ndarray] | None = None) -> BatterForecast:
    """``team_reach``: the lineup's expected per-PA on-base rate today (see ``forecast_lineup``)."""
    per_pa = per_pa or pa_rates(state, pid, slot, opp_starter, venue, season)
    k_per_pa = pa_rates(state, pid, slot, opp_starter, venue, season, platoon=True)
    ind = lambda o: (np.arange(7) == o).astype(int)  # noqa: E731
    stats = (HIT, BASES, ind(HR), ind(SO), ind(BB))
    out = [np.zeros(17) for _ in stats]
    for w, pa, m in state.environments(slot, home, team_reach, state.league_rate(season)):
        adj, k_adj = ([q * m / (q * m).sum() for q in rates] for rates in (per_pa, k_per_pa))
        for acc, values in zip(out, stats):
            acc += w * stat_dist(k_adj if values[SO] else adj, values, pa)
    return BatterForecast(*(d / d.sum() for d in out))


def forecast_lineup(state: State, lineup: list[tuple[int, str]], home: bool, opp_starter: str | None,
                    venue: int | None, season: int) -> dict[str, BatterForecast]:
    """Forecasts for a whole batting order [(slot, player id)]; the lineup's strength tilts its PA counts."""
    rates = {pid: pa_rates(state, pid, slot, opp_starter, venue, season) for slot, pid in lineup}
    reach = float(np.mean([1 - q[SO] - q[OUT] for r in rates.values() for q in r[:4]])) if rates else None
    return {pid: forecast_batter(state, pid, slot, home, opp_starter, venue, season, reach, rates[pid])
            for slot, pid in lineup}


def forecast_starter_k(state: State, pid: str, lineup: list[str], venue: int | None, season: int,
                       size: int = 21) -> np.ndarray:
    """P(strikeouts = k) for a starting pitcher against a lineup (batting order)."""
    league = state.league_rate(season)
    park = state.park(venue, season, league)
    p = state.pitcher_rate(pid, season, league, state.role_rate(season, True, league))
    q_k = [matchup(state.batter_rate(b, season, league), p, league, park * state.platoon(b, pid))[SO]
           for b in lineup] or [league[SO]]
    bf = state.bf_dist(pid, season)
    out, cur = np.zeros(size), np.zeros(size)
    cur[0] = 1.0
    for n in range(1, len(bf)):
        q = q_k[(n - 1) % len(q_k)]
        cur = np.concatenate([[cur[0] * (1 - q)], cur[1:] * (1 - q) + cur[:-1] * q])
        out += bf[n] * cur
    return out / out.sum()
