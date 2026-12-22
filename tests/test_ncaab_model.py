"""NCAAB efficiency ratings and bracket math (src/services/ncaab_ratings.py, ncaab_bracket.py)."""

from __future__ import annotations

import itertools
import math
from datetime import date, timedelta

import numpy as np
import pytest

from src.services import ncaab_bracket as nb, ncaab_pool
from src.utils.odds_math import remove_vig_two_way
from src.services.ncaab_ratings import GameRow, Params, Ratings, TeamRating, fit, possessions

# (off, def, tempo); off and def each average 100, tempo averages MEAN_T
TRUE = {"A": (110.0, 92.0, 72.0), "B": (104.0, 98.0, 66.0), "C": (98.0, 104.0, 70.0), "D": (88.0, 106.0, 64.0)}
MEAN_T = 68.0
HOME = 2.0  # per-100 boost for the home offense


def synthetic_season(neutral: bool) -> list[GameRow]:
    """Noise-free double round robin generated from TRUE ratings."""
    rows, day = [], date(2026, 11, 10)
    for i, (h, a) in enumerate(itertools.permutations(TRUE, 2)):
        (ho, hd, ht), (ao, ad, at) = TRUE[h], TRUE[a]
        poss = ht + at - MEAN_T
        venue = 0.0 if neutral else HOME
        hp = (ho + ad - 100 + venue) * poss / 100
        ap = (ao + hd - 100 - venue) * poss / 100
        rows.append(GameRow(f"g{i}", 2027, day + timedelta(days=i), h, a, hp, ap, neutral, poss))
    return rows


def test_possessions_formula():
    assert possessions(60, 10, 12, 20) == pytest.approx(60 - 10 + 12 + 0.475 * 20)


def test_fit_recovers_ratings_and_home_edge():
    rows = synthetic_season(neutral=False)
    r = fit(rows, date(2027, 3, 1), Params(prior_games=1e-4))
    assert r.home_edge == pytest.approx(HOME, abs=1e-2)
    for team, (o, d, t) in TRUE.items():
        assert r.team(team).net == pytest.approx(o - d, abs=0.05)
        assert r.team(team).tempo == pytest.approx(t, abs=0.05)
    margin, _, poss = r.predict("A", "D", neutral=True)
    assert poss == pytest.approx(72 + 64 - MEAN_T, abs=0.05)
    assert margin == pytest.approx(36 * poss / 100, abs=0.1)
    assert [t for t, _ in r.ranked()] == ["A", "B", "C", "D"]


def test_fit_ignores_games_on_or_after_as_of():
    rows = synthetic_season(neutral=True)
    assert fit(rows, rows[1].day, Params(prior_games=1e-4)).teams.keys() == {rows[0].home, rows[0].away}


def test_prior_carries_a_regressed_rating_for_teams_without_games():
    prior = Ratings(date(2026, 4, 10), 100.0, 3.0, 68.0, {"X": TeamRating(120.0, 90.0, 74.0, 30)})
    r = fit([], date(2026, 11, 1), Params(carryover=0.5), prior)
    assert r.team("X").off == pytest.approx(110.0)
    assert r.team("X").dfn == pytest.approx(95.0)
    assert r.team("X").tempo == pytest.approx(71.0)
    assert r.home_edge == 3.0


def test_imputes_possessions_when_the_box_score_is_missing():
    rows = synthetic_season(neutral=True)
    rows[0] = GameRow(**{**rows[0].__dict__, "poss": None})
    r = fit(rows, date(2027, 3, 1), Params(prior_games=1e-4))
    assert r.team("A").net == pytest.approx(TRUE["A"][0] - TRUE["A"][1], abs=0.5)


def test_win_prob_is_symmetric_on_a_neutral_floor():
    r = fit(synthetic_season(neutral=True), date(2027, 3, 1), Params(prior_games=1e-4))
    assert r.win_prob("A", "B") + r.win_prob("B", "A") == pytest.approx(1.0)
    assert r.win_prob("A", "B") > 0.5


# ------------------------------------------------------------------ bracket

def field(first_four: bool = False) -> nb.Bracket:
    regions = []
    for reg in "WXYZ":
        teams = {f"{reg}{s}": s for s in range(1, 17)}
        if first_four and reg == "W":
            teams["W16b"] = 16
        regions.append((reg, teams))
    return nb.build(regions)


def chalk(bracket):
    return lambda a, b: 1.0 if bracket.seeds[a] < bracket.seeds[b] else 0.0 if bracket.seeds[a] > bracket.seeds[b] else 0.5


