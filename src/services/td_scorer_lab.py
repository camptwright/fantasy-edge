"""Anytime-touchdown scorer lab: research only, never a betting or serving path.

Recipe ``td_scorer_market_blend_v1`` (docs/2026-12-14-td-scorer-lab.md):
a player's expected rushing + receiving touchdowns is a per-position mix of
engine v2's projection and the sportsbook anytime-TD price,

    lambda = w[pos] * lambda_market + (1 - w[pos]) * lambda_v2,  P(TD) = 1 - exp(-lambda)

Market prices are de-vigged the way the October research did (pin_adj):
Pinnacle's two-sided quote directly, every other book shifted in log-odds by
its average gap to Pinnacle. The weights and shifts were fitted on 2026 weeks
6-14 and are frozen here; changing either is a new recipe with its own record.
Players without a market price fall back to v2 alone.

Forecasts are frozen create-only 0-3 hours before kickoff and graded against
this app's final stats, so the lab builds a prospective record that nothing
was tuned on. Like the bet itself, a player with no stat line is void.
"""

from __future__ import annotations

import collections
import json
import math
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

RECIPE = "td_scorer_market_blend_v1"
FROZEN_AT = "2026-12-14"
# Market weight per position, fitted on weeks 6-14 (leave-one-week-out stable).
WEIGHTS = {"QB": 0.75, "RB": 1.0, "WR": 0.10, "TE": 0.45}
# Log-odds shift from each book's Yes price to Pinnacle's no-vig price.
SHIFTS = {"draftkings": -0.081, "betmgm": -0.095, "caesars": -0.107}
TD_KEYS = ("rushing_touchdowns", "receiving_touchdowns", "fumble_recovery_tds", "special_teams_tds")
FREEZE_WINDOW = timedelta(hours=3)
BOARD_HORIZON = timedelta(days=7)
NOTE = ("Research only: an experimental model with a short track record. "
        "Not betting advice, and not used for any bet.")


def _logit(p: float) -> float:
    return math.log(p / (1 - p))


