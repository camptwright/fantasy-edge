"""Bracket-pool optimiser (research sport ``ncaab``; nothing here is served).

Winning a bracket pool is not the same as scoring the most expected points:
you have to beat every other entry, and they mostly pick the favourites. So
the target is P(finish first) in a pool of N opponents, given

- the model's tournament (``WinProb`` from the efficiency ratings), simulated
  ``sims`` times, game by game; and
- the public's picks: ESPN Tournament Challenge "who picked whom" rates per
  team per round (millions of brackets), turned into ``opponents`` sampled
  opponent brackets whose round-by-round pick rates match the public's.

Given a simulated tournament the opponents are independent, so the chance of
finishing first (ties split) against N of them is exact from the opponents'
score distribution in that simulation: with p_lt / p_eq the share of
opponents scoring below / equal to us, E[share] = ((p_lt + p_eq)**(N+1) -
p_lt**(N+1)) / ((N+1) p_eq). Averaging over simulations gives P(win).

Candidates are max-expected-points brackets (``ncaab_bracket.best_bracket``)
under leverage-tilted probabilities p * (p / public)**lambda, each with every
plausible champion forced; the one with the best P(win) is returned.

Everything works in slot space (64 first-round slots): a First Four slot is
one entry whoever wins it, exactly as ESPN's bracket treats it.

ESPN challenge API (verified live 2026-12-18): ``tournament-challenge-
bracket-{season}`` exists for 2023-2026; ``?scoringPeriodId=r`` returns round
r's propositions, each outcome carrying ``COMPETITOR_ID`` (ESPN team id),
``regionId``/``regionSeed`` and ``choiceCounters[].percentage``. Regions 1/2
and 3/4 meet in the national semifinals.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import httpx
import numpy as np

from src.services.ncaab_bracket import ESPN_POINTS, ROUNDS, Bracket, WinProb, advancement, best_bracket

CHALLENGE_URL = "https://gambit-api.fantasy.espn.com/apis/v1/challenges/tournament-challenge-bracket-{season}"
SCORING_FORMAT = 5  # ESPN's standard 10/20/40/80/160/320 format
OFFSETS = (0, 32, 48, 56, 60, 62)  # flat index of node (r, 0) for r = 1..6
NODE_ROUND = np.repeat(np.arange(1, 7), [32, 16, 8, 4, 2, 1])
LEVERAGES = (0.0, 0.5, 1.0)
MAX_CHAMPIONS = 16
FLOOR = 1e-4  # public rate floor when tilting by p / public
SEED_BETA = 0.15  # logistic slope per seed of gap, fitted on 2010-2026 tournament games
TRUST = 0.8  # model weight in the pool simulation; chosen 2026-12-21 so estimated P(win) matches realised (research_ncaab_model.py)


# ------------------------------------------------------------ public picks

@dataclass
class Challenge:
    regions: list[tuple[str, dict[str, int]]]  # semifinal order, {ESPN team id: seed}
    rates: dict[str, list[float]]  # ESPN team id -> share of brackets picking it to win rounds 1..6
    names: dict[str, str] = field(default_factory=dict)


async def fetch_challenge(season: int) -> list[dict]:
    """Rounds 1..6 of the season's Tournament Challenge; LookupError before it opens."""
    out = []
    async with httpx.AsyncClient(timeout=30) as client:
        for r in range(1, 7):
            resp = await client.get(CHALLENGE_URL.format(season=season), params={"scoringPeriodId": r})
            if resp.status_code == 404:
                raise LookupError(f"no Tournament Challenge for {season} (it opens on Selection Sunday)")
            resp.raise_for_status()
            out.append(resp.json())
    return out


def _competitor(outcome: dict) -> str | None:
    return next((m["value"] for m in outcome.get("mappings") or [] if m.get("type") == "COMPETITOR_ID"), None)


def _share(outcome: dict) -> float:
    counters = outcome.get("choiceCounters") or []
    pick = next((c for c in counters if c.get("scoringFormatId") == SCORING_FORMAT), counters[0] if counters else None)
    return float(pick["percentage"]) if pick else 0.0


