"""Live men's college basketball forecasts (research sport ``ncaab``).

``capture`` freezes one pregame home-win probability per game into
``model_predictions`` (artifact ``VERSION``), from efficiency ratings fitted
on every game before the game's own (US Eastern) date - the same walk-forward
rule the backtest in ``scripts/research_ncaab_model.py`` used. The first
forecast for a game is the one that counts; later runs never rewrite it.

``review`` grades the frozen forecasts against the closing spread (ESPN
pickcenter, converted to a win probability with ``MARKET_SIGMA``) for the
promotion review. Nothing here is served: ncaab is a research sport, and
promotion stays an owner decision.

The current ratings table is also written to the raw archive
(``ncaab-ratings/latest.json``) for anyone who wants to look.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import get_settings
from src.models.facts import Game
from src.models.governance import ModelPrediction
from src.services.ncaab_ratings import GameRow, Params, Ratings, fit, possessions
from src.utils.odds_math import normal_cdf, remove_vig_two_way

SPORT = "ncaab"
VERSION = "ncaab-eff-v2"  # bump with PARAMS: a new version starts a new prospective record
PARAMS = Params(prior_games=4.0, carryover=1.0, half_life_days=None, sigma=11.86)  # tuned 2011-2017 on clean data 2026-12-21 (v1: sigma 11.12), see research_ncaab_model.py
MARKET_SIGMA = 10.46  # closing spread -> win probability, fitted on 2018-2026 regular seasons
MIN_DAYS = 30  # game-days before the review gives a verdict
EASTERN = ZoneInfo("America/New_York")
BOX = ("fga", "oreb", "tov", "fta")


def season_of(day: date) -> int:
    """ESPN's season year: the year of that season's tournament."""
    return day.year + 1 if day.month >= 7 else day.year


def local_day(when: datetime) -> date:
    return when.astimezone(EASTERN).date()


async def load_seasons(db: AsyncSession, seasons: list[int] | None = None) -> dict[int, list[GameRow]]:
    """Final ncaab games with possessions from the team box scores, by season, in date order."""
    where = "and g.season = any(:seasons)" if seasons else ""
    params = {"seasons": seasons} if seasons else {}
    games = (await db.execute(text(f"""
        select g.id::text, g.season, g.game_time, g.home_team_id::text, g.away_team_id::text,
               g.home_score, g.away_score, g.neutral_site, g.event_note
        from games g
        where g.sport = 'ncaab' and g.status = 'final' and g.home_score is not null
          and g.away_score is not null and g.game_time is not null
          and g.home_team_id is not null and g.away_team_id is not null {where}
    """), params)).all()
    stats = (await db.execute(text(f"""
        select s.game_id::text, s.team_id::text, s.stat_type, s.value
        from team_game_stats s join games g on g.id = s.game_id
        where g.sport = 'ncaab' and s.stat_type = any(:types) {where}
    """), {**params, "types": [*BOX, "periods"]})).all()
    box: dict[tuple[str, str], dict[str, float]] = defaultdict(dict)
    for gid, tid, stat, value in stats:
        box[(gid, tid)][stat] = value
    out: dict[int, list[GameRow]] = defaultdict(list)
    for gid, season, when, home, away, hs, as_, neutral, note in games:
        hb, ab = box.get((gid, home), {}), box.get((gid, away), {})
        poss, periods = None, 2
        if all(k in hb for k in BOX) and all(k in ab for k in BOX):
            poss = (possessions(*(hb[k] for k in BOX)) + possessions(*(ab[k] for k in BOX))) / 2
            periods = int(hb.get("periods") or 2)
        out[season].append(GameRow(gid, season, local_day(when), home, away, int(hs), int(as_),
                                   bool(neutral), poss, periods, note))
    for rows in out.values():
        rows.sort(key=lambda g: (g.day, g.game_id))
    return dict(out)


def season_end(rows: list[GameRow]) -> date:
    return rows[-1].day + timedelta(days=1)


async def current_ratings(db: AsyncSession, today: date, params: Params = PARAMS) -> Ratings:
    """Ratings from every game of today's season before today, primed by last season's final fit."""
    season = season_of(today)
    seasons = await load_seasons(db, [season - 1, season])
    prev = seasons.get(season - 1)
    prior = fit(prev, season_end(prev), params) if prev else None
    return fit(seasons.get(season, []), today, params, prior)


def _archive() -> Path:
    return Path(get_settings().raw_archive_dir) / "ncaab-ratings"


def _write_ratings(ratings: Ratings, names: dict[str, str]) -> None:
    directory = _archive()
    directory.mkdir(parents=True, exist_ok=True)
    body = {"version": VERSION, "as_of": str(ratings.as_of), "mean_eff": round(ratings.mean_eff, 2),
            "home_edge": round(ratings.home_edge, 2), "mean_tempo": round(ratings.mean_tempo, 2),
            "teams": [{"team_id": t, "team": names.get(t, t), "net": round(r.net, 2), "off": round(r.off, 2),
                       "def": round(r.dfn, 2), "tempo": round(r.tempo, 2), "games": r.games}
                      for t, r in ratings.ranked() if r.games]}
    tmp = directory / "latest.json.tmp"
    tmp.write_text(json.dumps(body))
    tmp.replace(directory / "latest.json")


async def capture(db: AsyncSession, now: datetime | None = None) -> dict:
    """Freeze forecasts for today's not-yet-started games that have none."""
    now = now or datetime.now(timezone.utc)
    today = local_day(now)
    start = datetime.combine(today, datetime.min.time(), EASTERN)
    games = (await db.scalars(select(Game).where(
        Game.sport == SPORT, Game.status == "scheduled", Game.game_time.is_not(None),
        Game.game_time > now, Game.game_time < start + timedelta(days=1),
        Game.home_team_id.is_not(None), Game.away_team_id.is_not(None)))).all()
    ratings = await current_ratings(db, today)
    names = dict((await db.execute(text("select id::text, name from teams where sport = 'ncaab'"))).all())
    _write_ratings(ratings, names)
    if not games:
        return {"games": 0, "captured": 0, "as_of": str(today)}
    have = set((await db.scalars(select(ModelPrediction.game_id).where(
        ModelPrediction.artifact_version == VERSION, ModelPrediction.game_id.in_([g.id for g in games])))).all())
    captured = 0
    for g in games:
        if g.id in have:
            continue
        home, away = str(g.home_team_id), str(g.away_team_id)
        margin, total, poss = ratings.predict(home, away, g.neutral_site)
        h, a = ratings.team(home), ratings.team(away)
        db.add(ModelPrediction(
            artifact_version=VERSION, game_id=g.id, market="moneyline", side="home", line=None,
            probability=round(normal_cdf(margin / ratings.sigma), 4), generated_at=now,
            evidence={"as_of": str(today), "margin": round(margin, 2), "total": round(total, 1),
                      "possessions": round(poss, 1), "neutral": g.neutral_site,
                      "home": {"net": round(h.net, 2), "games": h.games},
                      "away": {"net": round(a.net, 2), "games": a.games}}))
        captured += 1
    await db.commit()
    return {"games": len(games), "captured": captured, "as_of": str(today)}


