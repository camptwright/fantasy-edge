"""Men's college basketball (research sport "ncaab"): ESPN scoreboard context,
team box scores and closing lines. Payload shapes follow live ESPN responses
checked 2026-12-18 (2010 tournament, 2014 regular season)."""

from __future__ import annotations

from datetime import datetime, timezone

import yaml
from sqlalchemy import func, select

from config.settings import get_settings
from src.ingest import ncaab_box
from src.ingest.espn import _upsert_event
from src.models.facts import Game, TeamGameStat, TeamMarketLine
from src.models.governance import ResultSyncState


class _Run:
    detail = None


def event(event_id="9001", state="post", home=("150", "DUKE", "100", 1), away=("2029", "UAPB", "44", 16),
          note="NCAA Men's Basketball Championship - South Region - 1st Round", neutral=True):
    def side(team, where):
        team_id, abbreviation, score, rank = team
        return {"homeAway": where, "score": score, "curatedRank": {"current": rank},
                "team": {"id": team_id, "abbreviation": abbreviation, "displayName": "ignored for ncaab"}}
    return {"id": event_id, "date": "2026-03-20T16:15Z", "season": {"year": 2026, "type": 3},
            "competitions": [{"neutralSite": neutral, "notes": [{"headline": note}] if note else [],
                              "status": {"type": {"state": state}},
                              "competitors": [side(home, "home"), side(away, "away")]}]}


def summary(home="DUKE", away="UAPB", details="DUKE -24.5", total=131.5, oreb="12"):
    def team(team_id, abbreviation, where, fg):
        stats = [("fieldGoalsMade-fieldGoalsAttempted", fg), ("threePointFieldGoalsMade-threePointFieldGoalsAttempted", "4-19"),
                 ("freeThrowsMade-freeThrowsAttempted", "6-7"), ("totalRebounds", "37"), ("offensiveRebounds", oreb),
                 ("defensiveRebounds", "25"), ("assists", "12"), ("steals", "4"), ("blocks", "0"),
                 ("turnovers", "10"), ("totalTurnovers", "11"), ("fouls", "18")]
        return {"team": {"id": team_id, "abbreviation": abbreviation}, "homeAway": where,
                "statistics": [{"name": n, "displayValue": v} for n, v in stats]}
    header = {"competitions": [{"competitors": [
        {"homeAway": "home", "team": {"abbreviation": home}, "linescores": [{}, {}, {}]},
        {"homeAway": "away", "team": {"abbreviation": away}, "linescores": [{}, {}, {}]}]}]}
    return {"header": header,
            "boxscore": {"teams": [team("150", home, "home", "38-60"), team("2029", away, "away", "17-53")]},
            "pickcenter": [{"details": details, "overUnder": total}]}


def test_alias_file_keys_and_ids_are_strings_and_unique():
    aliases = yaml.safe_load(open("config/team_aliases/ncaab.yaml"))["aliases"]
    assert len(aliases) > 350
    assert all(isinstance(k, str) and isinstance(v["espn_id"], str) for k, v in aliases.items())
    assert len({v["espn_id"] for v in aliases.values()}) == len(aliases)


def test_research_sport_stays_out_of_published_sports():
    settings = get_settings()
    assert "ncaab" in settings.research_sports and "ncaab" in settings.espn_sports
    assert "ncaab" not in settings.supported_sports


def test_team_box_requires_possession_inputs():
    box = ncaab_box.team_box(summary())
    assert box["150"]["fga"] == 60 and box["150"]["oreb"] == 12 and box["150"]["tov"] == 11
    assert box["2029"]["fgm"] == 17 and box["2029"]["fta"] == 7
    assert ncaab_box.team_box(summary(oreb="--")) == {}  # no offensive rebounds, no possessions
    assert ncaab_box.periods(summary()) == 3.0  # two halves and an overtime