def parse_challenge(payloads: list[dict]) -> Challenge:
    names_by_region = (payloads[0].get("settings") or {}).get("regionNames") or {}
    regions: dict[int, dict[str, int]] = {}
    rates: dict[str, list[float]] = {}
    names: dict[str, str] = {}
    unresolved = []
    for r, payload in enumerate(payloads, start=1):
        for prop in payload.get("propositions") or []:
            if prop.get("scoringPeriodId") != r:
                continue
            for o in prop.get("possibleOutcomes") or []:
                cid = _competitor(o)
                if cid is None:
                    unresolved.append(o.get("name"))
                    continue
                rates.setdefault(cid, [0.0] * 6)[r - 1] += _share(o)
                if r == 1:
                    regions.setdefault(int(o["regionId"]), {})[cid] = int(o["regionSeed"])
                    names[cid] = o.get("name") or cid
    if unresolved:
        raise ValueError(f"outcomes without a team (First Four not played yet?): {sorted(set(map(str, unresolved)))}")
    if sorted(regions) != [1, 2, 3, 4]:
        raise ValueError(f"expected regions 1-4, got {sorted(regions)}")
    return Challenge([(str(names_by_region.get(str(i), i)).title(), regions[i]) for i in (1, 2, 3, 4)], rates, names)


# --------------------------------------------------------------- slot space

def _label(slot: tuple[str, ...], names: dict[str, str]) -> str:
    return "/".join(names.get(t, t) for t in slot)


def _play(n: int, p_fn, rng: np.random.Generator) -> np.ndarray:
    """(n, 63) winning slot of every node, played bottom-up with p_fn(a, b, r) = P(slot a beats slot b)."""
    win = np.tile(np.arange(64, dtype=np.int16), (n, 1))
    out = np.empty((n, 63), dtype=np.int16)
    for r in range(1, 7):
        a, b = win[:, 0::2], win[:, 1::2]
        win = np.where(rng.random(a.shape) < p_fn(a, b, r), a, b)
        out[:, OFFSETS[r - 1]:OFFSETS[r - 1] + (64 >> r)] = win
    return out


def pick_marginals(w: np.ndarray) -> np.ndarray:
    """(64, 6) share of sampled brackets picking each slot through round r, when a node
    between picked slots a and b goes to a with probability w[a, r] / (w[a, r] + w[b, r])."""
    reach, out = np.ones(64), np.zeros((64, 6))
    for r in range(1, 7):
        size, half = 2**r, 2 ** (r - 1)
        new = np.zeros(64)
        for start in range(0, 64, size):
            left, right = slice(start, start + half), slice(start + half, start + size)
            wl, wr = w[left, r - 1][:, None], w[right, r - 1][None, :]
            pl = wl / (wl + wr)
            new[left] = reach[left] * (pl @ reach[right])
            new[right] = reach[right] * ((1 - pl).T @ reach[left])
        reach = out[:, r - 1] = new
    return out


def public_strengths(q: np.ndarray, iters: int = 300) -> np.ndarray:
    """Per-round pick weights whose bottom-up sampling reproduces the public rates q (64, 6)."""
    q = np.clip(q, 1e-9, None)
    w = q.copy()
    for _ in range(iters):
        w *= np.sqrt(q / np.clip(pick_marginals(w), 1e-12, None))
        w /= w.max(axis=0, keepdims=True)
    return w


def _onehot(brackets: np.ndarray, weights: np.ndarray | None = None) -> np.ndarray:
    """(n, 384): column (r - 1) * 64 + slot holds the node's weight; a slot of -1 sets nothing."""
    n = brackets.shape[0]
    out = np.zeros((n, 384), dtype=np.float32)
    rows = np.repeat(np.arange(n), 63)
    cols = ((NODE_ROUND - 1) * 64)[None, :] + brackets.astype(np.int64)
    vals = np.broadcast_to(np.ones(63) if weights is None else weights, brackets.shape)
    keep = (brackets >= 0).ravel()
    out[rows[keep], cols.ravel()[keep]] = vals.ravel()[keep]
    return out


