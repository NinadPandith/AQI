import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from aqi import features as F
from aqi import model
from tests.test_features import CITIES, HOLIDAYS, hourly

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "jobs"))
import daily_forecast  # noqa: E402
import weekly_retrain  # noqa: E402


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    old = (model.TEST_DAYS, model.VAL_DAYS, model.MAX_ROUNDS, model.ISSUE_EVERY_H)
    model.TEST_DAYS, model.VAL_DAYS, model.MAX_ROUNDS, model.ISSUE_EVERY_H = 5, 5, 50, 1
    model.PARAMS["min_data_in_leaf"] = 5
    try:
        yield model.train(hourly(days=40), CITIES, HOLIDAYS, "test-v1", log=lambda m: None)
    finally:
        model.TEST_DAYS, model.VAL_DAYS, model.MAX_ROUNDS, model.ISSUE_EVERY_H = old
        model.PARAMS["min_data_in_leaf"] = 200


def test_split_is_by_time_and_targets_never_overlap():
    X = F.build(hourly(days=40), CITIES, HOLIDAYS, 24)
    old = model.TEST_DAYS, model.VAL_DAYS
    model.TEST_DAYS, model.VAL_DAYS = 5, 5
    try:
        parts = model.split(X, 24)
    finally:
        model.TEST_DAYS, model.VAL_DAYS = old

    def target_range(df):
        t = df.index.get_level_values("ts") + pd.Timedelta(hours=24)
        return t.min(), t.max()

    assert target_range(parts["train"])[1] < target_range(parts["val"])[0]
    assert target_range(parts["val"])[1] < target_range(parts["test"])[0]


def test_metrics_by_hand():
    m = model.metrics(np.array([120, 250, 320]), np.array([110, 190, 330]))
    assert m["mae"] == pytest.approx(80 / 3)
    assert m["category_acc"] == pytest.approx(2 / 3)  # 120/110 Moderate; 190 vs 250 miss
    assert m["poor_hit_rate"] == pytest.approx(1 / 2)
    assert m["poor_false_alarm"] == 0


def test_persistence_baseline_is_aqi_now():
    X = F.build(hourly(), CITIES, HOLIDAYS, 24)
    b = model.baselines(X)
    assert (b["persistence"] == X["aqi_lag0"].to_numpy()).all()


@pytest.mark.parametrize(
    ("pred", "acc", "word"),
    [(260, 0.8, "likely"), (260, 0.6, "may"), (260, 0.4, "could be either"),
     (210, 0.9, "could be either"), (260, None, "could be either")],
)  # fmt: skip
def test_confidence_word(pred, acc, word):
    assert model.confidence_word(pred, acc) == word


def test_bundle_trains_both_horizons_and_reports(bundle):
    assert set(bundle.models) == set(F.HORIZONS)
    for h in F.HORIZONS:
        t = bundle.report[str(h)]["test"]
        assert {"model", "persistence", "same_hour_yesterday", "per_city"} <= set(t)
        assert 0 <= t["band_coverage"] <= 1
    md = model.report_markdown(bundle)
    assert "Persistence" in md and "+48h" in md


def test_bundle_round_trip(bundle, tmp_path):
    path = bundle.save(tmp_path / "m.json.gz")
    back = model.Bundle.load(path)
    X = F.build(hourly(), CITIES, HOLIDAYS, 24, with_target=False, city_order=back.cities)
    a = model.predict_frame(bundle.models[24], X)
    b = model.predict_frame(back.models[24], X)
    pd.testing.assert_frame_equal(a, b)
    assert ((a["aqi_lo"] <= a["aqi_pred"]) & (a["aqi_pred"] <= a["aqi_hi"])).all()
    assert a.min().min() >= 0 and a.max().max() <= 500


def test_drivers_are_plain_words(bundle):
    X = F.build(hourly(), CITIES, HOLIDAYS, 24, with_target=False).head(5)
    out = model.drivers(bundle.models[24]["point"], X)
    assert len(out) == 5
    for row in out:
        assert len(row) <= 3
        for d in row:
            assert d["direction"] in ("up", "down")
            assert d["words"] in model.DRIVER_GROUPS[d["driver"]][1]
        json.dumps(row)  # stored as jsonb


def test_forecast_rows_one_per_city_and_horizon(bundle):
    h = hourly()
    now = h["ts"].max() + pd.Timedelta(minutes=30)
    w = h[["slug", "ts", "wind_dir_deg", *F.WEATHER]].copy()
    w["ts"] += pd.Timedelta(hours=48)  # stand-in for the weather forecast
    rows = daily_forecast.forecast_rows(bundle, h, CITIES, w, now, {("agra", 24): 0.9})
    assert len(rows) == 2 * len(F.HORIZONS)
    assert set(rows["slug"]) == {"agra", "pune"}
    assert (rows["target_ts"] == h["ts"].max() + pd.to_timedelta(rows["horizon_h"], "h")).all()
    assert rows["confidence_word"].isin(["likely", "may", "could be either"]).all()
    assert (rows["aqi_lo"] <= rows["aqi_pred"]).all() and (rows["aqi_pred"] <= rows["aqi_hi"]).all()


def test_stale_cities_get_no_forecast(bundle):
    h = hourly()
    h = h[~((h.slug == "pune") & (h.ts > h.ts.max() - pd.Timedelta(hours=10)))]
    now = h["ts"].max() + pd.Timedelta(minutes=30)
    rows = daily_forecast.forecast_rows(bundle, h, CITIES, h.iloc[:0], now, {})
    assert set(rows["slug"]) == {"agra"}


def test_gate():
    b = model.Bundle("v", "a", "b", [])
    b.report = {"24": {"test": {"model": {"mae": 30.0}, "persistence": {"mae": 40.0}}}}
    assert weekly_retrain.gate(b, None)[0]
    assert weekly_retrain.gate(b, {24: 31.0})[0]
    assert not weekly_retrain.gate(b, {24: 29.0})[0]
    b.report["24"]["test"]["persistence"]["mae"] = 25.0
    assert not weekly_retrain.gate(b, None)[0]
