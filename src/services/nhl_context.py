"""Which team each NHL player played for in each game, from archived NHL box scores.

The NHL counterpart of nba_context: PlayerGameStat has no team, NHL players
have no current team on record, and trades happen mid-season, so the prop
board's opponent hit rates and D-vs-Pos need the team per player-game. Each
final game's ResultSyncState (provider nhl_api) names its archived
`/gamecenter/{id}/boxscore` payload (src/ingest/result_repair.py), whose
`playerByGameStats.homeTeam/awayTeam` groups give each side's players.
Read incrementally into DerivedCheckpoint `nhl_player_teams`:
{game_id: {player_id: team_id}}. A game whose archive is missing or
unreadable is left out (missing, not guessed).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from src.ingest.nhl_results import ice_seconds
from src.models.facts import Game
from src.models.governance import DerivedCheckpoint, ResultSyncState
from src.models.identity import PlayerExternalId
from src.services.forecast_evidence import digest
from src.services.nba_context import read

NAME = "nhl_player_teams"
PROVIDER = "nhl_api"
VERSION = 1
GROUPS = ("forwards", "defense", "goalies")


def sides(payload: dict) -> dict[str, str]:
    """{NHL player id: "home" | "away"} for players with ice time."""
    out = {}
    for side, label in (("homeTeam", "home"), ("awayTeam", "away")):
        teams = (payload.get("playerByGameStats") or {}).get(side) or {}
        for group in GROUPS:
            for row in teams.get(group) or []:
                if row.get("playerId") and ice_seconds(row.get("toi")):
                    out[str(row["playerId"])] = label
    return out


async def player_teams(db, *, now: datetime | None = None) -> dict[str, dict[str, str]]:
    now = now or datetime.now(timezone.utc)
    row = await db.get(DerivedCheckpoint, NAME)
    cached = dict((row.payload or {}).get("games", {})) if row and (row.payload or {}).get("version") == VERSION else {}
    states = (await db.scalars(select(ResultSyncState).where(ResultSyncState.provider == PROVIDER))).all()
    pending = [s for s in states if str(s.game_id) not in cached]
    if not pending:
        return cached
    players = {e.external_id: str(e.player_id) for e in (await db.scalars(
        select(PlayerExternalId).where(PlayerExternalId.source == PROVIDER))).all()}
    games = {g.id: g for g in (await db.scalars(select(Game).where(Game.id.in_([s.game_id for s in pending])))).all()}
    for state in pending:
        game = games.get(state.game_id)
        try:
            path = json.loads(state.detail or "{}").get("evidence_archive")
        except ValueError:
            path = None
        payload = read(path) if path and game else None
        if payload is None or game.home_team_id is None or game.away_team_id is None:
            continue
        team = {"home": str(game.home_team_id), "away": str(game.away_team_id)}
        seen = {players[p]: team[side] for p, side in sides(payload.get("payload") or {}).items() if p in players}
        if seen:
            cached[str(state.game_id)] = seen
    body = {"version": VERSION, "generated_at": now.isoformat(), "games": cached}
    values = {"name": NAME, "digest": digest(body), "payload": body, "updated_at": now}
    statement = insert(DerivedCheckpoint).values(**values)
    await db.execute(statement.on_conflict_do_update(
        index_elements=["name"], set_={k: getattr(statement.excluded, k) for k in values if k != "name"}))
    await db.commit()
    return cached
