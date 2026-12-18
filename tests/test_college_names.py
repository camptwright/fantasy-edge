"""Book college names -> ESPN-scheduled games (src/ingest/college_names.py)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from src.ingest.college_names import CollegeMatcher, names_match, oriented


@pytest.mark.parametrize("book, espn, expected", [
    ("Alabama", "Alabama Crimson Tide", True),
    ("Alabama", "Alabama State Hornets", True),  # a prefix: the schedule decides
    ("Iowa State", "Iowa Hawkeyes", False),
    ("Florida (#7)", "Florida Gators", True),  # Bovada rankings
    ("Iowa  (#11)", "Iowa Hawkeyes", True),
    ("Mississippi", "Ole Miss Rebels", True),
    ("Miami Florida", "Miami Hurricanes", True),
    ("Miami Florida", "Miami (OH) RedHawks", False),
    ("Miami Ohio", "Miami (OH) RedHawks", True),
    ("Central Florida", "UCF Knights", True),
    ("St. Peter's", "Saint Peter's Peacocks", True),
    ("Cal Irvine", "UC Irvine Anteaters", True),
    ("Le Moyne College", "Le Moyne Dolphins", True),
    ("Hawaii", "Hawai'i Rainbow Warriors", True),
    ("San Jose State", "San José State Spartans", True),
    ("UL Lafayette", "Louisiana Ragin' Cajuns", True),
])
def test_names_match(book, espn, expected):
    assert names_match(book, espn) is expected


def test_oriented_swaps_only_home_and_away():
    rows = [{"market": "spread", "side": "home", "line": -3.5}, {"market": "total", "side": "over", "line": 140.5}]
    assert oriented(rows, False) == rows
    assert [r["side"] for r in oriented(rows, True)] == ["away", "over"]
    assert oriented(rows, True)[0]["line"] == -3.5  # each side keeps its own handicap


async def test_matcher_uses_opponent_and_kickoff_and_flags_swapped_games(db):
    from src.models.facts import Game
    from src.models.identity import Team

    names = ["Alabama Crimson Tide", "Alabama State Hornets", "Auburn Tigers", "Jackson State Tigers",
             "Ole Miss Rebels", "Florida Gators"]
    teams = {n: Team(sport="ncaab", name=n, espn_id=f"cn-{i}", nflverse_abbr=f"CN{i}") for i, n in enumerate(names)}
    db.add_all(teams.values())
    await db.flush()
    t0 = datetime(2027, 1, 9, 18, tzinfo=timezone.utc)

    def game(home, away, when):
        g = Game(sport="ncaab", season=2027, status="scheduled", home_team_id=teams[home].id,
                 away_team_id=teams[away].id, game_time=when)
        db.add(g)
        return g

    bama = game("Alabama Crimson Tide", "Auburn Tigers", t0)
    bama_state = game("Alabama State Hornets", "Jackson State Tigers", t0)
    neutral = game("Ole Miss Rebels", "Florida Gators", t0 + timedelta(hours=3))
    game("Alabama Crimson Tide", "Auburn Tigers", t0 + timedelta(days=30))  # rematch, outside the window
    await db.commit()

    m = await CollegeMatcher.load(db, "ncaab", [t0])
    assert m.match("Alabama", "Auburn", t0 + timedelta(minutes=5)) == (bama, False)
    assert m.match("Alabama State", "Jackson State", t0) == (bama_state, False)
    assert m.match("Florida (#19)", "Mississippi", t0 + timedelta(hours=3)) == (neutral, True)
    assert m.match("Alabama", "Georgia", t0) is None
    assert m.match("Alabama", "Auburn", None) is None
    assert m.unmatched == {"Georgia @ Alabama"}
