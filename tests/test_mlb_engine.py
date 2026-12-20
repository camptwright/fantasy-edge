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


def _varied_game(day: str, pk: int, pa: int, hits: int) -> dict:
    """Both sides' nine batters take `pa` PA with `hits` singles each; the starter faces 27."""
    def side(team: int) -> dict:
        batters = {f"{team}-{i}": {"order": 100 * i, "pa": pa, "ab": pa, "h": hits, "d": 0, "t": 0, "hr": 0, "bb": 0,
                                   "ibb": 0, "hbp": 0, "so": 1, "sf": 0, "sh": 0} for i in range(1, 10)}
        pitchers = {f"{team}-sp": {"seq": 0, "bf": 27, "outs": 18, "so": 6, "bb": 0, "hbp": 0, "h": 7, "hr": 0,
                                   "er": 2, "pitches": 95}}
        return {"team": team, "runs": hits, "starter": f"{team}-sp", "batters": batters, "pitchers": pitchers}
    return {"pk": pk, "date": day, "time": day + "T23:00:00Z", "season": 2025, "type": "R", "venue": 1,
            "home": side(1), "away": side(2)}


def test_tilt_hits_the_target_mean():
    w = np.array([0.2, 0.3, 0.3, 0.2])
    x = np.array([30.0, 36.0, 40.0, 46.0])
    v = me.tilt(w, x, 40.0)
    assert (v * x).sum() == pytest.approx(40.0, abs=1e-6) and v.sum() == pytest.approx(1.0)


def test_environment_mixture_keeps_the_mean_and_widens_the_spread():
    """Quiet games (3 PA, 0 hits) and busy ones (5 PA, 2 hits): hitless games come with fewer PAs."""
    state = me.State()
    for i in range(600):
        quiet = i % 2 == 0
        state.add(_varied_game("2025-06-01", i, 3 if quiet else 5, 0 if quiet else 2))
    flat = me.State(me.Params(environment=False))
    flat.__dict__.update({k: v for k, v in state.__dict__.items() if k != "params"})
    mixed = me.forecast_batter(state, "1-1", 1, True, None, 1, 2025)
    plain = me.forecast_batter(flat, "1-1", 1, True, None, 1, 2025)
    k = np.arange(17)
    assert (mixed.hits * k).sum() == pytest.approx((plain.hits * k).sum(), rel=0.02)
    assert mixed.hits[0] > plain.hits[0] + 0.05  # independence understates hitless games
    assert mixed.hits[0] == pytest.approx(0.5, abs=0.06)  # half the games were hitless


def test_workload_uses_the_same_stretch_of_last_season_early_on():
    state = me.State()
    state.season_starts[2024] = [15] * 300 + [25] * 4000
    assert state.workload(2025) == pytest.approx(15)
    state.season_starts[2025] = [17] * 150
    assert state.workload(2025) == pytest.approx(16)
    state.season_starts[2025] += [23] * 600
    assert state.workload(2025) == pytest.approx(23)


def test_starts_are_rescaled_to_todays_workload_and_openers_start_short():
    state = me.State()
    state.season_starts[2025] = [22] * 500
    state.starts["ace"] = [(26, 22.0)] * 12  # 26 BF when the league averaged 22
    state.season_starts[2025] = [18] * 500  # now everyone is on a pitch limit
    assert state.starter_bf("ace", 2025) == pytest.approx((12 * 26 * 18 / 22 + 6 * 18) / 18)
    state.apps["opener"].extend([False] * 9 + [True])
    assert state.starter_bf("opener", 2025) < 10


def test_past_seasons_are_rescaled_to_this_seasons_league():
    state = me.State()
    state.league[2024] = np.array([2500, 900, 1400, 450, 40, 300, 4410.0])  # 25% strikeouts
    state.league[2025] = np.array([2000, 900, 1400, 450, 40, 300, 4910.0])  # 20%
    state.bat[("b", 2024)] = np.array([150, 50, 80, 30, 2, 20, 268.0])
    assert state._weighted(state.bat, "b", 2025, 7)[me.SO] == pytest.approx(0.6 * 150 * 0.8)


def _platoon_state(prior: float | None = None) -> me.State:
    """League: lefty bats strike out 30% vs lefties, 20% vs righties; righty bats 20% vs both. Hands 50/50."""
    state = me.State(me.Params(platoon_prior=prior), {"lb": ["L", "R"], "rb": ["R", "R"], "lp": ["R", "L"], "rp": ["R", "R"]})
    for t, h, k in (("L", "L", 0.3), ("L", "R", 0.2), ("R", "L", 0.2), ("R", "R", 0.2), ("S", "L", 0.2), ("S", "R", 0.2)):
        state.cell[(t, h)] = 10000 * np.array([k, 0.1, 0.15, 0.04, 0.005, 0.03, 0.675 - k])
        state.pen_hands[(t, h)] = 100
    return state


def test_platoon_matchup_of_typical_players_is_the_cell_rate():
    state = _platoon_state()
    pooled = sum(state.cell.values())
    league = pooled / pooled.sum()
    batter = (state.cell[("L", "L")] + state.cell[("L", "R")]) / 20000  # what a typical lefty bat shows overall
    pitcher = sum(state.cell[(t, "L")] for t in "LRS") / 30000  # what a typical lefty pitcher allows overall
    q = me.matchup(batter, pitcher, league, state.platoon("lb", "lp"))
    assert q == pytest.approx(state.cell[("L", "L")] / 10000, rel=1e-6)
    assert state.platoon("lb", None) == pytest.approx(np.ones(7))  # 50/50 bullpen = his usual mix
    assert state.platoon("unknown", "lp") == pytest.approx(np.ones(7))


def test_own_split_moves_the_matchup_only_as_far_as_the_evidence():
    def k(prior, n):
        state = _platoon_state(prior)
        state.bat_split[("lb", "L")] = n * np.array([0.5, 0.1, 0.1, 0.02, 0, 0.02, 0.26])  # far worse vs lefties
        state.bat_split[("lb", "R")] = n * np.array([0.2, 0.1, 0.15, 0.04, 0.005, 0.03, 0.475])
        return state.platoon("lb", "lp")[me.SO]
    assert k(None, 500) < k(1500, 100) < k(1500, 500) < k(500, 500)


def test_plays_keeps_plate_appearances_only():
    from src.services.mlb_dataset import plays
    m = {"batter": {"id": 1}, "pitcher": {"id": 2}, "batSide": {"code": "L"}, "pitchHand": {"code": "R"}}
    pbp = {"allPlays": [{"result": {"eventType": e}, "matchup": m} for e in ("walk", "caught_stealing_2b", "home_run")]}
    assert plays(pbp) == [["1", "2", "L", "R", me.BB], ["1", "2", "L", "R", me.HR]]


def test_platoon_changes_strikeouts_only():
    state = _platoon_state()
    state.league[2025] = sum(state.cell.values())
    on = me.forecast_batter(state, "lb", 1, True, "lp", 1, 2025)
    state.params = me.Params(platoon=False)
    off = me.forecast_batter(state, "lb", 1, True, "lp", 1, 2025)
    assert on.strikeouts[0] < off.strikeouts[0]  # lefty bat vs lefty: more strikeouts
    for stat in ("hits", "total_bases", "home_runs", "walks"):
        assert getattr(on, stat) == pytest.approx(getattr(off, stat))