def _logloss(p: float, y: int) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return -math.log(p if y else 1 - p)


_GRADED = """
    select p.probability, g.home_score, g.away_score, g.game_time,
           (select l.line from team_market_lines l
             where l.game_id = g.id and l.market = 'spread' and l.side = 'home'
               and l.line_type = 'closing' and l.line is not null
             order by l.observed_at desc limit 1) as closing_spread,
           (select l.price_american from team_market_lines l
             where l.game_id = g.id and l.source = 'pinnacle' and l.market = 'moneyline' and l.side = 'home'
               and l.price_american is not null and l.observed_at < g.game_time
             order by l.observed_at desc limit 1) as pin_home,
           (select l.price_american from team_market_lines l
             where l.game_id = g.id and l.source = 'pinnacle' and l.market = 'moneyline' and l.side = 'away'
               and l.price_american is not null and l.observed_at < g.game_time
             order by l.observed_at desc limit 1) as pin_away,
           (select l.line from team_market_lines l
             where l.game_id = g.id and l.source = 'pinnacle' and l.market = 'spread' and l.side = 'home'
               and l.line is not null and l.observed_at < g.game_time
             order by l.observed_at desc limit 1) as pin_spread
    from model_predictions p join games g on g.id = p.game_id
    where p.artifact_version = :version and g.status = 'final'
      and g.home_score is not null and g.away_score is not null and g.home_score <> g.away_score
"""


def pinnacle_probability(pin_home: int | None, pin_away: int | None, pin_spread: float | None) -> float | None:
    """Pinnacle's last pre-tip home win probability: de-vigged moneyline, else its spread."""
    if pin_home is not None and pin_away is not None:
        return remove_vig_two_way(pin_home, pin_away)[0]
    if pin_spread is not None:
        return normal_cdf(-pin_spread / MARKET_SIGMA)
    return None


def _grade(out: dict, graded: list[tuple[float, int, date, float]]) -> dict:
    """(model prob, home won, game day, benchmark prob) -> log-loss comparison clustered by game day."""
    from src.services.promotion_review import INSUFFICIENT, cluster_ci, verdict

    out = {**out, "n": len(graded), "minimum": MIN_DAYS}
    if not graded:
        return {**out, "clusters": 0, "verdict": INSUFFICIENT}
    diffs = defaultdict(list)
    for prob, y, day, bench in graded:
        diffs[day].append(_logloss(prob, y) - _logloss(bench, y))
    ci = cluster_ci(diffs)
    flat = [d for v in diffs.values() for d in v]
    return {**out, "clusters": len(diffs),
            "candidate_log_loss": round(sum(_logloss(p, y) for p, y, _, _ in graded) / len(graded), 4),
            "benchmark_log_loss": round(sum(_logloss(b, y) for _, y, _, b in graded) / len(graded), 4),
            "difference": round(sum(flat) / len(flat), 4), "ci": ci,
            "verdict": verdict(ci, len(diffs), MIN_DAYS)}


