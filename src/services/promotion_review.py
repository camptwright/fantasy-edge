"""Promotion review: every experiment against the benchmark it would have to replace.

Each lab grades itself against its own control (Sleeper alone, a player's season
average, the lab's own baseline). Those controls are weaker than what the app
serves, so "beats its baseline" is not grounds for promotion. This review scores
each candidate against the served projection or the market instead, on the same
graded rows, and gives one verdict. It never promotes anything: promotion stays
an owner decision.
"""
from __future__ import annotations

import gzip
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from config.settings import get_settings

# Verdicts, best first. Lower loss is better everywhere in this module.
PROMOTION_CANDIDATE = "promotion_candidate"      # beats the benchmark, CI excludes zero
NO_CLEAR_DIFFERENCE = "no_clear_difference"      # CI spans zero
WORSE = "worse_than_benchmark"                   # loses, CI excludes zero
INSUFFICIENT = "insufficient_data"
OWN_BASELINE_ONLY = "own_baseline_only"          # never compared with what is served

MIN_WEEKS = 6


def root() -> Path:
    return Path(get_settings().raw_archive_dir) / "promotion-review"


def _read(path: Path):
    data = path.read_bytes()
    return json.loads(gzip.decompress(data) if path.suffix == ".gz" else data)


def cluster_ci(diffs: dict, draws: int = 4000, seed: int = 7) -> list[float] | None:
    """95% interval for the mean difference, resampling whole clusters (weeks or games)."""
    keys = [k for k, v in diffs.items() if len(v)]
    if len(keys) < 2:
        return None
    rng = np.random.default_rng(seed)
    means = [np.concatenate([diffs[keys[i]] for i in rng.choice(len(keys), len(keys))]).mean() for _ in range(draws)]
    return [round(float(np.quantile(means, 0.025)), 4), round(float(np.quantile(means, 0.975)), 4)]


def verdict(ci: list[float] | None, clusters: int, minimum: int) -> str:
    if clusters < minimum or ci is None:
        return INSUFFICIENT
    if ci[1] < 0:
        return PROMOTION_CANDIDATE
    if ci[0] > 0:
        return WORSE
    return NO_CLEAR_DIFFERENCE


def compare(rows: list[dict], candidate: str, benchmark: str, cluster: str = "week", minimum: int = MIN_WEEKS) -> dict:
    """Paired absolute-error comparison of two columns against `actual`."""
    diffs = defaultdict(list)
    for r in rows:
        diffs[r[cluster]].append(abs(r[candidate] - r["actual"]) - abs(r[benchmark] - r["actual"]))
    if not rows:
        return {"n": 0, "clusters": 0, "verdict": INSUFFICIENT}
    ci = cluster_ci(diffs)
    return {"n": len(rows), "clusters": len(diffs),
            "candidate_mae": round(float(np.mean([abs(r[candidate] - r["actual"]) for r in rows])), 3),
            "benchmark_mae": round(float(np.mean([abs(r[benchmark] - r["actual"]) for r in rows])), 3),
            "difference": round(float(np.mean(np.concatenate([np.array(v) for v in diffs.values()]))), 4),
            "ci": ci, "verdict": verdict(ci, len(diffs), minimum)}


def shared_pool(rows: list[dict], columns: list[str], sizes: dict[str, int]) -> list[dict]:
    """Projected starters: top-N per league-week-position by any of the compared sources (never by outcome)."""
    groups = defaultdict(list)
    for r in rows:
        groups[(r["league_id"], r.get("season"), r["week"], r["position"])].append(r)
    pool = []
    for (_, _, _, position), members in groups.items():
        n, keep = sizes.get(position, 0), set()
        for column in columns:
            keep |= {id(r) for r in sorted(members, key=lambda r: -r[column])[:n]}
        pool += [r for r in members if id(r) in keep]
    return pool


def _gate(sleeper: float, value: float) -> float:
    # A provider projection of zero or less is an out/bye; the app keeps it (blend_engine_v2).
    return sleeper if sleeper <= 0 else value


