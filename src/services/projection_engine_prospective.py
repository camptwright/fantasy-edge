"""Prospective capture and paired grading for projection engine v1.

Capture: every projection for a scheduled NFL game kicking off 5 minutes to
72 hours from now (the window fantasy_prospective uses) is frozen create-only
under raw/projection-engine/forecasts. The id binds version, game and player,
so the first observation wins and a rerun cannot replace it with hindsight.

Grading: each frozen engine forecast is paired with the frozen Sleeper
provider-weekly projection for the same player and game, scored with that
league's current settings only if they still hash to the scoring the Sleeper
record was captured under. Both are graded by fantasy_weekly_evidence.grade
against the platform's final league-scored points.

Promotion criterion (reported, never applied): for the CURRENT version only,
at least MIN_WEEKS independent graded weeks (VARIANT_MIN_WEEKS: 5 for the depth variant), the starter-pool paired MAE
difference's week-bootstrap 95% interval entirely below zero, and no
position's interval entirely above zero. `serving_promoted` stays False
regardless; replacing Sleeper in serving is a separate owner decision.
"""

from __future__ import annotations

import ast
import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from sqlalchemy import select

from config.settings import get_settings
from src.models.facts import Game
from src.models.sleeper import SleeperLeague, SleeperLeagueSnapshot
from src.services.fantasy_decision_models import CORE, offensive_weights
from src.services.fantasy_weekly_evidence import grade
from src.services.player_identity import resolve_platform_players
from src.services.projection_engine import RECIPE, project, score
from src.services.roster_stat_prospective import publish

MIN_WEEKS = 6
# The depth/status variant qualifies on 5 graded weeks (owner decision, 2026-10-12).
VARIANT_MIN_WEEKS = {"v1": MIN_WEEKS, "depth": 5, "v2": MIN_WEEKS}
SOURCES = ("projection_engine.py", "game_environment.py")


def version() -> str:
    """Semantic identity: the engine's parsed source (comments ignored) and numpy."""
    root = Path(__file__).resolve().parent
    parts = [ast.dump(ast.parse((root / name).read_text())) for name in SOURCES]
    parts.append(f"numpy={np.__version__}")
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def provider_scoring_hash(scoring: dict) -> str:
    """The exact formula fantasy_weekly_evidence.candidates freezes with."""
    return hashlib.sha256(json.dumps(scoring, sort_keys=True).encode()).hexdigest()


def archive_root() -> Path:
    return Path(get_settings().raw_archive_dir) / "projection-engine"


def depth_version() -> str:
    """Identity of the depth/status variant: v1's sources plus the adjustment."""
    root = Path(__file__).resolve().parent
    return hashlib.sha256((version() + ast.dump(ast.parse((root / "projection_depth.py").read_text())))
                          .encode()).hexdigest()


VARIANTS = {"v1": ("forecasts", "reports"), "depth": ("depth/forecasts", "depth/reports"),
            "v2": ("v2/forecasts", "v2/reports")}


def variant_version(variant: str) -> str:
    if variant == "v2":
        from src.services.projection_engine_v2_prospective import version as v2_version
        return v2_version()
    return version() if variant == "v1" else depth_version()


VARIANT_RECIPES = {"v1": RECIPE, "depth": RECIPE + "_depth", "v2": "projection_engine_v2_lean"}


def _record(p, game, recipe: str, v: str, now: datetime, extra: dict | None = None) -> dict:
    return {"id": hashlib.sha256(f"{v}:{p.game_id}:{p.player_id}".encode()).hexdigest(),
            "recipe": recipe, "version": v, "captured_at": now.isoformat(),
            "game_id": str(p.game_id), "season": game.season, "week": game.week,
            "kickoff": game.game_time.isoformat(), "player_id": str(p.player_id),
            "team_id": str(p.team_id), "position": p.position,
            "stats": {k: round(val, 4) for k, val in p.stats.items()},
            "team_pass_attempts": round(p.team_pass_attempts, 3),
            "team_carries": round(p.team_carries, 3), "implied_points": round(p.implied_points, 3),
            "games_used": p.games_used, "conditional_on_playing": True, "serving_promoted": False,
            **(extra or {})}