async def _graded_rows(db: AsyncSession) -> list:
    return (await db.execute(text(_GRADED), {"version": VERSION})).all()


async def review(db: AsyncSession) -> dict:
    """Promotion-review entry: frozen forecasts vs the closing spread (ESPN pickcenter), game-day clustered."""
    rows = await _graded_rows(db)
    graded = [(r.probability, int(r.home_score > r.away_score), local_day(r.game_time),
               normal_cdf(-r.closing_spread / MARKET_SIGMA)) for r in rows if r.closing_spread is not None]
    return _grade({"id": "ncaab_game_model", "name": f"College basketball efficiency ratings ({VERSION})",
                   "benchmark": "Market (closing spread as a win probability)",
                   "metric": "log loss, game-day clustered 95% CI", "forecasts": len(rows)}, graded)


async def review_pinnacle(db: AsyncSession) -> dict:
    """Promotion-review entry: the same forecasts vs Pinnacle's last pre-tip price (polled since 2026-12-18)."""
    rows = await _graded_rows(db)
    graded, from_spread = [], 0
    for r in rows:
        bench = pinnacle_probability(r.pin_home, r.pin_away, r.pin_spread)
        if bench is None:
            continue
        from_spread += r.pin_home is None or r.pin_away is None
        graded.append((r.probability, int(r.home_score > r.away_score), local_day(r.game_time), bench))
    return _grade({"id": "ncaab_game_model_pinnacle", "name": f"College basketball efficiency ratings ({VERSION})",
                   "benchmark": "Pinnacle (last pre-tip moneyline, de-vigged; spread when no moneyline)",
                   "metric": "log loss, game-day clustered 95% CI", "forecasts": len(rows),
                   "benchmark_from_spread": from_spread}, graded)


_BOARD = """
    select g.id::text as game_id, g.game_time, g.status, g.neutral_site, g.home_score, g.away_score,
           h.name as home, a.name as away, p.probability, p.evidence,
           (select l.price_american from team_market_lines l
             where l.game_id = g.id and l.source = 'pinnacle' and l.market = 'moneyline' and l.side = 'home'
               and l.price_american is not null and l.observed_at < g.game_time
             order by l.observed_at desc limit 1) as pin_home,
           (select l.price_american from team_market_lines l
             where l.game_id = g.id and l.source = 'pinnacle' and l.market = 'moneyline' and l.side = 'away'
               and l.price_american is not null and l.observed_at < g.game_time
             order by l.observed_at desc limit 1) as pin_away,
           (select l.line from team_market_lines l
             where l.game_id = g.id and l.source = 'pinnacle' and l.market = 'spread' and l.side = 'home'
               and l.line is not null and l.observed_at < g.game_time
             order by l.observed_at desc limit 1) as pin_spread
    from model_predictions p join games g on g.id = p.game_id
    join teams h on h.id = g.home_team_id join teams a on a.id = g.away_team_id
    where p.artifact_version = :version and g.game_time >= :start and g.game_time < :end
    order by g.game_time, h.name
"""


async def board(db: AsyncSession, now: datetime | None = None) -> dict:
    """Experimental page: yesterday's and today's frozen forecasts next to Pinnacle, the ratings top 25,
    and the live record (the promotion-review entries)."""
    today = local_day(now or datetime.now(timezone.utc))
    start = datetime.combine(today - timedelta(days=1), datetime.min.time(), EASTERN)
    rows = (await db.execute(text(_BOARD), {"version": VERSION, "start": start, "end": start + timedelta(days=2)})).all()
    games = []
    for r in rows:
        pin = pinnacle_probability(r.pin_home, r.pin_away, r.pin_spread)
        final = r.status == "final" and r.home_score is not None and r.away_score is not None
        games.append({"game_id": r.game_id, "day": str(local_day(r.game_time)), "tip": r.game_time.isoformat(),
                      "status": r.status, "home": r.home, "away": r.away, "neutral": bool(r.neutral_site),
                      "model_home": round(r.probability, 4), "pinnacle_home": None if pin is None else round(pin, 4),
                      "margin": (r.evidence or {}).get("margin"),
                      "home_score": r.home_score if final else None, "away_score": r.away_score if final else None})
    path = _archive() / "latest.json"
    ratings = json.loads(path.read_text()) if path.exists() else {}
    return {"version": VERSION, "today": str(today), "games": games,
            "ratings": {k: ratings.get(k) for k in ("as_of", "home_edge")} | {"top": (ratings.get("teams") or [])[:25]},
            "record": [await review(db), await review_pinnacle(db)]}