def projection_rows(v1: list[dict], v2: list[dict], espn: dict) -> list[dict]:
    """Join engine v1 rows, engine v2 rows and frozen ESPN points on (league, season, week, player)."""
    from src.services.fantasy_decision_models import V2_WEIGHTS
    def key(r):
        return r["league_id"], r.get("season"), r["week"], r["player_id"]
    v2_points = {key(r): r["engine"] for r in v2}
    out = []
    for r in v1:
        k = key(r)
        if k not in v2_points or k not in espn:
            continue
        s, w = r["sleeper"], V2_WEIGHTS.get(r["position"], 0.5)
        out.append({"league_id": r["league_id"], "season": r.get("season"), "week": r["week"],
                    "position": r["position"], "actual": r["actual"], "sleeper": s,
                    "served": _gate(s, w * v2_points[k] + (1 - w) * s),
                    "consensus": _gate(s, (s + espn[k] + r["engine"]) / 3)})
    return out


async def projection_consensus(db) -> dict:
    from src.services import espn_projections
    from src.services.projection_engine_prospective import POOL, graded_rows
    from src.services.fantasy_decision_models import offensive_weights
    v1, _, _, leagues = await graded_rows(db, "v1")
    v2, *_ = await graded_rows(db, "v2")
    frozen = espn_projections.frozen()
    espn = {}
    for r in v1:
        f = frozen.get((r["game_id"], r["player_id"]))
        if f is not None:
            espn[(r["league_id"], r.get("season"), r["week"], r["player_id"])] = espn_projections.score(
                f["stats"], offensive_weights(leagues[r["league_id"]].scoring_settings))
    rows = projection_rows(v1, v2, espn)
    pool = shared_pool(rows, ["sleeper", "served", "consensus"], POOL)
    result = compare(pool, "consensus", "served")
    return {"id": "projection_consensus", "name": "Projection consensus: Sleeper + ESPN + engine v1",
            "benchmark": "Served projection (Sleeper + engine v2, per-position weights)",
            "metric": "fantasy points MAE, projected-starter pool, week-clustered 95% CI",
            "own_gate": "eligible vs Sleeper alone", **result,
            "by_position": {p: compare([r for r in pool if r["position"] == p], "consensus", "served") for p in POOL}}


def specialist_rows(raw: Path) -> list[dict]:
    """Latest pregame one-game K/DEF specialist estimate per (league, player, game), joined to the provider's."""
    actual = {}
    reports = raw / "fantasy-specialist-prospective" / "reports"
    latest = {}
    for p in sorted(reports.iterdir()) if reports.exists() else []:
        latest[p.name.split("-", 1)[1]] = p
    for p in latest.values():
        actual.update({g["id"]: g["actual_points"] for g in _read(p)["grades"] if g.get("status") == "graded"})
    spec = {}
    for p in (raw / "fantasy-specialist-prospective" / "forecasts").glob("*.json"):
        r = json.loads(p.read_text())
        if r["horizon_games"] != 1 or r["cohort"] not in ("K", "DEF") or r["id"] not in actual:
            continue
        k = (r["league_id"], r["player_id"], r["game_ids"][0])
        if k not in spec or r["captured_at"] > spec[k]["captured_at"]:
            spec[k] = {**r, "actual": actual[r["id"]]}
    provider = {}
    for p in (raw / "fantasy-prospective" / "provider-weekly").glob("*.json"):
        r = json.loads(p.read_text())
        if r.get("position") not in ("K", "DEF") or r["captured_at"] >= r["kickoff"]:
            continue
        k = (r["league_id"], r["player_id"], r["game_id"])
        if k not in provider or r["captured_at"] > provider[k]["captured_at"]:
            provider[k] = r
    return [{"week": provider[k]["week"], "position": s["cohort"], "actual": s["actual"],
             "candidate": s["candidate_points"], "provider": provider[k]["prediction"]["points"]}
            for k, s in spec.items() if k in provider]


