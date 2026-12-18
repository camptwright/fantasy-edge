"""Men's college basketball team box scores and closing lines from ESPN summaries.

Efficiency ratings need possessions, and possessions need each team's
field-goal and free-throw attempts, offensive rebounds and turnovers - the
scoreboard has no offensive rebounds or turnovers, so every final game's
`/summary?event=` is fetched once (~230 KB, mostly play-by-play, which is
not kept). Verified live 2026-12-18: team box scores back to 2010,
`pickcenter` closing spread/total from ~2014 (numberFire/TeamRankings,
later DraftKings).

Writes `team_game_stats` (source espn_ncaab_box) and closing lines into
`team_market_lines` (source espn_pickcenter, line_type closing). Attempts
are tracked in `result_sync_states` (provider espn_ncaab_box): a synced
game is never re-fetched; failures back off and give up after
MAX_ATTEMPTS as "unavailable" (e.g. a box score ESPN never published).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import and_, or_, select, text
from sqlalchemy.dialects.postgresql import insert

from config.settings import get_settings
from src.ingest.lines import record_team_line
from src.ingest.runs import record_run
from src.models.facts import Game, TeamGameStat
from src.models.governance import ResultSyncState
from src.models.identity import Team

SOURCE = "espn_ncaab_box"
LINES_SOURCE = "espn_pickcenter"
MAX_ATTEMPTS = 5
NEVER = timedelta(days=3650)
CONCURRENCY = 4
# "made-attempted" pairs, then single counts. totalTurnovers includes team turnovers.
PAIRS = {"fieldGoalsMade-fieldGoalsAttempted": ("fgm", "fga"),
         "threePointFieldGoalsMade-threePointFieldGoalsAttempted": ("fg3m", "fg3a"),
         "freeThrowsMade-freeThrowsAttempted": ("ftm", "fta")}
COUNTS = {"offensiveRebounds": "oreb", "defensiveRebounds": "dreb", "totalRebounds": "reb", "assists": "ast",
          "steals": "stl", "blocks": "blk", "totalTurnovers": "tov", "fouls": "pf"}
REQUIRED = ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "tov")


def _number(text: Any) -> float | None:
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


def team_box(payload: dict) -> dict[str, dict[str, float]]:
    """{ESPN team id: {stat: value}} for teams whose box has every REQUIRED stat."""
    out = {}
    for team in (payload.get("boxscore") or {}).get("teams") or []:
        team_id = str((team.get("team") or {}).get("id") or "")
        stats: dict[str, float] = {}
        for row in team.get("statistics") or []:
            name, text = row.get("name"), row.get("displayValue")
            if name in PAIRS:
                made, _, attempted = str(text).partition("-")
                made, attempted = _number(made), _number(attempted)
                if made is not None and attempted is not None and made <= attempted:
                    stats[PAIRS[name][0]], stats[PAIRS[name][1]] = made, attempted
            elif name in COUNTS and _number(text) is not None:
                stats[COUNTS[name]] = _number(text)
        if team_id and all(k in stats for k in REQUIRED):
            out[team_id] = stats
    return out


def periods(payload: dict) -> float | None:
    """Halves plus overtimes played (2 = regulation), from the header linescores."""
    competitors = (((payload.get("header") or {}).get("competitions") or [{}])[0]).get("competitors") or []
    counts = {len(c.get("linescores") or []) for c in competitors}
    return float(counts.pop()) if len(counts) == 1 and counts != {0} else None


def closing_line(payload: dict) -> dict[str, float]:
    """{'home_spread', 'total'} from the first pickcenter entry that has them.

    The home line comes from `details` ("SYR -14.5" names the favourite),
    matched against this payload's own home/away abbreviations - negative
    when home is favoured, the storage convention - rather than trusting the
    sign of `spread`. A favourite matching neither side is skipped."""
    competitors = (((payload.get("header") or {}).get("competitions") or [{}])[0]).get("competitors") or []
    abbreviation = {c.get("homeAway"): str((c.get("team") or {}).get("abbreviation") or "") for c in competitors}
    out: dict[str, float] = {}
    for pick in payload.get("pickcenter") or []:
        if "home_spread" not in out:
            favourite, _, number = str(pick.get("details") or "").partition(" ")
            size = _number(number.lstrip("-+"))
            if favourite.upper() in ("EVEN", "PK"):
                out["home_spread"] = 0.0
            elif size is not None and favourite and favourite == abbreviation.get("home"):
                out["home_spread"] = -size
            elif size is not None and favourite and favourite == abbreviation.get("away"):
                out["home_spread"] = size
        total = pick.get("overUnder")
        if "total" not in out and isinstance(total, (int, float)) and not isinstance(total, bool) and total > 0:
            out["total"] = float(total)
        if len(out) == 2:
            break
    return out


async def upsert_team_stats(db, game_id, stats: dict, *, source: str, now: datetime | None = None) -> int:
    """stats: {team_id: {stat_type: value}}; insert or update in place."""
    now = now or datetime.now(timezone.utc)
    rows = [{"game_id": game_id, "team_id": team_id, "stat_type": stat, "value": float(value),
             "source": source, "observed_at": now}
            for team_id, values in stats.items() for stat, value in values.items()]
    if not rows:
        return 0
    statement = insert(TeamGameStat).values([{**r, "id": uuid.uuid4()} for r in rows])
    await db.execute(statement.on_conflict_do_update(
        constraint="uq_team_game_stat",
        set_={"value": statement.excluded.value, "source": statement.excluded.source,
              "observed_at": statement.excluded.observed_at}))
    return len(rows)


async def due_games(db, limit: int, now: datetime) -> list[Game]:
    state = and_(ResultSyncState.game_id == Game.id, ResultSyncState.provider == SOURCE)
    return list((await db.scalars(select(Game).outerjoin(ResultSyncState, state).where(
        Game.sport == "ncaab", Game.status == "final", Game.espn_event_id.is_not(None),
        Game.home_team_id.is_not(None), Game.away_team_id.is_not(None),
        or_(ResultSyncState.game_id.is_(None), ResultSyncState.next_attempt_at <= now))
        .order_by(Game.game_time.desc().nulls_last(), Game.id).limit(limit))).all())


async def _fetch(client: httpx.AsyncClient, gate: asyncio.Semaphore, event_id: str) -> dict | Exception:
    url = f"{get_settings().espn_base_urls['ncaab']}/summary"
    async with gate:
        for attempt in range(3):
            try:
                response = await client.get(url, params={"event": event_id})
                if response.status_code in (429, 500, 502, 503, 504):
                    await asyncio.sleep(2 ** attempt * 2)
                    continue
                response.raise_for_status()
                return response.json()
            except (httpx.HTTPError, ValueError) as exc:
                if attempt == 2:
                    return exc
                await asyncio.sleep(2 ** attempt)
        return RuntimeError(f"ESPN summary {event_id}: still throttled")


async def _mark(db, game: Game, now: datetime, status: str, detail: dict) -> None:
    state = await db.get(ResultSyncState, (game.id, SOURCE))
    if state is None:
        state = ResultSyncState(game_id=game.id, provider=SOURCE, attempts=0)
        db.add(state)
    state.attempts = (state.attempts or 0) + 1
    state.last_attempt_at = now
    if status == "failed" and state.attempts >= MAX_ATTEMPTS:
        status = "unavailable"
    state.status = status
    state.next_attempt_at = now + (NEVER if status in ("synced", "unavailable") else timedelta(hours=2 ** state.attempts))
    state.detail = json.dumps(detail)[:2000]


async def sync_ncaab_box(db, limit: int = 120, *, now: datetime | None = None) -> dict:
    """Fetch summaries for up to `limit` due final games, newest first."""
    now = now or datetime.now(timezone.utc)
    # One box sync at a time (the scheduled task and the history backfill
    # would otherwise fetch the same newest games and race to create the same
    # result_sync_states rows). Held until this batch commits.
    if not await db.scalar(text("SELECT pg_try_advisory_xact_lock(hashtextextended('ncaab-box', 0))")):
        return {"busy": True}
    games = await due_games(db, limit, now)
    if not games:
        await db.commit()
        return {"due": 0}
    teams = {t.id: t for t in (await db.scalars(select(Team).where(Team.sport == "ncaab"))).all()}
    counts = {"due": len(games), "synced": 0, "failed": 0, "stats": 0, "lines": 0}
    async with record_run(db, SOURCE) as run:
        async with httpx.AsyncClient(timeout=30.0, headers={"User-Agent": "Mozilla/5.0"}) as client:
            gate = asyncio.Semaphore(CONCURRENCY)
            payloads = await asyncio.gather(*(_fetch(client, gate, g.espn_event_id) for g in games))
        for game, payload in zip(games, payloads):
            if isinstance(payload, Exception):
                await _mark(db, game, now, "failed", {"error": type(payload).__name__})
                counts["failed"] += 1
                continue
            home, away = teams.get(game.home_team_id), teams.get(game.away_team_id)
            box = team_box(payload)
            sides = {game.home_team_id: box.get(home.espn_id) if home else None,
                     game.away_team_id: box.get(away.espn_id) if away else None}
            if any(v is None for v in sides.values()) or game.home_score is None or game.away_score is None:
                await _mark(db, game, now, "failed", {"error": "incomplete_box"})
                counts["failed"] += 1
                continue
            sides[game.home_team_id]["points"] = float(game.home_score)
            sides[game.away_team_id]["points"] = float(game.away_score)
            played = periods(payload)
            if played:
                for values in sides.values():
                    values["periods"] = played
            counts["stats"] += await upsert_team_stats(db, game.id, sides, source=SOURCE, now=now)
            line = closing_line(payload)
            entries = []
            if "home_spread" in line:
                entries += [("spread", "home", line["home_spread"]), ("spread", "away", -line["home_spread"])]
            if "total" in line:
                entries += [("total", "over", line["total"]), ("total", "under", line["total"])]
            for market, side, value in entries:
                if await record_team_line(db, game_id=game.id, market=market, side=side, line=value,
                                          price_american=None, source=LINES_SOURCE, line_type="closing"):
                    counts["lines"] += 1
            await _mark(db, game, now, "synced", {"stats": True, "closing_line": sorted(line)})
            counts["synced"] += 1
        run.rows_written = counts["stats"]
        run.detail = json.dumps(counts)
        await db.commit()
    return counts
