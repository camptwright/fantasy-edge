"""Promotion review: candidates are judged against what they would replace."""
import json

from src.services import promotion_review as pr


def rows(candidate_error, benchmark_error, weeks=8, per_week=20):
    return [{"week": w, "actual": 10.0, "candidate": 10.0 + candidate_error + (i % 3) * 0.1,
             "benchmark": 10.0 + benchmark_error + (i % 2) * 0.1}
            for w in range(weeks) for i in range(per_week)]


def test_verdicts_follow_the_interval_and_sample_size():
    assert pr.compare(rows(1.0, 2.0), "candidate", "benchmark")["verdict"] == pr.PROMOTION_CANDIDATE
    assert pr.compare(rows(2.0, 1.0), "candidate", "benchmark")["verdict"] == pr.WORSE
    assert pr.compare(rows(1.0, 2.0, weeks=3), "candidate", "benchmark")["verdict"] == pr.INSUFFICIENT
    assert pr.verdict([-0.1, 0.1], 10, 6) == pr.NO_CLEAR_DIFFERENCE
    assert pr.compare([], "candidate", "benchmark")["verdict"] == pr.INSUFFICIENT


def test_consensus_is_compared_with_the_served_blend_not_sleeper():
    v1 = [{"league_id": "L", "season": 2026, "week": 9, "player_id": "p", "position": "WR",
           "actual": 12.0, "sleeper": 10.0, "engine": 14.0},
          {"league_id": "L", "season": 2026, "week": 9, "player_id": "out", "position": "WR",
           "actual": 0.0, "sleeper": 0.0, "engine": 9.0}]
    v2 = [{"league_id": "L", "season": 2026, "week": 9, "player_id": "p", "engine": 12.0},
          {"league_id": "L", "season": 2026, "week": 9, "player_id": "out", "engine": 9.0}]
    espn = {("L", 2026, 9, "p"): 11.0, ("L", 2026, 9, "out"): 8.0}
    joined = {r["sleeper"]: r for r in pr.projection_rows(v1, v2, espn)}
    assert joined[10.0]["served"] == 0.75 * 12.0 + 0.25 * 10.0   # WR weight on engine v2
    assert joined[10.0]["consensus"] == (10.0 + 11.0 + 14.0) / 3
    assert joined[0.0]["served"] == joined[0.0]["consensus"] == 0.0  # out or bye stays out


def test_shared_pool_picks_by_projection_from_every_source():
    members = [{"league_id": "L", "season": 1, "week": 1, "position": "TE", "a": a, "b": b}
               for a, b in [(10, 1), (9, 2), (1, 10), (0, 0)]]
    picked = pr.shared_pool(members, ["a", "b"], {"TE": 1})
    assert sorted((r["a"], r["b"]) for r in picked) == [(1, 10), (10, 1)]


def test_specialists_join_latest_pregame_estimates_to_provider(tmp_path):
    spec = tmp_path / "fantasy-specialist-prospective"
    (spec / "forecasts").mkdir(parents=True)
    (spec / "reports").mkdir()
    provider = tmp_path / "fantasy-prospective" / "provider-weekly"
    provider.mkdir(parents=True)
    for ident, captured, points in (("old", "2026-11-01T00:00:00", 9.0), ("new", "2026-11-02T00:00:00", 7.0)):
        (spec / "forecasts" / f"{ident}.json").write_text(json.dumps({
            "id": ident, "league_id": "L", "player_id": "KC", "game_ids": ["g"], "horizon_games": 1,
            "cohort": "DEF", "captured_at": captured, "candidate_points": points}))
    (spec / "reports" / "20261201-L.json").write_text(json.dumps({"grades": [
        {"id": "old", "status": "graded", "actual_points": 5.0}, {"id": "new", "status": "graded", "actual_points": 5.0}]}))
    (provider / "a.json").write_text(json.dumps({"league_id": "L", "player_id": "KC", "game_id": "g", "week": 9,
        "position": "DEF", "captured_at": "2026-11-02T00:00:00", "kickoff": "2026-11-03T00:00:00",
        "prediction": {"points": 6.0}}))
    (provider / "late.json").write_text(json.dumps({"league_id": "L", "player_id": "KC", "game_id": "g", "week": 9,
        "position": "DEF", "captured_at": "2026-11-04T00:00:00", "kickoff": "2026-11-03T00:00:00",
        "prediction": {"points": 99.0}}))
    assert pr.specialist_rows(tmp_path) == [{"week": 9, "position": "DEF", "actual": 5.0,
                                             "candidate": 7.0, "provider": 6.0}]


def test_win_probability_worse_than_a_coin_flip_is_called_out():
    report = {"summary": {"n": 60, "brier": 0.26, "weeks": [[2026, w] for w in range(10)]}}
    out = pr.win_probability(report)
    assert out["verdict"] == pr.WORSE and "coin flip" in out["note"]
    assert pr.win_probability({"summary": {"n": 27, "brier": 0.26}})["verdict"] == pr.INSUFFICIENT


def test_game_predictor_waits_for_its_registered_sample():
    gov = {"review": {"promotion_check": {"paired_candidate": {"brier": 0.2039}, "market_benchmark": {"brier": 0.2004},
                                          "review": {"independent_games": 135},
                                          "protocol": {"minimum_independent_games": 200}}}}
    out = pr.game_predictor(gov)
    assert out["verdict"] == pr.INSUFFICIENT and out["difference"] > 0 and "behind the market" in out["note"]


def test_own_baseline_labs_are_never_promotion_candidates():
    out = pr.own_baseline("Lab", "lab", [{"n": 10, "candidate_mae": 1.0, "baseline_mae": 2.0}])
    assert out["verdict"] == pr.OWN_BASELINE_ONLY and out["difference"] == -1.0