async def latest_sleeper_catalog(db) -> tuple[dict, datetime | None]:
    """Newest Sleeper (not ESPN) player catalog snapshot, with its sync time."""
    row = (await db.scalars(select(SleeperLeagueSnapshot).join(
        SleeperLeague, SleeperLeague.league_id == SleeperLeagueSnapshot.league_id).where(
        SleeperLeague.sport == "nfl", SleeperLeague.platform == "sleeper",
        SleeperLeagueSnapshot.kind == "player_metadata").order_by(
        SleeperLeagueSnapshot.synced_at.desc()).limit(1))).first()
    return (row.payload if row and isinstance(row.payload, dict) else {}), (row.synced_at if row else None)


async def capture(db, *, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    games = (await db.scalars(select(Game).where(
        Game.sport == "nfl", Game.status == "scheduled", Game.game_time.is_not(None),
        Game.game_time > now + timedelta(minutes=5),
        Game.game_time <= now + timedelta(hours=72)))).all()
    if not games:
        return {"status": "no_games_in_window", "captured": 0}
    v = version()
    by_id = {g.id: g for g in games}
    projections = await project(db, list(games), now)
    written = 0
    for p in projections.values():
        record = _record(p, by_id[p.game_id], RECIPE, v, now)
        written += bool(publish(archive_root() / "forecasts" / f"{record['id']}.json", record))
    out = {"status": "captured", "version": v, "games": len(games),
           "projected": len(projections), "captured": written}
    # Depth/status variant (E3 amendment): only with a catalog that carries
    # depth fields and is at most two days old; otherwise not captured.
    catalog, synced_at = await latest_sleeper_catalog(db)
    has_depth = any(isinstance(i, dict) and "depth_chart_order" in i for i in catalog.values())
    if not has_depth or synced_at is None or not timedelta(0) <= now - synced_at <= timedelta(days=2):
        out["depth"] = {"status": "no_current_depth_catalog", "captured": 0}
        return out
    from src.services import projection_depth
    depth = await projection_depth.depth_inputs(db, catalog)
    adjusted, removed = await projection_depth.project(db, list(games), now, depth)
    dv, depth_written = depth_version(), 0
    for p in adjusted.values():
        d = depth.get(p.player_id)
        record = _record(p, by_id[p.game_id], projection_depth.RECIPE, dv, now, {
            "depth_catalog_synced_at": synced_at.isoformat(),
            "depth_input": None if d is None else {
                "status": d.status, "injury_status": d.injury_status,
                "depth_chart_position": d.depth_position, "depth_chart_order": d.depth_order}})
        depth_written += bool(publish(archive_root() / "depth" / "forecasts" / f"{record['id']}.json", record))
    out["depth"] = {"status": "captured", "version": dv, "projected": len(adjusted),
                    "removed": len(removed), "captured": depth_written}
    return out


def week_bootstrap_ci(diffs_by_week: dict[int, list[float]], draws: int = 4000, seed: int = 7):
    if len(diffs_by_week) < 2:
        return None
    rng = np.random.default_rng(seed)
    weeks = list(diffs_by_week)
    means = []
    for _ in range(draws):
        sample = np.concatenate([diffs_by_week[weeks[i]] for i in rng.choice(len(weeks), size=len(weeks))])
        means.append(sample.mean())
    return [float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))]