def test_build_orders_slots_and_shares_first_four_slot():
    b = field(first_four=True)
    assert b.slots[0] == ("W1",)
    assert b.slots[1] == ("W16", "W16b")
    assert b.slots[15] == ("W15",)
    with pytest.raises(ValueError):
        nb.build([("W", {"a": 1})] * 4)


def test_advancement_probabilities_are_consistent():
    b = field(first_four=True)
    probs = nb.advancement(b, lambda a, x: 0.5 + 0.02 * (b.seeds[x] - b.seeds[a]))
    for r in range(1, 7):
        assert sum(p[r] for p in probs.values()) == pytest.approx(64 / 2**r)
    assert probs["W16"][0] + probs["W16b"][0] == pytest.approx(1.0)
    for p in probs.values():
        assert all(p[r] >= p[r + 1] - 1e-12 for r in range(6))


def test_best_bracket_under_certainty_is_chalk_and_max_score():
    b = field()
    probs = nb.advancement(b, lambda a, x: 1.0 if (b.seeds[a], a) < (b.seeds[x], x) else 0.0)
    picks, expected = nb.best_bracket(b, probs)
    assert expected == pytest.approx(1920)
    assert picks[(6, 0)] == "W1"
    assert picks[(4, 1)] == "X1"
    assert picks[(1, 1)] == "W8"


def test_best_bracket_follows_a_favoured_lower_seed():
    b = field()
    base = chalk(b)

    def p(a, x):
        if a == "Z2" and b.seeds[x] <= 2:
            return 0.55
        if x == "Z2" and b.seeds[a] <= 2:
            return 0.45
        return base(a, x)

    picks, _ = nb.best_bracket(b, nb.advancement(b, p))
    assert picks[(4, 3)] == "Z2"  # Z2 beats Z1 55% of the time, so it is the Z region pick


def test_actual_winners_infers_missing_games_and_scores():
    b = field(first_four=True)
    results = [("W16b", "W16"), ("W1", "W16b"), ("W1", "W8")]  # the W8-W9 game is missing
    actual = nb.actual_winners(b, results)
    assert actual[(1, 0)] == "W1"
    assert actual[(2, 0)] == "W1"
    assert actual[(1, 1)] == "W8"  # W8 reached round 2, so it won its first-round node
    pts, correct = nb.score({(1, 0): "W1", (1, 1): "W9", (2, 0): "W1"}, actual)
    assert (pts, correct) == (30, [1, 1, 0, 0, 0, 0])


def test_best_bracket_can_force_a_champion():
    b = field()
    probs = nb.advancement(b, lambda a, x: 0.5 + 0.03 * (b.seeds[x] - b.seeds[a]))
    picks, _ = nb.best_bracket(b, probs, champion="Y3")
    assert picks[(6, 0)] == "Y3"
    assert picks[(5, 1)] == "Y3" and picks[(1, 21)] == "Y3"  # Y3 is picked through every round
    assert len({k for k in picks}) == 63


# --------------------------------------------------------------------- pool

def seed_prob(b, slope=0.2):
    return lambda a, x: 1 / (1 + math.exp(-slope * (b.seeds[x] - b.seeds[a])))


def test_first_place_share_handles_ties():
    assert ncaab_pool.first_place_share(np.array(0.5), np.array(0.0), 3) == pytest.approx(0.125)
    assert ncaab_pool.first_place_share(np.array(0.0), np.array(1.0), 4) == pytest.approx(0.2)  # five-way tie
    # 1 opponent: win when below (0.3), half the time when tied (0.2)
    assert ncaab_pool.first_place_share(np.array(0.3), np.array(0.2), 1) == pytest.approx(0.4)


def test_public_strengths_reproduce_pick_rates():
    b = field()
    q = np.array([v[1:] for v in nb.advancement(b, seed_prob(b, 0.35)).values()])
    w = ncaab_pool.public_strengths(q)
    assert np.abs(ncaab_pool.pick_marginals(w) - q).max() < 1e-4


def test_pool_public_entry_wins_its_fair_share_and_optimiser_beats_it():
    b = field(first_four=True)
    public = {t: v[1:] for t, v in nb.advancement(b, seed_prob(b, 0.3)).items()}
    # The crowd is the model: a public entry should win 1 / (n + 1).
    same = ncaab_pool.Pool(b, seed_prob(b, 0.3), public, sims=3000, opponents=3000, seed=1)
    rng = np.random.default_rng(2)
    fresh = ncaab_pool._play(300, lambda a, x, r: same.w[a, r - 1] / (same.w[a, r - 1] + same.w[x, r - 1]), rng)
    assert np.mean([same.win_prob(f, 10) for f in fresh]) == pytest.approx(1 / 11, abs=0.01)
    # The model knows the favourites are weaker than the crowd thinks. Chalk then shares its picks with
    # the crowd and wins less than a fair share; the optimised entry goes against the crowd and wins more.
    pool = ncaab_pool.Pool(b, seed_prob(b, 0.1), public, sims=3000, opponents=3000, seed=1)
    best, chalk, entries = pool.optimise(50)
    assert chalk.label == "max expected points"
    assert best.win_prob > 1 / 51 > chalk.win_prob
    assert best.expected_points < chalk.expected_points
    assert entries[0] is best and len(entries) > 3
    assert pool.labels[1] == "W16/W16b"