def specialists(raw: Path) -> dict:
    rows = specialist_rows(raw)
    return {"id": "kicker_defense_specialist", "name": "Kicker/defense specialist (shrunk season average)",
            "benchmark": "Served provider projection (Sleeper or ESPN)",
            "metric": "fantasy points MAE, week-clustered 95% CI",
            "own_gate": "beats the player's own season average", **compare(rows, "candidate", "provider"),
            "by_position": {p: compare([r for r in rows if r["position"] == p], "candidate", "provider")
                            for p in ("K", "DEF")}}


def game_predictor(governance: dict) -> dict:
    review = ((governance.get("review") or {}).get("promotion_check") or {})
    lab, market = review.get("paired_candidate") or {}, review.get("market_benchmark") or {}
    games = (review.get("review") or {}).get("independent_games") or 0
    needed = (review.get("protocol") or {}).get("minimum_independent_games", 200)
    out = {"id": "nfl_game_predictor", "name": "NFL game predictor (lab blended with market)",
           "benchmark": "Market (no-vig closing-side probability)", "metric": "Brier score, lower is better",
           "n": games, "clusters": games, "minimum": needed,
           "candidate_brier": lab.get("brier"), "benchmark_brier": market.get("brier")}
    if not lab.get("brier") or not market.get("brier"):
        return {**out, "verdict": INSUFFICIENT}
    out["difference"] = round(lab["brier"] - market["brier"], 4)
    # The registered protocol carries no interval yet; the fixed sample decides.
    if games < needed:
        return {**out, "verdict": INSUFFICIENT, "note": f"behind the market so far; {games} of {needed} games"
                if out["difference"] > 0 else f"ahead of the market so far; {games} of {needed} games"}
    return {**out, "verdict": WORSE if out["difference"] > 0 else NO_CLEAR_DIFFERENCE}


def win_probability(report: dict | None, minimum: int = 50) -> dict:
    summary = (report or {}).get("summary") or {}
    n, brier = summary.get("n", 0), summary.get("brier")
    out = {"id": "fantasy_win_probability", "name": "Fantasy matchup win probability",
           "benchmark": "Coin flip (Brier 0.25)", "metric": "Brier score, lower is better",
           "n": n, "clusters": len(summary.get("weeks") or []), "minimum": minimum,
           "candidate_brier": brier, "benchmark_brier": 0.25}
    if brier is None:
        return {**out, "verdict": INSUFFICIENT}
    out["difference"] = round(brier - 0.25, 4)
    return {**out, "verdict": INSUFFICIENT if n < minimum else (WORSE if brier >= 0.25 else NO_CLEAR_DIFFERENCE),
            "note": "not yet better than a coin flip" if brier >= 0.25 else "better than a coin flip so far"}


def td_scorers(record: dict | None, minimum_games: int = 50) -> dict:
    overall = (record or {}).get("overall") or {}
    diff = overall.get("blend_minus_v2") or {}
    games = overall.get("games", 0)
    return {"id": "td_scorer_blend", "name": "Anytime-TD scorer (engine v2 + market by position)",
            "benchmark": "Engine v2 touchdown rate alone", "metric": "log loss, game-clustered 95% CI",
            "n": overall.get("n", 0), "clusters": games, "minimum": minimum_games,
            "difference": diff.get("log_loss"), "ci": diff.get("ci"),
            "verdict": verdict(diff.get("ci"), games, minimum_games)}


def own_baseline(name: str, ident: str, metrics: list[dict]) -> dict:
    """Labs whose candidate is only graded against their own control."""
    rows = [m for m in metrics if m.get("candidate_mae") is not None and m.get("baseline_mae") is not None]
    n = sum(m["n"] for m in rows)
    diff = sum(m["n"] * (m["candidate_mae"] - m["baseline_mae"]) for m in rows) / n if n else None
    return {"id": ident, "name": name, "benchmark": "Lab's own baseline (not the served projection)",
            "metric": "stat MAE, n-weighted across stats and versions", "n": n,
            "difference": None if diff is None else round(diff, 4), "verdict": OWN_BASELINE_ONLY,
            "note": "graded per stat line, not fantasy points; no comparison with what the app serves"}