def first_place_share(p_lt: np.ndarray, p_eq: np.ndarray, n: int) -> np.ndarray:
    """Expected share of first place against n i.i.d. opponents, ties split evenly."""
    hi = p_lt + p_eq
    safe = np.where(p_eq > 0, p_eq, 1.0)
    return np.where(p_eq > 0, (hi ** (n + 1) - p_lt ** (n + 1)) / ((n + 1) * safe), p_lt**n)


def shrink(p: WinProb, seeds: dict[str, int], trust: float = TRUST, beta: float = SEED_BETA) -> WinProb:
    """P(a beats b) with the model's log-odds pulled toward seed odds: trust * model + (1 - trust) * seed.
    The chosen bracket is where the model disagrees most with the public, which is where it is most
    often wrong, so simulating from the raw model overstates P(win)."""
    def blended(a: str, b: str) -> float:
        pm = min(max(p(a, b), 1e-6), 1 - 1e-6)
        x = trust * np.log(pm / (1 - pm)) + (1 - trust) * beta * (seeds[b] - seeds[a])
        return float(1 / (1 + np.exp(-x)))
    return blended


# -------------------------------------------------------------------- pool

@dataclass
class Entry:
    label: str
    picks: np.ndarray  # (63,) slot picked to win each node
    expected_points: float
    win_prob: float