def summarize(rows: list[dict]) -> dict:
    if not rows:
        return {"n": 0, "weeks": [], "independent_weeks": 0, "season_weeks": [], "ci": None}
    diffs: dict[int, list[float]] = {}
    for r in rows:
        diffs.setdefault((r.get("season"), r["week"]), []).append(r["engine_error"] - r["sleeper_error"])
    return {"n": len(rows), "weeks": sorted({r["week"] for r in rows}),
            "independent_weeks": len(diffs),
            "season_weeks": [{"season": s, "week": w} for s, w in sorted(diffs, key=str)],
            "engine_mae": round(float(np.mean([r["engine_error"] for r in rows])), 3),
            "sleeper_mae": round(float(np.mean([r["sleeper_error"] for r in rows])), 3),
            "engine_bias": round(float(np.mean([r["engine"] - r["actual"] for r in rows])), 3),
            "sleeper_bias": round(float(np.mean([r["sleeper"] - r["actual"] for r in rows])), 3),
            "paired_difference": round(float(np.mean([r["engine_error"] - r["sleeper_error"] for r in rows])), 3),
            "ci": week_bootstrap_ci(diffs)}


POOL = {"QB": 12, "RB": 24, "WR": 30, "TE": 12}


def starter_pool(rows: list[dict]) -> list[dict]:
    """Top-N by Sleeper's projection or by the challenger's, per league-week-position.

    Never by the outcome: the 2023-2024 holdout (docs/2026-10-12-engine-research.md)
    showed adding actual top-N turns a 0.10-point engine deficit into a
    0.16-point lead, because it rewards whichever source projected boom weeks.
    Ranking by one source alone favours the other (its high projections
    regress), so both sources choose.
    """
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        groups.setdefault((r["league_id"], r.get("season"), r["week"], r["position"]), []).append(r)
    selected = []
    for (_, _, _, position), members in groups.items():
        n = POOL.get(position, 0)
        keep = {id(r) for r in sorted(members, key=lambda r: -r["sleeper"])[:n]}
        keep |= {id(r) for r in sorted(members, key=lambda r: -r["engine"])[:n]}
        selected.extend(r for r in members if id(r) in keep)
    return selected


def evidence_breakdown(rows):
    return {"by_position": {p: summarize([r for r in rows if r['position'] == p]) for p in POOL},
            "by_week": [{"season": s, "week": w,
                         **summarize([r for r in rows if r.get('season') == s and r['week'] == w]),
                         "positions": {p: summarize([r for r in rows if r.get('season') == s and r['week'] == w and r['position'] == p]) for p in POOL}}
                        for s, w in sorted({(r.get('season'), r['week']) for r in rows}, key=str)]}


def promotion_check(rows: list[dict], min_weeks: int = MIN_WEEKS) -> dict:
    pool = starter_pool(rows)
    overall = summarize(pool)
    positions = {p: summarize([r for r in pool if r["position"] == p]) for p in POOL}
    blockers = []
    if overall["independent_weeks"] < min_weeks:
        blockers.append(f"needs_{min_weeks}_graded_weeks_has_{overall['independent_weeks']}")
    if overall["ci"] is None or overall["ci"][1] >= 0:
        blockers.append("pool_improvement_not_established")
    worse = [p for p, s in positions.items() if s["ci"] and s["ci"][0] > 0]
    if worse:
        blockers.append("worse_than_sleeper:" + ",".join(worse))
    return {"eligible_for_owner_review": not blockers, "blockers": blockers, "required_weeks": min_weeks,
            "pool": overall, "positions": positions, "serving_promoted": False}


def blend_rows(rows: list[dict], weights: dict[str, float] | float = 0.5) -> list[dict]:
    """The decision projection on graded rows: w * engine + (1 - w) * provider.

    Mirrors fantasy_decision_models.blend_engine_v2: a provider projection of
    zero or less stays the provider's (out or bye; the engine is conditional
    on playing).
    """
    out = []
    for r in rows:
        w = weights if isinstance(weights, float) else weights.get(r["position"], 0.5)
        value = w * r["engine"] + (1 - w) * r["sleeper"] if r["sleeper"] > 0 else r["sleeper"]
        out.append({**r, "engine": round(value, 2), "engine_error": abs(value - r["actual"])})
    return out


