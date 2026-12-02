import math

import pandas as pd
import pytest

from aqi.clean import city_median, convert_value, drop_impossible, fill_small_gaps, to_utc


def test_naive_times_are_read_as_ist():
    out = to_utc(pd.Series(["2026-11-01 05:30"]))
    assert out.iloc[0] == pd.Timestamp("2026-11-01 00:00", tz="UTC")


def test_aware_times_are_converted():
    out = to_utc(pd.Series(["2026-11-01T10:00:00+05:30"]))
    assert out.iloc[0] == pd.Timestamp("2026-11-01 04:30", tz="UTC")


@pytest.mark.parametrize(
    ("pollutant", "value", "unit", "expected"),
    [
        ("no2", 100, "ppb", 100 * 46.01 / 24.45),
        ("o3", 0.05, "ppm", 50 * 48.00 / 24.45),
        ("co", 1, "ppm", 1000 * 28.01 / 24.45 / 1000),
        ("co", 1500, "µg/m³", 1.5),
        ("pm25", 0.04, "mg/m3", 40),
        ("pm25", 40, "ug/m3", 40),
    ],
)
def test_convert_value(pollutant, value, unit, expected):
    assert convert_value(pollutant, value, unit) == pytest.approx(expected)


def test_unknown_unit_raises():
    with pytest.raises(ValueError):
        convert_value("pm25", 1, "furlongs")


def test_drop_impossible():
    df = pd.DataFrame({"pm25_ugm3": [-5.0, 999.0, 2000.0, 80.0], "co_mgm3": [1.0, 150.0, 2.0, 0.5]})
    out = drop_impossible(df)
    assert out["pm25_ugm3"].isna().tolist() == [True, True, True, False]
    assert out["co_mgm3"].isna().tolist() == [False, True, False, False]


def test_city_median_and_station_count():
    ts = pd.Timestamp("2026-11-01", tz="UTC")
    df = pd.DataFrame(
        {
            "city_id": [1, 1, 1, 2],
            "station_id": ["a", "b", "c", "d"],
            "ts": [ts] * 4,
            "pm25_ugm3": [10.0, 20.0, math.nan, 50.0],
            "no2_ugm3": [math.nan, math.nan, math.nan, 5.0],
        }
    )
    out = city_median(df).set_index("city_id")
    assert out.loc[1, "pm25_ugm3"] == 15.0
    assert out.loc[1, "station_count"] == 2  # station c had no data
    assert out.loc[2, "station_count"] == 1


def _series(values):
    idx = pd.date_range("2026-11-01", periods=len(values), freq="h", tz="UTC")
    return pd.DataFrame({"pm25_ugm3": values}, index=idx)


def test_fills_gaps_up_to_three_hours():
    df = fill_small_gaps(_series([10.0, math.nan, math.nan, math.nan, 50.0]))
    assert df["pm25_ugm3"].tolist() == [10.0, 20.0, 30.0, 40.0, 50.0]
    assert df["is_interpolated"].tolist() == [False, True, True, True, False]


def test_leaves_gaps_over_three_hours():
    df = fill_small_gaps(_series([10.0, math.nan, math.nan, math.nan, math.nan, 60.0]))
    assert df["pm25_ugm3"].isna().sum() == 4
    assert not df["is_interpolated"].any()


def test_does_not_extrapolate_edges():
    df = fill_small_gaps(_series([math.nan, 10.0, 20.0, math.nan]))
    assert math.isnan(df["pm25_ugm3"].iloc[0])
    assert math.isnan(df["pm25_ugm3"].iloc[-1])


def test_missing_hours_are_added():
    s = _series([10.0, 20.0, 30.0]).drop(index=pd.Timestamp("2026-11-01 01:00", tz="UTC"))
    df = fill_small_gaps(s)
    assert len(df) == 3
    assert df["pm25_ugm3"].iloc[1] == 20.0
