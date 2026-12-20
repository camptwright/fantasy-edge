"""Offline research: walk-forward backtest of the MLB v0 engine (src/services/mlb_engine.py).

Every lineup starter's and starting pitcher's forecast is made from games
before that date only (the state is updated a date at a time), then graded:
- batters: P(hits >= 1), P(hits >= 2), P(total bases >= 2), P(HR >= 1), P(K >= 1);
- starting pitchers: P(strikeouts > line) at 3.5 ... 7.5, and the ranked
  probability score of the whole strikeout distribution.

Baselines: "naive" = the player's own recent rate (this + last season, per
start for batters, Poisson around recent strikeouts per start for pitchers),
lightly shrunk to the league; "league" = the league-wide rate for everyone.

Tune ``Params`` on TUNE, report TEST. Seasons before TUNE only warm the state.

Usage (on the server, after scripts/build_mlb_dataset.py):
    docker compose exec -T -e PYTHONPATH=/app evaluation python scripts/research_mlb_engine.py [--quick] [--out FILE]
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone

import numpy as np

from src.services import mlb_dataset
from src.services.mlb_engine import BatterForecast, Params, State, forecast_lineup, forecast_starter_k

SEASONS = (2021, 2022, 2023, 2024, 2025, 2026)
TUNE = (2024,)
TEST = (2025, 2026)
GRID = {"season_decay": (0.4, 0.6, 0.8), "prior_scale": (0.5, 1.0, 2.0)}
BATTER_EVENTS = {  # name: (forecast stat, line)
    "hits_over_0.5": ("hits", 0.5), "hits_over_1.5": ("hits", 1.5), "tb_over_1.5": ("total_bases", 1.5),
    "hr_over_0.5": ("home_runs", 0.5), "batter_k_over_0.5": ("strikeouts", 0.5),
}
ACTUAL = {"hits": lambda b: b["h"], "total_bases": lambda b: b["h"] + b["d"] + 2 * b["t"] + 3 * b["hr"],
          "home_runs": lambda b: b["hr"], "strikeouts": lambda b: b["so"]}
K_LINES = (3.5, 4.5, 5.5, 6.5, 7.5)
NAIVE_PRIOR = 20.0  # starts of league-rate evidence in the naive baseline


def logloss(p: float, y: int) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return -math.log(p if y else 1 - p)


def lineup(team: dict) -> list[tuple[int, str]]:
    return sorted((b["order"] // 100, pid) for pid, b in team["batters"].items() if b.get("order") and b["order"] % 100 == 0)


class Naive:
    """Per-player event rates per start (this + last season) and recent strikeouts per start."""

    def __init__(self) -> None:
        self.events: dict[tuple[str, int], np.ndarray] = defaultdict(lambda: np.zeros(len(BATTER_EVENTS) + 1))
        self.league: dict[int, np.ndarray] = defaultdict(lambda: np.zeros(len(BATTER_EVENTS) + 1))
        self.ks: dict[str, list[int]] = defaultdict(list)
        self.league_k: list[int] = []

    def flags(self, b: dict) -> np.ndarray:
        return np.array([1.0] + [float(ACTUAL[stat](b) > line) for stat, line in BATTER_EVENTS.values()])

    def add(self, game: dict) -> None:
        for side in ("home", "away"):
            team = game[side]
            for _, pid in lineup(team):
                f = self.flags(team["batters"][pid])
                self.events[(pid, game["season"])] += f
                self.league[game["season"]] += f
            sp = team["starter"]
            if sp and sp in team["pitchers"]:
                self.ks[sp].append(team["pitchers"][sp]["so"])
                self.league_k.append(team["pitchers"][sp]["so"])

    def batter(self, pid: str, season: int) -> np.ndarray:
        lg = self.league.get(season)
        if lg is None or lg[0] < 2000:
            lg = (lg if lg is not None else 0) + self.league[season - 1]
        c = self.events.get((pid, season), np.zeros(len(lg))) + self.events.get((pid, season - 1), np.zeros(len(lg)))
        return (c[1:] + NAIVE_PRIOR * lg[1:] / lg[0]) / (c[0] + NAIVE_PRIOR)

    def k_dist(self, pid: str, size: int = 21) -> np.ndarray:
        lg = float(np.mean(self.league_k[-3000:])) if self.league_k else 5.0
        mine = self.ks.get(pid, [])[-10:]
        mean = (sum(mine) + 3 * lg) / (len(mine) + 3)
        k = np.arange(size)
        pmf = np.exp(-mean) * mean ** k / np.array([math.factorial(int(i)) for i in k])
        return pmf / pmf.sum()


def rps(dist: np.ndarray, actual: int) -> float:
    cdf = np.cumsum(dist)
    obs = (np.arange(len(dist)) >= actual).astype(float)
    return float(((cdf - obs) ** 2).sum())


def run(games: list[dict], params: Params, evaluate: tuple[int, ...], quick: bool = False,
        people: dict | None = None) -> dict:
    state, naive = State(params, people), Naive()
    daily: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))  # loss, n
    rows: dict[str, list[tuple[float, float, float, int, int]]] = defaultdict(list)  # (model, naive, league, y, season)
    k_rows: list[tuple[np.ndarray, np.ndarray, int, int]] = []
    by_date: dict[str, list[dict]] = defaultdict(list)
    for g in games:
        by_date[g["date"]].append(g)
    for day in sorted(by_date):
        todays = by_date[day]
        season = todays[0]["season"]
        if season in evaluate:
            lg_events = naive.league.get(season)
            if lg_events is None or lg_events[0] < 2000:
                lg_events = (lg_events if lg_events is not None else 0) + naive.league[season - 1]
            league_rate = lg_events[1:] / lg_events[0]
            for g in todays:
                for side, other in (("home", "away"), ("away", "home")):
                    team, opp = g[side], g[other]
                    fcs = forecast_lineup(state, lineup(team), side == "home", opp["starter"], g["venue"], season)
                    for slot, pid in lineup(team):
                        fc = fcs[pid]
                        nv = naive.batter(pid, season)
                        b = team["batters"][pid]
                        for i, (name, (stat, line)) in enumerate(BATTER_EVENTS.items()):
                            p = BatterForecast.over(getattr(fc, stat), line)
                            y = int(ACTUAL[stat](b) > line)
                            rows[name].append((p, float(nv[i]), float(league_rate[i]), y, season))
                            daily[name][day][0] += logloss(p, y)
                            daily[name][day][1] += 1
                    sp = team["starter"]
                    if quick or not sp or sp not in team["pitchers"]:
                        continue
                    dist = forecast_starter_k(state, sp, [pid for _, pid in lineup(opp)], g["venue"], season)
                    k_rows.append((dist, naive.k_dist(sp), team["pitchers"][sp]["so"], season))
                    daily["starter_k"][day][0] += rps(dist, team["pitchers"][sp]["so"])
                    daily["starter_k"][day][1] += 1
        for g in todays:
            state.add(g)
            naive.add(g)
    out = {}
    for name, r in rows.items():
        arr = np.array(r)
        out[name] = {"n": len(r), "base_rate": round(float(arr[:, 3].mean()), 4),
                     **{m: round(float(np.mean([logloss(x[i], int(x[3])) for x in r])), 4)
                        for i, m in enumerate(("model", "naive", "league"))},
                     "calibration": calibration([(x[0], int(x[3])) for x in r])}
    if k_rows:
        out["starter_k"] = {
            "n": len(k_rows),
            "rps_model": round(float(np.mean([rps(d, y) for d, _, y, _ in k_rows])), 4),
            "rps_naive": round(float(np.mean([rps(nd, y) for _, nd, y, _ in k_rows])), 4),
            "lines": {str(line): {
                "model": round(float(np.mean([logloss(d[int(line) + 1:].sum(), int(y > line)) for d, _, y, _ in k_rows])), 4),
                "naive": round(float(np.mean([logloss(nd[int(line) + 1:].sum(), int(y > line)) for _, nd, y, _ in k_rows])), 4),
                "base_rate": round(float(np.mean([y > line for *_, y, _ in k_rows])), 4)} for line in K_LINES},
            "mean_k_model": round(float(np.mean([(d * np.arange(len(d))).sum() for d, *_ in k_rows])), 2),
            "mean_k_actual": round(float(np.mean([y for *_, y, _ in k_rows])), 2),
        }
    for name, days in daily.items():
        out[name]["daily"] = dict(days)  # plain dicts: results cross process boundaries
    return out


def compare(new: dict, old: dict, draws: int = 2000) -> dict:
    """Loss difference new - old per forecast (negative = new is better), 95% CI resampling days."""
    out, rng = {}, np.random.default_rng(0)
    for name in new:
        a, b = new[name]["daily"], old[name]["daily"]
        days = sorted(a)
        diff = np.array([a[d][0] - b[d][0] for d in days])
        n = np.array([a[d][1] for d in days], float)
        pick = rng.integers(0, len(days), (draws, len(days)))
        boot = diff[pick].sum(axis=1) / n[pick].sum(axis=1)
        out[name] = [round(float(x), 5) for x in (diff.sum() / n.sum(), *np.percentile(boot, (2.5, 97.5)))]
    return out


def _variant(job: tuple[str, Params, tuple[int, ...]]) -> tuple[str, dict]:
    name, params, evaluate = job
    games, people = mlb_dataset.load([s for s in SEASONS if s <= max(evaluate)])
    return name, run([g for g in games if g.get("type") == "R" and g.get("date")], params, evaluate, people=people)


def platoon_study(out_path: str | None) -> None:
    """Pick the own-split prior on TUNE, then compare v2 (platoon) with v1 on TEST, all other settings equal."""
    off = Params(platoon=False)
    options = {"v1": off, "league split": Params(),
               **{f"own split, prior {k}": Params(platoon_prior=float(k)) for k in (500, 1500, 4000)}}
    with ProcessPoolExecutor(3) as pool:  # half the server's cores: production runs there too
        tune = dict(pool.map(_variant, [(k, p, TUNE) for k, p in options.items()]))
        diffs = {k: compare(tune[k], tune["v1"]) for k in options if k != "v1"}
        for k, d in diffs.items():
            print(f"tune {k}: {d}", flush=True)
        # mean over stats of the relative change in loss, so no stat's scale dominates
        size = {s: sum(v[0] for v in r["daily"].values()) / sum(v[1] for v in r["daily"].values())
                for s, r in tune["v1"].items()}
        best = min(diffs, key=lambda k: np.mean([d[0] / size[s] for s, d in diffs[k].items()]))
        print(f"chosen {best}", flush=True)
        test = dict(pool.map(_variant, [("v1", off, TEST), ("v2", options[best], TEST)]))
    result = compare(test["v2"], test["v1"])
    for r in (*tune.values(), *test.values()):
        for v in r.values():
            v.pop("daily")
    print(json.dumps({"v2_minus_v1": result, "v1": test["v1"], "v2": test["v2"]}), flush=True)
    if out_path:
        with open(out_path, "w") as fh:
            json.dump({"tune": tune, "tune_diffs": diffs, "chosen": best, "test": test, "v2_minus_v1": result}, fh)


def calibration(pairs: list[tuple[float, int]], bins: int = 5) -> list[dict]:
    if not pairs:
        return []
    ps = np.array([p for p, _ in pairs])
    ys = np.array([y for _, y in pairs])
    edges = np.quantile(ps, np.linspace(0, 1, bins + 1))
    out = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (ps >= lo) & (ps <= hi)
        if m.any():
            out.append({"predicted": round(float(ps[m].mean()), 3), "actual": round(float(ys[m].mean()), 3), "n": int(m.sum())})
    return out


def main(out_path: str | None, quick: bool, environment: bool = True) -> None:
    games, people = mlb_dataset.load(SEASONS)
    games = [g for g in games if g.get("type") == "R" and g.get("date")]
    print(f"loaded {len(games)} games", flush=True)
    grid = []
    if quick:
        params = Params(environment=environment)
    else:
        tune_games = [g for g in games if g["season"] <= max(TUNE)]
        for values in itertools.product(*GRID.values()):
            p = Params(**dict(zip(GRID, values)), environment=environment)
            res = run(tune_games, p, TUNE, quick=True, people=people)
            score = float(np.mean([res[e]["model"] for e in BATTER_EVENTS]))
            grid.append({**dict(zip(GRID, values)), "mean_log_loss": round(score, 5),
                         **{e: res[e]["model"] for e in BATTER_EVENTS}})
            print(f"tune {grid[-1]}", flush=True)
        best = min(grid, key=lambda r: r["mean_log_loss"])
        params = Params(**{k: best[k] for k in GRID}, environment=environment)
    print(f"chosen {params}", flush=True)
    test = run(games, params, TEST, people=people)
    for v in test.values():
        v.pop("daily")
    report = {"generated": datetime.now(timezone.utc).isoformat(), "params": params.__dict__, "grid": grid,
              "tune": list(TUNE), "test_seasons": list(TEST), "test": test}
    print(json.dumps({k: {m: v[m] for m in v if m != "calibration"} for k, v in test.items()}, indent=1), flush=True)
    if out_path:
        with open(out_path, "w") as fh:
            json.dump(report, fh, indent=1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--quick", action="store_true", help="skip tuning; default Params")
    ap.add_argument("--no-env", action="store_true", help="v0 batter PA model (no game-environment mixture)")
    ap.add_argument("--platoon", action="store_true", help="tune and test left/right matchups (v2) against v1")
    args = ap.parse_args()
    if args.platoon:
        platoon_study(args.out)
    else:
        main(args.out, args.quick, not args.no_env)