def _expit(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def _implied(american: int) -> float:
    return 100 / (american + 100) if american > 0 else -american / (-american + 100)


def market_probability(books: dict[str, dict]) -> float | None:
    """Mean de-vigged Yes probability across books, or None without a usable quote."""
    values = []
    for book, quote in books.items():
        yes = _implied(quote["yes"])
        if book == "pinnacle" and quote.get("no"):
            no = _implied(quote["no"])
            values.append(yes / (yes + no))
        elif book in SHIFTS and 0 < yes < 1:
            values.append(_expit(_logit(yes) + SHIFTS[book]))
    return sum(values) / len(values) if values else None


def expected_touchdowns(stats: dict) -> float:
    return float(stats.get("rushing_touchdowns", 0) or 0) + float(stats.get("receiving_touchdowns", 0) or 0)


def probability(position: str | None, v2_lambda: float, market_p: float | None) -> float:
    weight = WEIGHTS.get(position or "", 0.0) if market_p is not None else 0.0
    market_lambda = -math.log(1 - market_p) if weight else 0.0
    return -math.expm1(-(weight * market_lambda + (1 - weight) * max(v2_lambda, 0.0)))


def fair_american(p: float) -> int | None:
    if not 0 < p < 1:
        return None
    return round(-100 * p / (1 - p)) if p >= 0.5 else round(100 * (1 - p) / p)


def root():
    from src.services.projection_engine_prospective import archive_root
    return archive_root() / "td-scorer"


def _stamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def latest_v2(game_ids: set[str], now: datetime) -> dict[tuple[str, str], dict]:
    """Newest v2 forecast per (game, player) captured before now and before kickoff."""
    from src.services.projection_engine_prospective import archive_root
    out = {}
    for path in (archive_root() / "v2" / "forecasts").glob("*.json"):
        r = json.loads(path.read_text())
        if r["game_id"] not in game_ids or r["position"] not in WEIGHTS:
            continue
        captured = _stamp(r["captured_at"])
        if captured > now or captured >= _stamp(r["kickoff"]):
            continue
        key = (r["game_id"], r["player_id"])
        if key not in out or r["captured_at"] > out[key]["captured_at"]:
            out[key] = r
    return out


def latest_quotes(game_ids: set[str], now: datetime) -> dict[tuple[str, str], dict[str, dict]]:
    """Newest pre-kickoff anytime-TD quote per book, grouped by (game, player)."""
    from src.services import td_market
    out: dict[tuple[str, str], dict[str, dict]] = collections.defaultdict(dict)
    for (gid, pid, book), q in td_market.frozen().items():
        if gid in game_ids and _stamp(q["source_updated_at"]) <= now:
            out[(gid, pid)][book] = q
    return out


async def board(db, now: datetime, horizon: timedelta = BOARD_HORIZON) -> list[dict]:
    """Every upcoming game's players ranked by touchdown probability."""
    from src.models.facts import Game
    from src.models.identity import Player, Team
    games = (await db.scalars(select(Game).where(
        Game.sport == "nfl", Game.status == "scheduled", Game.game_time.is_not(None),
        Game.game_time > now, Game.game_time <= now + horizon).order_by(Game.game_time))).all()
    ids = {str(g.id) for g in games}
    forecasts = latest_v2(ids, now)
    quotes = latest_quotes(ids, now)
    teams = {str(t.id): t for t in (await db.scalars(select(Team).where(Team.sport == "nfl"))).all()}
    pids = {pid for _, pid in forecasts}
    names = {str(p.id): p.full_name for p in (await db.scalars(
        select(Player).where(Player.id.in_(pids)))).all()} if pids else {}
    out = []
    for g in games:
        gid, players = str(g.id), []
        for (fgid, pid), f in forecasts.items():
            if fgid != gid:
                continue
            books = quotes.get((gid, pid), {})
            v2_lambda = expected_touchdowns(f["stats"])
            market_p = market_probability(books)
            p = probability(f["position"], v2_lambda, market_p)
            best = max(books.items(), key=lambda kv: kv[1]["yes"], default=None)
            team = teams.get(f.get("team_id") or "")
            players.append({
                "player_id": pid, "name": names.get(pid, "Unknown"), "position": f["position"],
                "team": team.nflverse_abbr if team else None,
                "probability": round(p, 4), "fair_price": fair_american(p),
                "v2_probability": round(-math.expm1(-v2_lambda), 4),
                "market_probability": round(market_p, 4) if market_p is not None else None,
                "best_book": best[0] if best else None, "best_price": best[1]["yes"] if best else None,
                "edge": round(p - _implied(best[1]["yes"]), 4) if best else None,
                "v2_captured_at": f["captured_at"], "v2_version": f["version"],
                "quote_books": sorted(books)})
        if players:
            home, away = teams.get(str(g.home_team_id)), teams.get(str(g.away_team_id))
            out.append({"game_id": gid, "season": g.season, "week": g.week,
                        "kickoff": g.game_time.isoformat(),
                        "home": home.nflverse_abbr if home else None, "away": away.nflverse_abbr if away else None,
                        "players": sorted(players, key=lambda x: -x["probability"])})
    return out


async def freeze(db, now: datetime) -> dict:
    """Create-only pregame record for each player whose game kicks off within the window."""
    from src.services.roster_stat_prospective import publish
    written = seen = 0
    for game in await board(db, now, FREEZE_WINDOW):
        for p in game["players"]:
            seen += 1
            written += bool(publish(root() / "forecasts" / f"{game['game_id']}_{p['player_id']}.json", {
                "recipe": RECIPE, "frozen_at": FROZEN_AT, "captured_at": now.isoformat(),
                "game_id": game["game_id"], "season": game["season"], "week": game["week"],
                "kickoff": game["kickoff"], **p, "serving_promoted": False}))
    return {"seen": seen, "written": written}


def _log_loss(p: float, y: int) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


def summarize(rows: list[dict], seed: int = 7) -> dict:
    """Log loss of the blend, v2 and market; game-clustered bootstrap CI for blend minus v2."""
    import numpy as np
    if not rows:
        return {"n": 0}
    observed = sum(r["y"] for r in rows) / len(rows)
    out = {"n": len(rows), "games": len({r["game_id"] for r in rows}),
           "weeks": sorted({r["week"] for r in rows}), "observed_rate": round(observed, 4)}
    for key in ("probability", "v2_probability"):
        out[key] = {"log_loss": round(sum(_log_loss(r[key], r["y"]) for r in rows) / len(rows), 4),
                    "mean_p": round(sum(r[key] for r in rows) / len(rows), 4)}
    priced = [r for r in rows if r["market_probability"] is not None]
    if priced:
        out["market_probability"] = {"n": len(priced), "log_loss": round(
            sum(_log_loss(r["market_probability"], r["y"]) for r in priced) / len(priced), 4)}
    by_game = collections.defaultdict(list)
    for r in rows:
        by_game[r["game_id"]].append(_log_loss(r["probability"], r["y"]) - _log_loss(r["v2_probability"], r["y"]))
    games = sorted(by_game)
    diff = sum(sum(v) for v in by_game.values()) / len(rows)
    rng = np.random.default_rng(seed)
    means = [float(np.mean(np.concatenate([by_game[g] for g in rng.choice(games, len(games))])))
             for _ in range(2000)] if len(games) > 1 else []
    out["blend_minus_v2"] = {"log_loss": round(diff, 4), "ci": [round(float(np.quantile(means, q)), 4)
                             for q in (0.025, 0.975)] if means else None}
    return out


async def grade(db) -> dict:
    """Join frozen forecasts to final stats; players with no stat line are void."""
    from src.models.facts import Game, PlayerGameStat
    records = [json.loads(p.read_text()) for p in (root() / "forecasts").glob("*.json")]
    ids = {r["game_id"] for r in records}
    final = {str(g.id) for g in (await db.scalars(select(Game).where(
        Game.id.in_(ids), Game.status == "final"))).all()} if ids else set()
    stats: dict[tuple[str, str], float] = {}
    if final:
        for gid, pid, stat, value in (await db.execute(select(
                PlayerGameStat.game_id, PlayerGameStat.player_id, PlayerGameStat.stat_type, PlayerGameStat.value)
                .where(PlayerGameStat.game_id.in_(final)))).all():
            key = (str(gid), str(pid))
            stats[key] = stats.get(key, 0.0) + (float(value or 0) if stat in TD_KEYS else 0.0)
    rows, statuses = [], collections.Counter()
    for r in records:
        key = (r["game_id"], r["player_id"])
        if r["game_id"] not in final:
            statuses["awaiting_final"] += 1
        elif key not in stats:
            statuses["void_no_stat_line"] += 1
        else:
            statuses["graded"] += 1
            rows.append({**r, "y": int(stats[key] >= 1)})
    return {"recipe": RECIPE, "evidence_type": "prospective_frozen_pregame", "statuses": dict(statuses),
            "overall": summarize(rows),
            "by_week": [{"season": s, "week": w, **summarize([r for r in rows if (r["season"], r["week"]) == (s, w)])}
                        for s, w in sorted({(r["season"], r["week"]) for r in rows})]}


def _replace(path, payload) -> None:
    """Atomic overwrite for the mutable board/report snapshots (forecasts stay create-only)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(payload, allow_nan=False, default=str))
    os.replace(tmp, path)


async def run(db, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    frozen = await freeze(db, now)
    games = await board(db, now)
    report = await grade(db)
    _replace(root() / "_board.json", {"recipe": RECIPE, "generated_at": now.isoformat(), "games": games})
    _replace(root() / "_report.json", {**report, "generated_at": now.isoformat()})
    return {"frozen": frozen, "games": len(games), "statuses": report["statuses"]}


def latest() -> dict:
    """The API's read: last board and report written by the hourly task."""
    def read(name):
        path = root() / name
        return json.loads(path.read_text()) if path.exists() else None
    board_snapshot = read("_board.json") or {"games": []}
    return {"recipe": RECIPE, "frozen_at": FROZEN_AT, "weights": WEIGHTS, "note": NOTE,
            "serving_promoted": False, "board": board_snapshot, "record": read("_report.json"),
            "development": DEVELOPMENT}


# Retrospective evidence the recipe was chosen on (2026 weeks 6-14, 128 games,
# 2,530 priced player-games). Development, not a prospective record.
DEVELOPMENT = {
    "weeks": "2026 weeks 6-14", "games": 128, "player_games": 2530,
    "leave_one_week_out_log_loss_vs_v2": -0.0053, "ci": [-0.0099, -0.0012],
    "fantasy_points_mae_vs_v2": -0.020, "fantasy_points_ci": [-0.034, -0.005],
}