def test_pool_realised_share_of_a_perfect_bracket_is_one():
    b = field()
    pool = ncaab_pool.Pool(b, seed_prob(b), {t: v[1:] for t, v in nb.advancement(b, seed_prob(b)).items()},
                           sims=500, opponents=500, seed=3)
    actual = pool.outcomes[0]
    assert pool.realised_share(actual, actual, 100) == pytest.approx(1.0, abs=1e-3)
    results = []  # the same tournament as (winner, loser) pairs, through actual_slots
    teams = [s[0] for s in b.slots]
    for n, r in enumerate(ncaab_pool.NODE_ROUND.tolist()):
        k = n - ncaab_pool.OFFSETS[r - 1]
        w = int(actual[n])
        lo, hi = k * 2**r, (k + 1) * 2**r
        mid = (lo + hi) // 2
        other = actual[ncaab_pool.OFFSETS[r - 2] + 2 * k + (1 if w < mid else 0)] if r > 1 else (w ^ 1)
        results.append((teams[w], teams[int(other)]))
    assert (pool.actual_slots(nb.actual_winners(b, results)) == actual).all()


def challenge_payloads(tbd: bool = False) -> list[dict]:
    def outcome(cid, region, seed, pct):
        maps = [] if cid is None else [{"type": "COMPETITOR_ID", "value": cid}]
        return {"name": f"T{cid}", "regionId": region, "regionSeed": seed, "mappings": maps,
                "choiceCounters": [{"scoringFormatId": 5, "percentage": pct}]}
    props = []
    for region in (1, 2, 3, 4):
        for i in range(0, 16, 2):
            s1, s2 = nb.REGION_SEED_ORDER[i], nb.REGION_SEED_ORDER[i + 1]
            c1, c2 = f"{region}{s1:02d}", f"{region}{s2:02d}"
            if tbd and region == 4 and s2 == 16:
                c2 = None
            props.append({"scoringPeriodId": 1, "possibleOutcomes": [outcome(c1, region, s1, 0.9), outcome(c2, region, s2, 0.1)]})
    final = {"scoringPeriodId": 6, "possibleOutcomes": [outcome("101", 1, 1, 0.6), outcome("201", 2, 1, 0.4)]}
    pages = [{"settings": {"regionNames": {"1": "SOUTH", "2": "WEST", "3": "EAST", "4": "MIDWEST"}}, "propositions": props}]
    return pages + [{"propositions": []} for _ in range(4)] + [{"propositions": [final]}]


def test_parse_challenge_reads_regions_seeds_and_rates():
    ch = ncaab_pool.parse_challenge(challenge_payloads())
    assert [r for r, _ in ch.regions] == ["South", "West", "East", "Midwest"]
    assert ch.regions[0][1]["101"] == 1 and ch.regions[3][1]["416"] == 16
    assert ch.rates["101"][0] == pytest.approx(0.9) and ch.rates["101"][5] == pytest.approx(0.6)
    assert nb.build(ch.regions).slots[0] == ("101",)
    with pytest.raises(ValueError, match="First Four"):
        ncaab_pool.parse_challenge(challenge_payloads(tbd=True))


# ------------------------------------------------------- live forecasts (DB)