class Pool:
    def __init__(self, bracket: Bracket, p: WinProb, public: dict[str, Sequence[float]], *,
                 sims: int = 20000, opponents: int = 5000, seed: int = 0,
                 points: tuple[int, ...] = ESPN_POINTS, names: dict[str, str] | None = None) -> None:
        self.bracket = bracket
        self.labels = [_label(s, names or {}) for s in bracket.slots]  # display names, unique per slot
        if len(set(self.labels)) != 64:
            raise ValueError("slot labels must be unique")
        self.points = np.array(points, dtype=np.float32)
        self.node_points = self.points[NODE_ROUND - 1]
        rng = np.random.default_rng(seed)

        teams = bracket.teams()
        index = {t: i for i, t in enumerate(teams)}
        win = np.full((len(teams), len(teams)), 0.5)
        for i, a in enumerate(teams):
            for j in range(i + 1, len(teams)):
                win[i, j] = p(a, teams[j])
                win[j, i] = 1.0 - win[i, j]
        probs = advancement(bracket, p)
        self.p = np.array([[sum(probs[t][r] for t in s) for r in range(7)] for s in bracket.slots])
        self.q = np.array([[sum(float(public.get(t, [0.0] * 6)[r]) for t in s) for r in range(6)]
                           for s in bracket.slots])
        self.w = public_strengths(self.q)

        # Model tournaments: First Four occupants, then 63 games.
        occ = np.empty((sims, 64), dtype=np.int16)
        for k, slot in enumerate(bracket.slots):
            if len(slot) == 1:
                occ[:, k] = index[slot[0]]
            else:
                a, b = index[slot[0]], index[slot[1]]
                occ[:, k] = np.where(rng.random(sims) < win[a, b], a, b)

        def model(a: np.ndarray, b: np.ndarray, r: int) -> np.ndarray:
            return win[np.take_along_axis(occ, a, 1), np.take_along_axis(occ, b, 1)]

        def crowd(a: np.ndarray, b: np.ndarray, r: int) -> np.ndarray:
            wa, wb = self.w[a, r - 1], self.w[b, r - 1]
            return wa / (wa + wb)

        self.outcomes = _play(sims, model, rng)
        self.opponents = _play(opponents, crowd, rng)
        self._outcome_hot = _onehot(self.outcomes)
        self._opponent_hot = _onehot(self.opponents, self.node_points)
        self._lt, self._eq = self._distribution(self._outcome_hot)

    def _distribution(self, outcome_hot: np.ndarray, chunk: int = 2000) -> tuple[np.ndarray, np.ndarray]:
        """Per outcome, share of opponents scoring below / exactly each score (in tens)."""
        bins = int(self.node_points.sum() / 10) + 1  # perfect ESPN bracket 1920 -> 193 bins
        n, m = outcome_hot.shape[0], self._opponent_hot.shape[0]
        hist = np.empty((n, bins), dtype=np.float32)
        for start in range(0, n, chunk):
            block = np.rint(outcome_hot[start:start + chunk] @ self._opponent_hot.T / 10).astype(np.int64)
            rows = np.arange(block.shape[0])[:, None] * bins
            hist[start:start + chunk] = np.bincount((rows + block).ravel(),
                                                    minlength=block.shape[0] * bins).reshape(-1, bins)
        hist /= m
        return np.cumsum(hist, axis=1) - hist, hist

    def scores(self, picks: np.ndarray, outcome_hot: np.ndarray | None = None) -> np.ndarray:
        weights = _onehot(picks[None, :], self.node_points)[0]
        return (self._outcome_hot if outcome_hot is None else outcome_hot) @ weights

    def win_prob(self, picks: np.ndarray, pool_size: int) -> float:
        tens = np.rint(self.scores(picks) / 10).astype(np.int64)
        rows = np.arange(len(tens))
        return float(first_place_share(self._lt[rows, tens], self._eq[rows, tens], pool_size).mean())

    def realised_share(self, picks: np.ndarray, actual: np.ndarray, pool_size: int) -> float:
        """Share of first place against n public opponents in the tournament that actually happened."""
        hot = _onehot(actual[None, :])
        lt, eq = self._distribution(hot)
        tens = int(np.rint(self.scores(picks, hot)[0] / 10))
        return float(first_place_share(lt[0, tens], eq[0, tens], pool_size))

    def bracket_for(self, weights: np.ndarray, champion: int | None = None) -> np.ndarray:
        """Max-expected-points picks under slot probabilities `weights` (64, 7)."""
        flat = Bracket(tuple((label,) for label in self.labels),
                       {label: self.bracket.seeds[s[0]] for label, s in zip(self.labels, self.bracket.slots)},
                       self.bracket.regions)
        picks, _ = best_bracket(flat, {label: list(weights[k]) for k, label in enumerate(self.labels)},
                                tuple(int(x) for x in self.points), champion=None if champion is None else self.labels[champion])
        slot = {label: k for k, label in enumerate(self.labels)}
        out = np.empty(63, dtype=np.int16)
        for (r, k), label in picks.items():
            out[OFFSETS[r - 1] + k] = slot[label]
        return out

    def candidates(self, leverages: Sequence[float] = LEVERAGES, max_champions: int = MAX_CHAMPIONS):
        champions = [int(k) for k in np.argsort(-self.p[:, 6])[:max_champions] if self.p[k, 6] > 0.002]
        seen: set[bytes] = set()
        for lam in leverages:
            tilted = self.p.copy()
            tilted[:, 1:] *= (self.p[:, 1:] / np.clip(self.q, FLOOR, None)) ** lam
            for champ in [None, *champions]:
                picks = self.bracket_for(tilted, champ)
                if picks.tobytes() not in seen:
                    seen.add(picks.tobytes())
                    name = "max expected points" if lam == 0 and champ is None else \
                        f"leverage {lam:g}, champion {self.labels[picks[62]]}"
                    yield name, picks

    def optimise(self, pool_size: int) -> tuple[Entry, Entry, list[Entry]]:
        """(best entry, max-expected-points entry, every candidate ranked by P(win))."""
        entries = [Entry(name, picks, float(self.scores(picks).mean()), self.win_prob(picks, pool_size))
                   for name, picks in self.candidates()]
        entries.sort(key=lambda e: -e.win_prob)
        chalk = next(e for e in entries if e.label == "max expected points")
        return entries[0], chalk, entries

    def describe(self, picks: np.ndarray) -> dict[str, list[str]]:
        """Picks by round name, in bracket order."""
        return {ROUNDS[r - 1]: [self.labels[s] for s in picks[OFFSETS[r - 1]:OFFSETS[r - 1] + (64 >> r)]]
                for r in range(1, 7)}

    def actual_slots(self, actual: dict[tuple[int, int], str]) -> np.ndarray:
        """(63,) actual winning slot per node from ``ncaab_bracket.actual_winners``; -1 where unknown."""
        slot = self.bracket.slot_of()
        out = np.full(63, -1, dtype=np.int16)
        for (r, k), team in actual.items():
            out[OFFSETS[r - 1] + k] = slot[team]
        return out
