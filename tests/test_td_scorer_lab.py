import json
import math

from src.services import td_scorer_lab as lab


def test_market_probability_devigs_pinnacle_and_shifts_other_books():
    pin = lab.market_probability({"pinnacle": {"yes": 150, "no": -190}})
    assert pin == lab._implied(150) / (lab._implied(150) + lab._implied(-190))
    dk = lab.market_probability({"draftkings": {"yes": 150, "no": None}})
    assert dk < lab._implied(150)  # the shift removes some of the hold
    assert lab.market_probability({"fanduel": {"yes": 150, "no": None}}) is None
    assert lab.market_probability({}) is None


def test_probability_uses_position_weight_and_falls_back_to_v2():
    v2_lambda, market = 0.3, 0.5
    assert math.isclose(lab.probability("RB", v2_lambda, market), 0.5)
    assert math.isclose(lab.probability("WR", v2_lambda, None), 1 - math.exp(-0.3))
    wr = lab.probability("WR", v2_lambda, market)
    assert 1 - math.exp(-0.3) < wr < 0.5  # mostly v2 for receivers
    assert math.isclose(lab.probability("K", v2_lambda, market), 1 - math.exp(-0.3))


def test_fair_american():
    assert lab.fair_american(0.5) == -100
    assert lab.fair_american(0.25) == 300
    assert lab.fair_american(0.75) == -300
    assert lab.fair_american(0) is None


def test_summarize_reports_blend_against_v2():
    rows = [{"game_id": f"g{i % 4}", "week": 15, "y": i % 3 == 0, "probability": 0.4 if i % 3 == 0 else 0.1,
             "v2_probability": 0.25, "market_probability": None if i % 2 else 0.3} for i in range(24)]
    out = lab.summarize(rows)
    assert out["n"] == 24 and out["games"] == 4
    assert out["blend_minus_v2"]["log_loss"] < 0
    assert out["market_probability"]["n"] == 12
    assert lab.summarize([]) == {"n": 0}


def test_latest_reads_snapshots(tmp_path, monkeypatch):
    monkeypatch.setattr(lab, "root", lambda: tmp_path)
    empty = lab.latest()
    assert empty["board"] == {"games": []} and empty["record"] is None
    assert empty["serving_promoted"] is False
    lab._replace(tmp_path / "_board.json", {"games": [{"game_id": "g"}]})
    assert lab.latest()["board"]["games"] == [{"game_id": "g"}]
    assert not list(tmp_path.glob(".*.tmp"))
    assert json.loads((tmp_path / "_board.json").read_text())["games"][0]["game_id"] == "g"