WEIGHT_GRID = tuple(i / 10 for i in range(11))


def fit_weights(rows: list[dict]) -> dict[str, float]:
    """Per-position weight on the engine minimising MAE over `rows` (grid of tenths, ties to 0.5)."""
    weights = {}
    for position in POOL:
        members = [r for r in rows if r["position"] == position and r["sleeper"] > 0]
        if members:
            weights[position] = min(WEIGHT_GRID, key=lambda w: (
                np.mean([abs(w * r["engine"] + (1 - w) * r["sleeper"] - r["actual"]) for r in members]), abs(w - 0.5)))
    return weights


def position_weight_candidate(rows: list[dict]) -> dict:
    """Expanding-window research: fit earlier weeks, evaluate the next week.

    Corrected historical outcomes may arrive later; this is chronological
    retrospective research until an actual pregame weight record is frozen.
    """
    weeks = sorted({(r.get("season") or 0, r["week"]) for r in rows})
    if len(weeks) < 3:
        return {"status": f"needs_3_graded_weeks_has_{len(weeks)}", "serving_promoted": False}
    held, folds = [], []
    for week in weeks[2:]:
        train = [r for r in rows if (r.get("season") or 0, r["week"]) < week]
        test = [r for r in rows if (r.get("season") or 0, r["week"]) == week]
        weights = fit_weights(train)
        fitted = blend_rows(test, weights)
        folds.append({'test_season': week[0] or None, 'test_week': week[1],
                      'training_weeks': [{'season': s or None, 'week': w} for s, w in weeks if (s, w) < week],
                      'weights': weights, 'test_rows': len(test)})
        fixed = {(r["game_id"], r["player_id"], r["league_id"]): r for r in blend_rows(test)}
        held += [{**r, "sleeper": fixed[(r["game_id"], r["player_id"], r["league_id"])]["engine"],
                  "sleeper_error": fixed[(r["game_id"], r["player_id"], r["league_id"])]["engine_error"]} for r in fitted]
    return {"status": "research", "weights_all_weeks": fit_weights(rows),
            "comparison": "expanding_window_earlier_weeks_only_vs_fixed_half",
            "evidence_type": "chronological_retrospective_corrected_history",
            "folds": folds, "vs_fixed_half": summarize(held), "serving_promoted": False}


def production_blend(rows: list[dict]) -> dict:
    from src.services.fantasy_decision_models import V2_WEIGHTS
    blended = blend_rows(rows, V2_WEIGHTS)
    return {"members": ["sleeper", "engine_v2"], "weight": V2_WEIGHTS, "all_paired": summarize(blended),
            "promotion": promotion_check(blended), **evidence_breakdown(blended),
            "position_weights": position_weight_candidate(rows)}