def nba_props(report: dict | None) -> dict:
    cal = (report or {}).get("calibration") or []
    n = sum(c["n"] for c in cal)
    model = sum(c["n"] * c["model_brier"] for c in cal) / n if n else None
    market = sum(c["n"] * c["market_brier"] for c in cal) / n if n else None
    out = {"id": "nba_prop_model", "name": "NBA prop model", "benchmark": "Market (no-vig over probability)",
           "metric": "Brier score, lower is better", "n": n,
           "candidate_brier": None if model is None else round(model, 4),
           "benchmark_brier": None if market is None else round(market, 4)}
    if model is None:
        return {**out, "verdict": INSUFFICIENT}
    return {**out, "difference": round(model - market, 4), "verdict": WORSE if model > market else NO_CLEAR_DIFFERENCE}


def _latest_file(directory: Path):
    files = sorted(p for p in directory.glob("*.json*")) if directory.exists() else []
    return _read(files[-1]) if files else None


async def build(db) -> dict:
    from src.api.routers.nfl_predictor import nfl_governance
    from src.services import ncaab_forecasts, td_scorer_lab
    from src.services.outcome_prospective import archive_root as outcome_root
    from src.services.roster_stat_prospective import latest as nfl_players
    from src.services.college_prospective import latest as college_players
    raw = Path(get_settings().raw_archive_dir)
    entries, errors = [], {}
    steps = [
        ("projection_consensus", lambda: projection_consensus(db)),
        ("kicker_defense_specialist", lambda: _now(specialists(raw))),
        ("nfl_game_predictor", lambda: _later(nfl_governance(db=db), game_predictor)),
        ("fantasy_win_probability", lambda: _now(win_probability(_latest_file(outcome_root() / "reports")))),
        ("td_scorer_blend", lambda: _now(td_scorers((td_scorer_lab.latest() or {}).get("record")))),
        ("nfl_player_lab", lambda: _now(own_baseline("NFL player stat lab (usage blend)", "nfl_player_lab",
                                                     (nfl_players() or {}).get("metrics") or []))),
        ("college_player_lab", lambda: _now(own_baseline("College player stat lab (usage blend)", "college_player_lab",
                                                         (college_players() or {}).get("metrics") or []))),
        ("nba_prop_model", lambda: _now(nba_props(_latest_file(raw / "nba-prop-forecasts-v2" / "reports")))),
        ("ncaab_game_model", lambda: ncaab_forecasts.review(db)),
        ("ncaab_game_model_pinnacle", lambda: ncaab_forecasts.review_pinnacle(db)),
    ]
    for ident, step in steps:
        try:
            entries.append(await step())
        except Exception as exc:  # one broken lab must not hide the others
            errors[ident] = type(exc).__name__
    order = [PROMOTION_CANDIDATE, NO_CLEAR_DIFFERENCE, INSUFFICIENT, OWN_BASELINE_ONLY, WORSE]
    entries.sort(key=lambda e: order.index(e["verdict"]))
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "entries": entries, "errors": errors,
            "candidates": [e["id"] for e in entries if e["verdict"] == PROMOTION_CANDIDATE],
            "note": "Each experiment against what it would replace. Nothing is promoted automatically.",
            "serving_promoted": False}


async def _now(value):
    return value


async def _later(awaitable, fn):
    return fn(await awaitable)


async def run(db) -> dict:
    from src.services.roster_stat_prospective import publish
    out = await build(db)
    directory = root()
    directory.mkdir(parents=True, exist_ok=True)
    tmp = directory / "latest.json.tmp"
    tmp.write_text(json.dumps(out))
    tmp.replace(directory / "latest.json")
    publish(directory / "reports" / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')}.json", out)
    return {"entries": len(out["entries"]), "candidates": out["candidates"], "errors": out["errors"]}


def latest() -> dict:
    path = root() / "latest.json"
    if not path.exists():
        return {"status": "no_review_yet", "entries": [], "serving_promoted": False}
    return json.loads(path.read_text())