def test_closing_line_sign_follows_the_named_favourite():
    assert ncaab_box.closing_line(summary(details="DUKE -24.5")) == {"home_spread": -24.5, "total": 131.5}
    assert ncaab_box.closing_line(summary(details="UAPB -3")) == {"home_spread": 3.0, "total": 131.5}
    assert ncaab_box.closing_line(summary(details="PK", total=None)) == {"home_spread": 0.0}
    assert ncaab_box.closing_line(summary(details="XYZ -3", total=None)) == {}


async def test_scoreboard_event_resolves_by_espn_id_and_keeps_tournament_context(db):
    game = await _upsert_event(db, event(), _Run(), "ncaab")
    await db.commit()
    assert game is not None and game.sport == "ncaab" and game.status == "final"
    assert game.neutral_site is True and game.event_note.endswith("1st Round")
    seeds = dict((await db.execute(select(TeamGameStat.team_id, TeamGameStat.value)
                                   .where(TeamGameStat.game_id == game.id, TeamGameStat.stat_type == "curated_rank"))).all())
    assert seeds == {game.home_team_id: 1.0, game.away_team_id: 16.0}

    # A non-Division-I opponent is parked, not created.
    assert await _upsert_event(db, event(event_id="9002", away=("99999999", "NOPE", "50", 99)), _Run(), "ncaab") is None


async def test_box_sync_writes_stats_and_closing_line_once(db, monkeypatch):
    game = await _upsert_event(db, event(), _Run(), "ncaab")
    await db.commit()
    calls = []

    async def fake_fetch(client, gate, event_id):
        calls.append(event_id)
        return summary()
    monkeypatch.setattr(ncaab_box, "_fetch", fake_fetch)

    now = datetime(2026, 12, 18, tzinfo=timezone.utc)
    result = await ncaab_box.sync_ncaab_box(db, now=now)
    assert result["synced"] == 1 and calls == ["9001"]
    points = dict((await db.execute(select(TeamGameStat.team_id, TeamGameStat.value)
                                    .where(TeamGameStat.game_id == game.id, TeamGameStat.stat_type == "points"))).all())
    assert points == {game.home_team_id: 100.0, game.away_team_id: 44.0}
    home_spread = await db.scalar(select(TeamMarketLine.line).where(
        TeamMarketLine.game_id == game.id, TeamMarketLine.source == "espn_pickcenter",
        TeamMarketLine.market == "spread", TeamMarketLine.side == "home"))
    assert home_spread == -24.5
    state = await db.get(ResultSyncState, (game.id, "espn_ncaab_box"))
    assert state.status == "synced"

    assert (await ncaab_box.sync_ncaab_box(db, now=now)) == {"due": 0}
    assert await db.scalar(select(func.count()).select_from(Game).where(Game.sport == "ncaab")) == 1


async def test_box_failures_back_off_then_give_up(db, monkeypatch):
    game = await _upsert_event(db, event(), _Run(), "ncaab")
    await db.commit()

    async def broken(client, gate, event_id):
        return summary(oreb="--")
    monkeypatch.setattr(ncaab_box, "_fetch", broken)
    now = datetime(2026, 12, 18, tzinfo=timezone.utc)
    for _ in range(ncaab_box.MAX_ATTEMPTS):
        await ncaab_box.sync_ncaab_box(db, now=now)
        state = await db.get(ResultSyncState, (game.id, "espn_ncaab_box"))
        await db.refresh(state)
        now = state.next_attempt_at
    assert state.status == "unavailable" and state.attempts == ncaab_box.MAX_ATTEMPTS


async def test_only_one_box_sync_runs_at_a_time(db):
    from sqlalchemy import text
    from tests.conftest import TEST_DB_URL
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool
    engine = create_async_engine(TEST_DB_URL, poolclass=NullPool)
    try:
        async with engine.connect() as other:
            async with other.begin():
                await other.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('ncaab-box', 0))"))
                assert await ncaab_box.sync_ncaab_box(db) == {"busy": True}
                await db.rollback()
        assert await ncaab_box.sync_ncaab_box(db) == {"due": 0}
    finally:
        await engine.dispose()
