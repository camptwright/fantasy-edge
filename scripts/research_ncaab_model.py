"""Offline research: men's college basketball efficiency ratings and the NCAA
tournament backtest (research sport ``ncaab``; nothing here is served).

1. Tune the rating hyper-parameters (prior strength, carryover, recency) on
   TRAIN seasons' regular-season games only, walk-forward: ratings refitted
   weekly from games before each week, predicting the week's games.
2. Grade the frozen parameters on TEST seasons' regular-season games against
   the closing spread (ESPN pickcenter) and the serving Elo baseline.
3. Tournament backtest, every season 2010-2026 (no 2020 tournament): ratings
   frozen the day before the First Four (no lookahead), then
   - game level: log loss / Brier / accuracy on every tournament game vs the
     seed-only model (fitted leave-one-season-out), Elo, and the closing
     spread where one exists;
   - bracket level: the bracket with the highest expected ESPN score under
     each model, graded against what happened (10/20/40/80/160/320), plus
     the Brier score of every team's round-by-round advancement odds.
4. Bracket pools (``ncaab_pool``): in every tournament, the entry with the
   best P(finish first) against N public opponents vs the max-expected-points
   entry, graded on what actually happened. Opponents follow ESPN Tournament
   Challenge pick rates where ESPN still serves them (2023-2026) and a
   seed + rating stand-in fitted to those seasons before that.
5. Current-season ratings as of today.

Usage (on the server):
    docker compose exec -T -w /app -e PYTHONPATH=/app evaluation \
        python scripts/research_ncaab_model.py [--out /app/models/ncaab_research.json]
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import math
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import numpy as np
from scipy.optimize import minimize_scalar
from sqlalchemy import text

import src.models.identity  # noqa: F401  (register every table)
import src.models.ratings  # noqa: F401
from src.db.client import get_worker_db
from src.services import elo, ncaab_bracket as nb, ncaab_pool
from src.services.promotion_review import cluster_ci
from src.services.ncaab_forecasts import EASTERN, PARAMS, load_seasons, season_end
from src.services.ncaab_ratings import GameRow, Params, Ratings, fit
from src.utils.odds_math import normal_cdf

TRAIN = range(2011, 2018)
TEST = range(2018, 2027)
TOURNAMENTS = [s for s in range(2010, 2027) if s != 2020]
TOURNEY = re.compile(r"men.s basketball championship", re.I)
REGION = re.compile(r"-\s*(\w+)\s+region", re.I)
FINAL_FOUR = re.compile(r"final four", re.I)
BLOWOUT_GRID = {  # blowout damping on top of the tuned v1 settings
    "prior_games": (4.0,), "carryover": (1.0,), "half_life_days": (None,),
    "blowout_cap": (None, 20.0, 30.0, 40.0), "blowout_slope": (0.0, 0.5),
}
POOL_SIZES = (10, 50, 250)
POOL_TRUSTS = (1.0, 0.8, 0.6, 0.4)  # model weight vs seeds in the pool simulation
PUBLIC_SEASONS = (2023, 2024, 2025, 2026)  # ESPN still serves Tournament Challenge pick rates for these
GRID = {
    "prior_games": (2.0, 4.0, 8.0),
    "carryover": (0.4, 0.6, 0.8, 1.0, 1.2),  # 1.0 won on the edge before
    "half_life_days": (None, 60.0, 30.0),
}


# --------------------------------------------------------------------- data

async def load() -> tuple[dict[int, list[GameRow]], dict[tuple[str, str], int], dict[str, float], dict[str, str]]:
    async with get_worker_db() as db:
        seasons = await load_seasons(db)
        ranks = {(gid, tid): int(v) for gid, tid, v in (await db.execute(text("""
            select s.game_id::text, s.team_id::text, s.value
            from team_game_stats s join games g on g.id = s.game_id
            where g.sport = 'ncaab' and s.stat_type = 'curated_rank'
        """))).all()}
        lines = (await db.execute(text("""
            select distinct on (l.game_id) l.game_id::text, l.line
            from team_market_lines l join games g on g.id = l.game_id
            where g.sport = 'ncaab' and l.market = 'spread' and l.side = 'home'
              and l.line_type = 'closing' and l.line is not null
            order by l.game_id, l.observed_at desc
        """))).all()
        teams = (await db.execute(text("select id::text, name, espn_id from teams where sport = 'ncaab'"))).all()
    names = {tid: name for tid, name, _ in teams}
    espn = {str(eid): tid for tid, _, eid in teams if eid}
    return seasons, ranks, {gid: float(line) for gid, line in lines}, names, espn


def is_tourney(g: GameRow) -> bool:
    return bool(g.note and TOURNEY.search(g.note) and "women" not in g.note.lower())


def cutoff(rows: list[GameRow]) -> date | None:
    days = [g.day for g in rows if is_tourney(g)]
    return min(days) if days else None


def tournament(rows: list[GameRow], ranks: dict[tuple[str, str], int]) -> tuple[nb.Bracket, list[tuple[str, str]], list[GameRow]]:
    games = [g for g in rows if is_tourney(g)]
    region_of: dict[str, str] = {}
    seed_of: dict[str, int] = {}
    for g in games:
        m = REGION.search(g.note or "")
        for t in (g.home, g.away):
            if (g.game_id, t) in ranks:
                seed_of[t] = ranks[(g.game_id, t)]
            if m:
                region_of[t] = m.group(1).title()
    for g in games:  # old First Four notes carry no region: a play-in loser shares its winner's region
        for a, b in ((g.home, g.away), (g.away, g.home)):
            if a not in region_of and b in region_of and seed_of.get(a) == seed_of.get(b):
                region_of[a] = region_of[b]
    semis = [g for g in games if FINAL_FOUR.search(g.note or "")]
    order: list[str] = []
    for g in semis:
        order += [region_of[g.home], region_of[g.away]]
    if len(order) != 4 or len(set(order)) != 4:
        raise ValueError(f"cannot pair regions from {len(semis)} semifinals")
    regions = [(r, {t: seed_of[t] for t, rr in region_of.items() if rr == r}) for r in order]
    bracket = nb.build(regions)
    field = set(bracket.seeds)
    played = [g for g in games if g.home_pts != g.away_pts and g.home in field and g.away in field]
    if len(played) < len(games) - 1:  # one no-contest (2021) is expected
        print(f"tournament {rows[0].season}: {len(games) - len(played)} games outside the bracket", flush=True)
    results = [(g.home, g.away) if g.home_pts > g.away_pts else (g.away, g.home) for g in played]
    return bracket, results, played


# ------------------------------------------------------------------ scoring

def logloss(p: float, y: int) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return -math.log(p if y else 1 - p)


def summary(pairs: list[tuple[float, int]]) -> dict[str, float]:
    if not pairs:
        return {"n": 0}
    return {
        "n": len(pairs),
        "log_loss": round(sum(logloss(p, y) for p, y in pairs) / len(pairs), 4),
        "brier": round(sum((p - y) ** 2 for p, y in pairs) / len(pairs), 4),
        "accuracy": round(sum((p > 0.5) == bool(y) for p, y in pairs) / len(pairs), 4),
    }


def fit_sigma(margins: list[tuple[float, int]]) -> float:
    """Sigma that minimises log loss of Phi(margin / sigma) on (predicted margin, won) pairs."""
    def loss(s: float) -> float:
        return sum(logloss(normal_cdf(m / s), y) for m, y in margins)
    return float(minimize_scalar(loss, bounds=(5.0, 20.0), method="bounded").x)


# --------------------------------------------------------- walk-forward fit

def priors(seasons: dict[int, list[GameRow]], params: Params) -> dict[int, Ratings]:
    """Each season's prior: the previous season's full-season fit (itself unprimed)."""
    return {s + 1: fit(rows, season_end(rows), params) for s, rows in seasons.items()}


def weekly(rows: list[GameRow], params: Params, prior: Ratings | None, start: date, end: date):
    """Yield (game, pregame ratings) for games in [start, end), refitting each Monday-to-Monday week."""
    day = start
    while day < end:
        nxt = min(day + timedelta(days=7), end)
        ratings = fit(rows, day, params, prior)
        for g in rows:
            if day <= g.day < nxt and not is_tourney(g):
                yield g, ratings
        day = nxt


def regular_season(seasons, params, prior_map, which) -> list[tuple[GameRow, float]]:
    """(game, predicted home margin) for Dec 1 .. Selection Sunday of each season in `which`."""
    out = []
    for s in which:
        rows = seasons.get(s)
        if not rows:
            continue
        end = cutoff(rows) or season_end(rows)
        for g, r in weekly(rows, params, prior_map.get(s), date(s - 1, 12, 1), end):
            out.append((g, r.predict(g.home, g.away, g.neutral)[0]))
    return out


def tune(seasons, grid: dict = GRID) -> tuple[Params, list[dict]]:
    """Grid search; every key of `grid` is a Params field."""
    table = []
    for values in itertools.product(*grid.values()):
        setting = dict(zip(grid, values))
        params = Params(**setting)
        pm = priors(seasons, params)
        preds = regular_season(seasons, params, pm, TRAIN)
        resid = np.array([(g.home_pts - g.away_pts) - m for g, m in preds])
        sigma = fit_sigma([(m, int(g.home_pts > g.away_pts)) for g, m in preds[::5]])
        ll = sum(logloss(normal_cdf(m / sigma), int(g.home_pts > g.away_pts)) for g, m in preds) / len(preds)
        table.append({**setting, "n": len(preds),
                      "rmse": round(float(np.sqrt((resid ** 2).mean())), 3), "sigma": round(sigma, 2),
                      "log_loss": round(ll, 4)})
        print(f"tune {table[-1]}", flush=True)
    best = min(table, key=lambda r: r["log_loss"])
    return Params(**{k: best[k] for k in grid}, sigma=best["sigma"]), table


# ---------------------------------------------------------------------- elo

def elo_snapshots(seasons) -> tuple[dict[str, float], dict[int, dict[str, float]]]:
    """Replay the serving Elo over every game; pregame home win prob per game and each season's
    ratings the day before the First Four."""
    pregame, snaps, rating = {}, {}, defaultdict(lambda: 1500.0)
    allrows = sorted((g for rows in seasons.values() for g in rows), key=lambda g: (g.day, g.game_id))
    cuts = {s: cutoff(rows) for s, rows in seasons.items()}
    for g in allrows:
        c = cuts.get(g.season)
        if c and g.day >= c and g.season not in snaps:
            snaps[g.season] = dict(rating)
        hfa = 0.0 if g.neutral else elo.HOME_FIELD_ADVANTAGE
        pregame[g.game_id] = elo.expected_score(rating[g.home] + hfa, rating[g.away])
        rating[g.home], rating[g.away] = elo.apply_result(rating[g.home], rating[g.away], g.home_pts, g.away_pts)
    return pregame, snaps


# ----------------------------------------------------------------- backtest

def seed_beta(train: list[tuple[int, int, int]]) -> float:
    """Logistic slope on seed gap from (seed_a, seed_b, a_won) tuples."""
    def loss(b: float) -> float:
        return sum(logloss(1 / (1 + math.exp(-b * (sb - sa))), y) for sa, sb, y in train)
    return float(minimize_scalar(loss, bounds=(0.01, 1.0), method="bounded").x)


def tournament_backtest(seasons, ranks, lines, params, elo_snaps, market_sigma):
    brackets, seed_games = {}, {}
    for s in TOURNAMENTS:
        rows = seasons.get(s)
        if not rows:
            continue
        try:
            brackets[s] = tournament(rows, ranks)
        except (ValueError, KeyError) as exc:
            print(f"tournament {s}: skipped ({exc})", flush=True)
            continue
        b, _, games = brackets[s]
        seed_games[s] = [(b.seeds[g.home], b.seeds[g.away], int(g.home_pts > g.away_pts)) for g in games]
    pm = priors(seasons, params)
    out = {"seasons": {}, "games": defaultdict(list), "advancement": defaultdict(lambda: defaultdict(list)),
           "market_overlap": defaultdict(list), "tourney_margins": [],
           "market_diff": defaultdict(list), "brackets": brackets, "ratings": {}}
    for s, (bracket, results, games) in brackets.items():
        rows = seasons[s]
        cut = cutoff(rows)
        ratings = out["ratings"][s] = fit(rows, cut, params, pm.get(s))
        beta = seed_beta([t for ss, ts in seed_games.items() if ss != s for t in ts])
        snap = elo_snaps.get(s, {})
        wins = defaultdict(lambda: [0, 0])
        for g in rows:
            if g.day < cut:
                wins[g.home][0 if g.home_pts > g.away_pts else 1] += 1
                wins[g.away][0 if g.away_pts > g.home_pts else 1] += 1
        winpct = {t: won / max(1, won + lost) for t, (won, lost) in wins.items()}

        def p_model(a, b):
            return ratings.win_prob(a, b)

        def p_seed(a, b):
            gap = bracket.seeds[b] - bracket.seeds[a]
            if gap == 0:  # chalk tie-break: better regular-season record
                return 0.5 + 0.01 * np.sign(winpct.get(a, 0) - winpct.get(b, 0))
            return 1 / (1 + math.exp(-beta * gap))

        def p_elo(a, b):
            return elo.expected_score(snap.get(a, 1500.0), snap.get(b, 1500.0))

        models = {"model": p_model, "seed": p_seed, "elo": p_elo}
        for g in games:
            y = int(g.home_pts > g.away_pts)
            out["tourney_margins"].append((ratings.predict(g.home, g.away, True)[0], y))
            for name, p in models.items():
                out["games"][name].append((p(g.home, g.away), y))
            if g.game_id in lines:
                pmkt = normal_cdf(-lines[g.game_id] / market_sigma)
                out["market_diff"][s].append(logloss(p_model(g.home, g.away), y) - logloss(pmkt, y))
                out["market_overlap"]["market"].append((pmkt, y))
                out["market_overlap"]["model"].append((p_model(g.home, g.away), y))
                out["market_overlap"]["seed"].append((p_seed(g.home, g.away), y))
        actual = nb.actual_winners(bracket, results)
        reached = defaultdict(int)
        for (r, _), t in actual.items():
            reached[t] = max(reached[t], r)
        champ = actual.get((6, 0))
        season_out = {"games": len(games)}
        for name, p in models.items():
            probs = nb.advancement(bracket, p)
            picks, expected = nb.best_bracket(bracket, probs)
            pts, correct = nb.score(picks, actual)
            season_out[name] = {"points": pts, "correct_by_round": correct, "expected": round(expected, 1),
                                "champion_pick": picks[(6, 0)], "p_actual_champion": round(probs[champ][6], 3) if champ else None}
            for t, pr in probs.items():
                for r in range(1, 7):
                    out["advancement"][name][r].append((pr[r], int(reached[t] >= r)))
        season_out["champion"] = champ
        season_out["model_top4"] = [t for t, _ in sorted(((t, ratings.team(t).net) for t in bracket.teams()),
                                                          key=lambda kv: -kv[1])[:4]]
        out["seasons"][s] = season_out
        print(f"tournament {s}: model {season_out['model']['points']} seed {season_out['seed']['points']} "
              f"elo {season_out['elo']['points']}", flush=True)
    return out


# -------------------------------------------------------------------- pools

def resolve_first_four(bracket: nb.Bracket, results: list[tuple[str, str]]) -> nb.Bracket:
    """The bracket ESPN entries are made on: First Four slots hold the team that won them."""
    beat = {frozenset((w, lost)): w for w, lost in results}
    slots = tuple((beat[frozenset(s)],) if len(s) == 2 and frozenset(s) in beat else s for s in bracket.slots)
    return nb.Bracket(slots, bracket.seeds, bracket.regions)


async def public_picks(espn: dict[str, str]) -> dict[int, dict[str, list[float]]]:
    out = {}
    for s in PUBLIC_SEASONS:
        try:
            ch = ncaab_pool.parse_challenge(await ncaab_pool.fetch_challenge(s))
        except (LookupError, ValueError) as exc:
            print(f"public picks {s}: skipped ({exc})", flush=True)
            continue
        missing = [ch.names[c] for c in ch.rates if c not in espn]
        if missing:
            print(f"public picks {s}: teams not in the database {missing}", flush=True)
        out[s] = {espn[c]: r for c, r in ch.rates.items() if c in espn}
    return out


def standin_rates(bracket: nb.Bracket, ratings: Ratings, a: float, b: float) -> dict[str, list[float]]:
    """Public pick rates from seeds and rating: picks follow logistic(a * seed gap + b * net gap / 10)."""
    def p(x, y):
        z = a * (bracket.seeds[y] - bracket.seeds[x]) + b * (ratings.team(x).net - ratings.team(y).net) / 10
        return 1 / (1 + math.exp(-z))
    return {t: v[1:] for t, v in nb.advancement(bracket, p).items()}


def fit_standin(cases: list[tuple[nb.Bracket, Ratings, dict[str, list[float]]]]) -> tuple[float, float, float]:
    """(a, b, rmse) matching real pick rates in every round of the seasons given."""
    from scipy.optimize import minimize

    def loss(x):
        err = [(sr.get(t, [0.0] * 6)[r] - real.get(t, [0.0] * 6)[r]) ** 2
               for br, ra, real in cases for sr in [standin_rates(br, ra, *x)] for t in br.teams() for r in range(6)]
        return float(np.mean(err))
    res = minimize(loss, x0=[0.2, 0.5], method="Nelder-Mead", options={"xatol": 1e-3, "fatol": 1e-7})
    return float(res.x[0]), float(res.x[1]), math.sqrt(res.fun)


def pool_backtest(tb, real: dict[int, dict[str, list[float]]], names: dict[str, str], trust: float = 1.0):
    """Pools with the simulation's odds shrunk toward seeds (``ncaab_pool.shrink``); the seed slope
    for each season is fitted on the other seasons."""
    cases = {}
    for s, (bracket, results, _) in tb["brackets"].items():
        cases[s] = (resolve_first_four(bracket, results), tb["ratings"][s], results)
    a, b, rmse = fit_standin([(cases[s][0], cases[s][1], real[s]) for s in real if s in cases])
    print(f"public stand-in: seed {a:.3f} net {b:.3f} rmse {rmse:.4f}", flush=True)
    seeds = {s: tb["brackets"][s][0].seeds for s in cases}  # unresolved bracket: First Four losers too
    seed_games = {s: [(seeds[s][w], seeds[s][lo], 1) for w, lo in res] for s, (_, _, res) in cases.items()}
    per_season, gains, game_ll = {}, {n: defaultdict(list) for n in POOL_SIZES}, []
    for s, (bracket, ratings, results) in sorted(cases.items()):
        public = real.get(s) or standin_rates(bracket, ratings, a, b)
        beta = seed_beta([t for ss, ts in seed_games.items() if ss != s for t in ts])
        p = ncaab_pool.shrink(ratings.win_prob, seeds[s], trust, beta)
        game_ll += [-math.log(p(w, lo)) for w, lo in results]
        pool = ncaab_pool.Pool(bracket, p, public, sims=10000, opponents=4000, seed=s, names=names)
        actual = pool.actual_slots(nb.actual_winners(bracket, results))
        row = {"public": "espn" if s in real else "stand-in",
               "champion": pool.labels[actual[62]] if actual[62] >= 0 else None,
               "public_top_champion": pool.labels[int(np.argmax(pool.q[:, 5]))]}
        for n in POOL_SIZES:
            best, chalk, _ = pool.optimise(n)
            got = {name: pool.realised_share(e.picks, actual, n) for name, e in (("optimised", best), ("max_points", chalk))}
            row[n] = {"optimised": {"label": best.label, "champion": pool.labels[best.picks[62]],
                                    "expected_win": round(best.win_prob, 4), "realised_win": round(got["optimised"], 4),
                                    "expected_points": round(best.expected_points)},
                      "max_points": {"champion": pool.labels[chalk.picks[62]], "expected_win": round(chalk.win_prob, 4),
                                     "realised_win": round(got["max_points"], 4), "expected_points": round(chalk.expected_points)},
                      "fair_share": round(1 / (n + 1), 4)}
            gains[n][s].append(got["optimised"] - got["max_points"])
        per_season[s] = row
        print(f"pool {s}: " + " ".join(f"N={n} opt {row[n]['optimised']['realised_win']:.3f} "
                                        f"max {row[n]['max_points']['realised_win']:.3f}" for n in POOL_SIZES), flush=True)
    summary_ = {}
    for n in POOL_SIZES:
        def mean(key, sub, which=None):
            seasons_ = [s for s in per_season if which is None or (per_season[s]["public"] == "espn") == which]
            return round(float(np.mean([per_season[s][n][key][sub] for s in seasons_])), 4) if seasons_ else None
        summary_[n] = {"fair_share": round(1 / (n + 1), 4),
                       **{f"{k}_{sub}": mean(k, sub) for k in ("optimised", "max_points") for sub in ("expected_win", "realised_win")},
                       "espn_seasons_realised": {k: mean(k, "realised_win", True) for k in ("optimised", "max_points")},
                       "optimised_minus_max_points_ci": cluster_ci({k: np.array(v) for k, v in gains[n].items()})}
    return {"trust": trust, "tournament_game_log_loss": round(float(np.mean(game_ll)), 4),
            "seed_beta_all": round(seed_beta([t for ts in seed_games.values() for t in ts]), 3),
            "standin": {"seed": round(a, 3), "net": round(b, 3), "rmse": round(rmse, 4)},
            "summary": summary_, "seasons": per_season}


# --------------------------------------------------------------------- main

async def main(out_path: str | None, quick: bool, blowout: bool = False) -> None:
    seasons, ranks, lines, names, espn = await load()
    print(f"loaded {sum(map(len, seasons.values()))} games, {len(lines)} closing lines", flush=True)
    params, grid = (PARAMS, []) if quick else tune(seasons, BLOWOUT_GRID if blowout else GRID)
    print(f"chosen {params}", flush=True)

    pm = priors(seasons, params)
    elo_pre, elo_snaps = elo_snapshots(seasons)
    test = regular_season(seasons, params, pm, TEST)
    with_line = [(g, m) for g, m in test if g.game_id in lines]
    market_sigma = fit_sigma([(-lines[g.game_id], int(g.home_pts > g.away_pts)) for g, m in with_line[::3]])
    reg = {
        "all": {"model": summary([(normal_cdf(m / params.sigma), int(g.home_pts > g.away_pts)) for g, m in test]),
                "elo": summary([(elo_pre[g.game_id], int(g.home_pts > g.away_pts)) for g, m in test])},
        "with_closing_line": {
            "model": summary([(normal_cdf(m / params.sigma), int(g.home_pts > g.away_pts)) for g, m in with_line]),
            "market": summary([(normal_cdf(-lines[g.game_id] / market_sigma), int(g.home_pts > g.away_pts))
                               for g, m in with_line]),
            "elo": summary([(elo_pre[g.game_id], int(g.home_pts > g.away_pts)) for g, m in with_line]),
            "margin_mae_model": round(float(np.mean([abs((g.home_pts - g.away_pts) - m) for g, m in with_line])), 2)
            if with_line else None,
            "margin_mae_market": round(float(np.mean([abs((g.home_pts - g.away_pts) + lines[g.game_id])
                                                      for g, m in with_line])), 2) if with_line else None,
            "market_sigma": round(market_sigma, 2),
        },
    }
    current = max(seasons)
    now_rows = [(g, m) for g, m in regular_season(seasons, params, pm, [current]) if g.game_id in lines]
    reg["current_season_with_line"] = {
        "model": summary([(normal_cdf(m / params.sigma), int(g.home_pts > g.away_pts)) for g, m in now_rows]),
        "market": summary([(normal_cdf(-lines[g.game_id] / market_sigma), int(g.home_pts > g.away_pts))
                           for g, m in now_rows]),
        "margin_mae_model": round(float(np.mean([abs((g.home_pts - g.away_pts) - m) for g, m in now_rows])), 2)
        if now_rows else None,
        "margin_mae_market": round(float(np.mean([abs((g.home_pts - g.away_pts) + lines[g.game_id])
                                                  for g, m in now_rows])), 2) if now_rows else None,
        "mean_abs_gap_to_market": round(float(np.mean([abs(m + lines[g.game_id]) for g, m in now_rows])), 2)
        if now_rows else None,
    }
    print(f"regular season TEST: {json.dumps(reg)}", flush=True)

    tb = tournament_backtest(seasons, ranks, lines, params, elo_snaps, market_sigma)
    games = {k: summary(v) for k, v in tb["games"].items()}
    overlap = {k: summary(v) for k, v in tb["market_overlap"].items()}
    # model minus market log loss on the same tournament games; season-clustered 95% interval
    overlap["model_minus_market_ci"] = cluster_ci(tb["market_diff"])
    adv = {name: {nb.ROUNDS[r - 1]: round(float(np.mean([(p - y) ** 2 for p, y in v])), 4) for r, v in by_r.items()}
           for name, by_r in tb["advancement"].items()}
    # Diagnostic only: is the model over- or under-confident in March relative to the season-fitted sigma?
    tourney_sigma = round(fit_sigma(tb["tourney_margins"]), 2)
    totals = {name: sum(s[name]["points"] for s in tb["seasons"].values()) for name in ("model", "seed", "elo")}
    real = await public_picks(espn)
    pools = {str(t): pool_backtest(tb, real, names, t) for t in POOL_TRUSTS}
    for t, pb in pools.items():
        print(f"pools trust {t}: game log loss {pb['tournament_game_log_loss']} " + " ".join(
            f"N={n} est {v['optimised_expected_win']:.3f} real {v['optimised_realised_win']:.3f}"
            for n, v in pb["summary"].items()), flush=True)

    today = datetime.now(timezone.utc).astimezone(EASTERN).date()
    live = fit(seasons[current], today + timedelta(days=1), params, pm.get(current))
    top = [{"team": names.get(t, t), "net": round(r.net, 1), "off": round(r.off, 1), "def": round(r.dfn, 1),
            "tempo": round(r.tempo, 1), "games": r.games} for t, r in live.ranked()[:25]]

    seasons_named = {s: {**v, "champion": names.get(v["champion"], v["champion"]),
                         "model_top4": [names.get(t, t) for t in v["model_top4"]],
                         **{m: {**v[m], "champion_pick": names.get(v[m]["champion_pick"])} for m in ("model", "seed", "elo")}}
                     for s, v in tb["seasons"].items()}
    report = {
        "generated": datetime.now(timezone.utc).isoformat(),
        "params": params.__dict__, "grid": grid, "regular_season_test": reg,
        "tournament_games": games, "tournament_games_with_line": overlap,
        "advancement_brier": adv, "bracket_points_total": totals, "tournament_sigma": tourney_sigma, "tournaments": seasons_named,
        "pools": pools,
        "current": {"season": current, "as_of": str(today), "home_edge": round(live.home_edge, 2),
                    "mean_eff": round(live.mean_eff, 1), "mean_tempo": round(live.mean_tempo, 1), "top25": top},
    }
    print(json.dumps({k: report[k] for k in ("tournament_games", "tournament_games_with_line",
                                              "advancement_brier", "bracket_points_total", "tournament_sigma")}, indent=1), flush=True)

    print(json.dumps(report["current"], indent=1), flush=True)
    if out_path:
        with open(out_path, "w") as fh:
            json.dump(report, fh, indent=1, default=str)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--quick", action="store_true", help="skip tuning; use the serving PARAMS")
    ap.add_argument("--blowout", action="store_true", help="tune blowout damping on top of the serving settings")
    args = ap.parse_args()
    asyncio.run(main(args.out, args.quick, args.blowout))
