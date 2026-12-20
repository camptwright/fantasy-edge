"""Player identity and long-form per-game statistics from nflverse."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.ingest.identity import resolve_team
from src.ingest.nflverse import _nflreadpy, _number, _records
from src.ingest.runs import record_run
from src.models.facts import Game, PlayerGameStat
from src.models.identity import Player, PlayerExternalId
from src.utils.normalize import normalize_stat_type

SOURCE = "nflverse"

# nflverse player stats carry a `season_type` column of REG/POST (verified
# live 2026-08-22 via nflreadpy.load_player_stats([2024]) -
# df["season_type"].unique() returns exactly {"REG", "POST"}), which is
# coarser than games.game_type's REG/WC/DIV/CON/SB. POST maps to any of
# the four playoff round codes.
_POSTSEASON_GAME_TYPES = ("WC", "DIV", "CON", "SB")

# nflverse player-stat columns worth storing. Anything not listed is ignored
# rather than stored blindly; prop markets are the reason a column earns a
# row.
#
# Verified live 2026-08-20 against nflreadpy.load_player_stats([2025]) - the
# brief's first guess used a bare "interceptions" column, but the real frame
# has no such column. Passing interceptions are `passing_interceptions`; the
# rest of the brief's names (completions, attempts, passing_yards,
# passing_tds, carries, rushing_yards, rushing_tds, receptions, targets,
# receiving_yards, receiving_tds) matched exactly.
STAT_COLUMNS = [
    "completions",
    "attempts",
    "passing_yards",
    "passing_tds",
    "passing_interceptions",
    "carries",
    "rushing_yards",
    "rushing_tds",
    "receptions",
    "targets",
    "receiving_yards",
    "receiving_tds",
]


async def ingest_players(db: AsyncSession, *, records=None) -> int:
    if records is None:
        records = _records(_nflreadpy().load_players())
    async with record_run(db, f"{SOURCE}:players") as run:
        known = set((await db.scalars(select(Player.gsis_id).where(Player.gsis_id.is_not(None)))).all())
        for record in records:
            gsis_id = record.get("gsis_id")
            if not gsis_id or gsis_id in known:
                continue
            known.add(gsis_id)
            player = Player(
                gsis_id=gsis_id,
                full_name=record.get("display_name") or record.get("full_name") or "",
                position=record.get("position"),
            )
            db.add(player)
            await db.flush()
            db.add(
                PlayerExternalId(player_id=player.id, source=SOURCE, external_id=gsis_id)
            )
            run.rows_written += 1
        run.rows_written += await link_espn_ids(db, records)
        await db.commit()
        return run.rows_written


# ESPN ids nflverse does not publish, each checked by hand against ESPN's athlete page.
ESPN_ID_OVERRIDES = {"00-0041376": "4691889"}  # Gregory Desrosiers (Greg Desrosiers Jr.), LAC RB, 2026-12-20


async def link_espn_ids(db: AsyncSession, records: list[dict[str, Any]]) -> int:
    """Add nflverse's published GSIS-to-ESPN links; never name-match.

    ESPN sometimes gives one player a second id (Chris Manhertz: 4071345 and
    2531358), so a new id is added next to the old one, never replacing it.
    """
    espn_of, gsis_of = defaultdict(set), defaultdict(set)
    for record in records:
        gsis_id, espn_id = record.get("gsis_id"), str(record.get("espn_id") or "")
        espn_id = espn_id if espn_id.isdigit() else ESPN_ID_OVERRIDES.get(gsis_id, "")
        if gsis_id and espn_id:
            espn_of[gsis_id].add(espn_id)
            gsis_of[espn_id].add(gsis_id)
    players = dict((await db.execute(select(Player.gsis_id, Player.id).where(
        Player.sport == "nfl", Player.gsis_id.is_not(None)))).all())
    known = set((await db.scalars(select(PlayerExternalId.external_id).where(
        PlayerExternalId.source == "espn_nfl"))).all())
    written = 0
    for gsis_id, ids in espn_of.items():
        espn_id = next(iter(ids))
        if len(ids) == 1 and len(gsis_of[espn_id]) == 1 and gsis_id in players and espn_id not in known:
            db.add(PlayerExternalId(player_id=players[gsis_id], source="espn_nfl", external_id=espn_id))
            written += 1
    await db.flush()
    return written


async def ingest_player_stats(db: AsyncSession, seasons: list[int], *, records=None) -> int:
    if records is None:
        nfl = _nflreadpy()
        records = _records(nfl.load_player_stats(seasons))

    async with record_run(db, f"{SOURCE}:player_stats") as run:
        for record in records:
            gsis_id = record.get("player_id")
            if not gsis_id:
                continue
            player = await db.scalar(select(Player).where(Player.gsis_id == gsis_id))
            if player is None:
                continue

            game = await _game_for(db, record)
            if game is None:
                continue

            for column in STAT_COLUMNS:
                value = _number(record.get(column))
                if value is None:
                    continue
                result = await db.execute(
                    insert(PlayerGameStat)
                    .values(
                        player_id=player.id,
                        game_id=game.id,
                        stat_type=normalize_stat_type(column),
                        value=value,
                    )
                    .on_conflict_do_nothing(
                        index_elements=["player_id", "game_id", "stat_type"]
                    )
                )
                run.rows_written += result.rowcount
        await db.commit()
        return run.rows_written


async def _game_for(db: AsyncSession, record: dict[str, Any]) -> Game | None:
    """Resolve a player-stat row to its game.

    nflverse player stats carry season, week, and the player's team - not a
    game_id. Season and week alone match roughly sixteen games, so the team
    is REQUIRED to disambiguate; without it every player's statistics would
    attach to an arbitrary game that week.

    The team column is `recent_team` in nflreadr's published dictionary;
    the live nflverse release ingested here (verified 2026-08-20) actually
    exposes it as `team`. Both are accepted rather than guessing which this
    version emits.

    Also filtered on `game_type`/postseason-vs-regular: ESPN's sync now
    writes Game rows with its own game_type (see src/ingest/espn.py's
    _game_type_and_week()), and resolve_game()'s team-pair + kickoff-window
    matching is a best-effort convergence, not a guarantee - if it ever
    misses, season+week+team alone could match more than one row (e.g. an
    unreconciled ESPN row sharing this team/week/season). This filter is
    what stops db.scalar() from picking one of them arbitrarily even in
    that case, matching this function's own docstring promise that this
    lookup is what stands between correct and arbitrary stat attribution.
    """
    season, week = record.get("season"), record.get("week")
    abbr = record.get("recent_team") or record.get("team")
    if season is None or week is None or not abbr:
        return None

    try:
        team = await resolve_team(db, str(abbr))
    except LookupError:
        # An abbreviation not present in config/team_aliases/nfl.yaml. Park
        # the record rather than crashing the whole ingestion run - the same
        # policy resolve_player() applies to unrecognised identifiers.
        return None

    query = select(Game).where(
        Game.season == int(season),
        Game.week == int(week),
        or_(Game.home_team_id == team.id, Game.away_team_id == team.id),
    )
    season_type = record.get("season_type")
    if season_type == "REG":
        query = query.where(Game.game_type == "REG")
    elif season_type == "POST":
        query = query.where(Game.game_type.in_(_POSTSEASON_GAME_TYPES))
    return await db.scalar(query)