async def espn_league_rows(db, engine: dict, leagues: dict) -> dict:
    """v2 and the v2 + ESPN blend in ESPN leagues, graded against ESPN's reconciled player scores.

    The provider is ESPN's own applied total, frozen pregame by
    fantasy_weekly_evidence; v2 is scored with that league's ESPN rules
    (player_scoring), and positions whose rules v2 cannot fully score are skipped.
    """
    from src.services.fantasy_decision_models import player_scoring
    from src.services.fantasy_weekly_evidence import grade_archive
    provider_dir = Path(get_settings().raw_archive_dir) / "fantasy-prospective" / "provider-weekly"
    engine_games = {game_id for game_id, _ in engine}
    records = [json.loads(p.read_text()) for p in sorted(provider_dir.glob("*.json"))]
    records = [r for r in records if r["league_id"].startswith("espn:")
               and r.get("prediction", {}).get("source") == "espn" and r["game_id"] in engine_games]
    identity = await resolve_platform_players(db, "espn", sorted({r["player_id"] for r in records}))
    rows, statuses = [], {}

    def count(status):
        statuses[status] = statuses.get(status, 0) + 1
    for r in records:
        player, league = identity.get(r["player_id"]), leagues.get(r["league_id"])
        frozen = engine.get((r["game_id"], str(player.id))) if player else None
        if frozen is None or league is None:
            count("unpaired")
            continue
        if datetime.fromisoformat(frozen["captured_at"]) >= datetime.fromisoformat(frozen["kickoff"]):
            count("invalid_engine_capture_time")
            continue
        scoring, gaps = player_scoring(league, r["position"])
        if gaps:
            count("partial_scoring")
            continue
        game = await db.get(Game, uuid.UUID(r["game_id"]))
        archive = await db.get(SleeperLeagueSnapshot, (r["league_id"], r["week"], "historical_player_scores"))
        result = grade_archive(r, game, archive)
        if result["status"] != "graded_platform_total":
            count(result.get("result_blocker", result["status"]))
            continue
        points = score(frozen["stats"], {CORE[k]: w for k, w in offensive_weights(scoring).items() if k in CORE})
        count("graded")
        rows.append({"league_id": r["league_id"], "season": game.season, "week": r["week"], "position": r["position"],
                     "game_id": r["game_id"], "player_id": str(player.id), "actual": result["actual"],
                     "sleeper": r["prediction"]["points"], "engine": round(points, 2),
                     "sleeper_error": result["absolute_error"], "engine_error": abs(points - result["actual"])})
    blended = blend_rows(rows)
    return {"provider": "espn", "note": "'sleeper' fields hold the ESPN provider projection in this section",
            "statuses": statuses, "engine_v2": summarize(rows), "blend": summarize(blended),
            "blend_promotion": promotion_check(blended), "blend_by_position":
            {p: summarize([r for r in blended if r["position"] == p]) for p in POOL}}


async def graded_rows(db, variant: str = "v1") -> tuple[list[dict], dict, dict, dict]:
    """Frozen engine forecasts paired with frozen Sleeper projections and graded league results.

    Returns (rows, statuses, engine forecasts by (game, player), leagues by id).
    """
    root = archive_root()
    forecasts_dir, _ = VARIANTS[variant]
    current = variant_version(variant)
    engine = [json.loads(p.read_text()) for p in sorted((root / forecasts_dir).glob("*.json"))]
    engine = {(r["game_id"], r["player_id"]): r for r in engine if r["version"] == current}
    provider_dir = Path(get_settings().raw_archive_dir) / "fantasy-prospective" / "provider-weekly"
    sleeper = [json.loads(p.read_text()) for p in sorted(provider_dir.glob("*.json"))]
    engine_games = {game_id for game_id, _ in engine}
    sleeper = [r for r in sleeper if not r["league_id"].startswith("espn:")
               and r.get("prediction", {}).get("source") == "sleeper"
               and r["game_id"] in engine_games]
    identity = await resolve_platform_players(db, "sleeper", sorted({r["player_id"] for r in sleeper}))
    leagues = {lg.league_id: lg for lg in (await db.scalars(select(SleeperLeague))).all()}
    rows, statuses = [], {}

    def count(status):
        statuses[status] = statuses.get(status, 0) + 1

    for r in sleeper:
        player = identity.get(r["player_id"])
        frozen = engine.get((r["game_id"], str(player.id))) if player else None
        league = leagues.get(r["league_id"])
        if frozen is None or league is None:
            count("unpaired")
            continue
        if datetime.fromisoformat(frozen["captured_at"]) >= datetime.fromisoformat(frozen["kickoff"]):
            count("invalid_engine_capture_time")
            continue
        if r.get("scoring_hash") != provider_scoring_hash(league.scoring_settings):
            count("scoring_changed_since_capture")
            continue
        game = await db.get(Game, uuid.UUID(r["game_id"]))
        snapshot = await db.get(SleeperLeagueSnapshot, (r["league_id"], r["week"], "matchups"))
        result = grade(r, game, snapshot)
        if result["status"] != "graded_platform_total":
            count(result["status"])
            continue
        weights = {CORE[k]: w for k, w in offensive_weights(league.scoring_settings).items() if k in CORE}
        points = score(frozen["stats"], weights)
        count("graded")
        rows.append({"league_id": r["league_id"], "season": game.season, "week": r["week"], "position": r["position"],
                     "game_id": r["game_id"], "player_id": str(player.id),
                     "actual": result["actual"], "sleeper": r["prediction"]["points"],
                     "engine": round(points, 2), "sleeper_error": result["absolute_error"],
                     "engine_error": abs(points - result["actual"])})
    return rows, statuses, engine, leagues


