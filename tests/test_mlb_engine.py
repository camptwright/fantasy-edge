"""MLB v0 engine (src/services/mlb_engine.py) and research dataset compaction."""

from __future__ import annotations

import numpy as np
import pytest

from src.services import mlb_engine as me
from src.services.mlb_dataset import compact


def test_stat_dist_is_a_binomial_mixture_over_plate_appearances():
    q = np.array([0, 0, 0.3, 0, 0, 0, 0.7])  # 30% single, else out
    pa = np.zeros(me.MAX_PA + 1)
    pa[2], pa[3] = 0.5, 0.5
    d = me.stat_dist([q] * me.MAX_PA, me.HIT, pa)
    two = [0.49, 0.42, 0.09, 0]
    three = [0.343, 0.441, 0.189, 0.027]
    assert d[:4] == pytest.approx([(a + b) / 2 for a, b in zip(two, three)])
    assert d.sum() == pytest.approx(1.0)
    tb = me.stat_dist([np.array([0, 0, 0, 0, 0, 0.5, 0.5])] * me.MAX_PA, me.BASES, pa)
    assert tb[4] == pytest.approx(0.5 * 0.5 + 0.5 * 0.375) and tb[8] == pytest.approx(0.5 * 0.25 + 0.5 * 0.375)


def test_matchup_of_league_average_players_is_the_league_rate():
    league = np.array([0.22, 0.09, 0.14, 0.045, 0.004, 0.03, 0.471])
    assert me.matchup(league, league, league, np.ones(7)) == pytest.approx(league)
    strikeout_pitcher = league * np.array([1.5, 1, 1, 1, 1, 1, 1])
    assert me.matchup(league, strikeout_pitcher / strikeout_pitcher.sum(), league, np.ones(7))[me.SO] > league[me.SO]


def _game(day: str, pk: int, k_rate: float) -> dict:
    """Nine identical batters per side; each takes 4 PA: k_rate share strikeouts, rest singles/outs."""
    def side(team: int) -> dict:
        so = int(round(4 * k_rate))
        batters = {f"{team}-{i}": {"order": 100 * i, "pa": 4, "ab": 4, "h": 1, "d": 0, "t": 0, "hr": 0, "bb": 0,
                                   "ibb": 0, "hbp": 0, "so": so, "sf": 0, "sh": 0} for i in range(1, 10)}
        pitchers = {f"{team}-sp": {"seq": 0, "bf": 27, "outs": 18, "so": 9 * so * 27 // 36, "bb": 0, "hbp": 0,
                                   "h": 7, "hr": 0, "er": 2, "pitches": 95}}
        return {"team": team, "runs": 3, "starter": f"{team}-sp", "batters": batters, "pitchers": pitchers}
    return {"pk": pk, "date": day, "time": day + "T23:00:00Z", "season": 2025, "type": "R", "venue": 1,
            "home": side(1), "away": side(2)}


def test_state_forecasts_reflect_history_and_are_proper_distributions():
    state = me.State()
    for i in range(40):
        state.add(_game(f"2025-05-{i % 28 + 1:02d}", i, 0.5))
    fc = me.forecast_batter(state, "1-1", 1, True, "2-sp", 1, 2025)
    for dist in (fc.hits, fc.total_bases, fc.home_runs, fc.strikeouts):
        assert dist.sum() == pytest.approx(1.0)
    assert me.BatterForecast.over(fc.hits, 0.5) == pytest.approx(1 - fc.hits[0])
    k = me.forecast_starter_k(state, "2-sp", [f"1-{i}" for i in range(1, 10)], 1, 2025)
    assert k.sum() == pytest.approx(1.0)
    mean_k = (k * np.arange(len(k))).sum()
    assert 8 < mean_k < 16  # ~27 BF at a ~50% strikeout rate, shrunk toward the league
    assert state.pa_dist(1, True)[4] == pytest.approx(1.0)


def test_compact_keeps_slots_starter_and_counts():
    box = {"teams": {s: {"team": {"id": t}, "batters": [10, 11], "pitchers": [20, 21],
                         "players": {"ID10": {"battingOrder": "100", "stats": {"batting": {"plateAppearances": 4, "hits": 2, "homeRuns": 1}}},
                                     "ID11": {"battingOrder": "101", "stats": {"batting": {"plateAppearances": 0}}},
                                     "ID20": {"stats": {"pitching": {"battersFaced": 25, "strikeOuts": 7}}},
                                     "ID21": {"stats": {"pitching": {"battersFaced": 6}}}}}
                     for s, t in (("home", 1), ("away", 2))}}
    game = {"gamePk": 5, "officialDate": "2025-04-01", "gameDate": "2025-04-01T23:05:00Z", "season": "2025",
            "gameType": "R", "venue": {"id": 9}, "teams": {"home": {"score": 4}, "away": {"score": 2}}}
    c = compact(box, game)
    assert c["season"] == 2025 and c["venue"] == 9 and c["home"]["runs"] == 4
    assert c["home"]["starter"] == "20" and c["home"]["pitchers"]["20"]["so"] == 7 and c["home"]["pitchers"]["21"]["seq"] == 1
    assert list(c["home"]["batters"]) == ["10"]  # no plate appearance, no row
    assert c["home"]["batters"]["10"]["order"] == 100 and c["home"]["batters"]["10"]["hr"] == 1