async def test_capture_freezes_todays_forecasts_once_and_review_grades_them(db, monkeypatch, tmp_path):
    import json
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from sqlalchemy import func, select

    from src.models.facts import Game, TeamMarketLine
    from src.models.governance import ModelPrediction
    from src.models.identity import Team
    from src.services import ncaab_forecasts

    monkeypatch.setattr(ncaab_forecasts, "get_settings", lambda: SimpleNamespace(raw_archive_dir=str(tmp_path)))
    a, b, c = (Team(sport="ncaab", name=f"Fixture {x}", espn_id=f"fx-{x}", nflverse_abbr=f"FX{x}") for x in "ABC")
    db.add_all([a, b, c])
    await db.flush()

    def game(home, away, when, status="final", hs=None, as_=None):
        g = Game(sport="ncaab", season=2027, status=status, home_team_id=home.id, away_team_id=away.id,
                 game_time=when, home_score=hs, away_score=as_)
        db.add(g)
        return g

    for day, (h, aw, hs, as_) in enumerate([(a, b, 80, 60), (a, c, 75, 60), (b, c, 70, 67)], start=1):
        game(h, aw, datetime(2026, 12, day, 23, tzinfo=timezone.utc), hs=hs, as_=as_)
    now = datetime(2026, 12, 10, 15, tzinfo=timezone.utc)  # 10:00 ET
    today = game(a, c, datetime(2026, 12, 10, 23, tzinfo=timezone.utc), status="scheduled")
    game(b, c, datetime(2026, 12, 11, 23, tzinfo=timezone.utc), status="scheduled")  # tomorrow: not yet
    game(b, a, datetime(2026, 12, 10, 14, tzinfo=timezone.utc), status="scheduled")  # already tipped
    await db.commit()

    assert await ncaab_forecasts.capture(db, now) == {"games": 1, "captured": 1, "as_of": "2026-12-10"}
    assert (await ncaab_forecasts.capture(db, now))["captured"] == 0
    preds = (await db.scalars(select(ModelPrediction).where(ModelPrediction.artifact_version == ncaab_forecasts.VERSION))).all()
    assert len(preds) == 1 and preds[0].game_id == today.id and preds[0].probability > 0.5
    assert preds[0].evidence["as_of"] == "2026-12-10"
    table = json.loads((tmp_path / "ncaab-ratings" / "latest.json").read_text())
    assert table["teams"][0]["team"] == "Fixture A"

    today.status, today.home_score, today.away_score = "final", 70, 61
    db.add(TeamMarketLine(game_id=today.id, market="spread", side="home", line=-9.5, price_american=None,
                          source="espn_pickcenter", line_type="closing"))
    await db.commit()
    entry = await ncaab_forecasts.review(db)
    assert entry["n"] == 1 and entry["clusters"] == 1 and entry["verdict"] == "insufficient_data"
    assert entry["candidate_log_loss"] > 0 and entry["benchmark_log_loss"] > 0

    assert (await ncaab_forecasts.review_pinnacle(db))["n"] == 0  # no Pinnacle price yet
    tip = today.game_time
    for side, price, when in [("home", -400, tip - timedelta(hours=1)), ("away", 320, tip - timedelta(hours=1)),
                              ("home", -10000, tip + timedelta(minutes=30))]:  # in-game: ignored
        db.add(TeamMarketLine(game_id=today.id, market="moneyline", side=side, line=None, price_american=price,
                              source="pinnacle", line_type="live", observed_at=when))
    await db.commit()
    pin = await ncaab_forecasts.review_pinnacle(db)
    assert pin["id"] == "ncaab_game_model_pinnacle" and pin["n"] == 1 and pin["benchmark_from_spread"] == 0
    fair_home = remove_vig_two_way(-400, 320)[0]
    assert pin["benchmark_log_loss"] == pytest.approx(-math.log(fair_home), abs=1e-4)
    assert await db.scalar(select(func.count()).select_from(ModelPrediction)) == 1

    shown = await ncaab_forecasts.board(db, now)
    assert [(g["home"], g["away"], g["home_score"]) for g in shown["games"]] == [("Fixture A", "Fixture C", 70)]
    assert shown["games"][0]["pinnacle_home"] == pytest.approx(fair_home, abs=1e-4)
    assert shown["ratings"]["top"][0]["team"] == "Fixture A" and len(shown["record"]) == 2


def test_pinnacle_probability_prefers_the_moneyline():
    from src.services.ncaab_forecasts import MARKET_SIGMA, pinnacle_probability
    from src.utils.odds_math import normal_cdf

    assert pinnacle_probability(-150, 130, -3.5) == pytest.approx(remove_vig_two_way(-150, 130)[0])
    assert pinnacle_probability(None, 130, -3.5) == pytest.approx(normal_cdf(3.5 / MARKET_SIGMA))
    assert pinnacle_probability(None, None, None) is None


def test_shrink_blends_model_and_seed_log_odds():
    seeds = {"a": 1, "b": 16, "c": 8, "d": 9}
    model = lambda x, y: 0.9  # noqa: E731
    assert ncaab_pool.shrink(model, seeds, trust=1.0)("a", "b") == pytest.approx(0.9)
    assert ncaab_pool.shrink(model, seeds, trust=0.0, beta=0.2)("a", "b") == pytest.approx(1 / (1 + math.exp(-3.0)))
    assert 0.5 < ncaab_pool.shrink(model, seeds, trust=0.5)("c", "d") < 0.9