async def report(db, variant: str = "v1") -> dict:
    root = archive_root()
    _, reports_dir = VARIANTS[variant]
    current = variant_version(variant)
    rows, statuses, engine, leagues = await graded_rows(db, variant)
    from src.services.fantasy_outcomes import load_model
    model = load_model() or {}
    weights = model.get("candidate_blend_weights", {})
    blended = [{**r, "engine": round(w * r["engine"] + (1 - w) * r["sleeper"], 2),
                "engine_error": abs(w * r["engine"] + (1 - w) * r["sleeper"] - r["actual"])}
               for r in rows if (w := weights.get(r["position"])) is not None]
    # Only weeks after the weights were fitted are prospective for the blend.
    fitted = model.get("fitted_at")
    fitted_week = max(model.get("fit_data", {}).get("paired_weeks", [0]) or [0])
    out_blend = {"weights": weights, "fitted_at": fitted,
                 "prospective_weeks_after": fitted_week,
                 "all_paired": summarize(blended),
                 "evidence_type": "retrospective_reconstructed_current_weights",
                 "promotion": {"eligible_for_owner_review": False,
                               "blockers": ["blend_weights_not_frozen_with_forecasts"],
                               "serving_promoted": False}}
    sources = {}
    if variant == "v1":
        # Second source and consensus (FantasyPros method): frozen pregame
        # ESPN projections on the same rows, each graded against Sleeper.
        from src.services import espn_projections
        espn = espn_projections.frozen()
        espn_rows, consensus_rows = [], []
        for row in rows:
            frozen_espn = espn.get((row["game_id"], row["player_id"]))
            if frozen_espn is None:
                continue
            pts = espn_projections.score(frozen_espn["stats"], offensive_weights(leagues[row["league_id"]].scoring_settings))
            consensus = (row["sleeper"] + pts + row["engine"]) / 3
            espn_rows.append({**row, "engine": round(pts, 2), "engine_error": abs(pts - row["actual"])})
            consensus_rows.append({**row, "engine": round(consensus, 2), "engine_error": abs(consensus - row["actual"])})
        sources = {"espn": {"frozen_forecasts": len(espn), "all_paired": summarize(espn_rows),
                            "promotion": promotion_check(espn_rows)},
                   "consensus": {"members": ["sleeper", "espn", "engine_v1"], "weights": "equal",
                                 "all_paired": summarize(consensus_rows), "promotion": promotion_check(consensus_rows)}}
    if variant == "v2":
        sources = {"production_blend": production_blend(rows),
                   "espn_league": await espn_league_rows(db, engine, leagues)}
    out = {"generated_at": datetime.now(timezone.utc).isoformat(), "variant": variant, **sources,
           "candidate_blend": out_blend,
           "recipe": VARIANT_RECIPES[variant], "version": current, "engine_forecasts": len(engine), "statuses": statuses,
           "all_paired": summarize(rows), "promotion": promotion_check(rows, VARIANT_MIN_WEEKS[variant]),
           **evidence_breakdown(rows),
           "evidence_type": "immutable_pregame_forecasts_current_version",
           "starter_pool_selection": "top_n_by_sleeper_or_challenger_projection",
           "status": "prospective_research", "serving_promoted": False}
    publish(root / reports_dir / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')}.json", out)
    return out
