import math

import pandas as pd
import pytest

from aqi.aqi_calc import (
    CATEGORIES,
    POLLUTANTS,
    bands,
    category,
    compute,
    sub_index,
)

# --- Band edges: every band's low edge maps to its low index, high edge to high index.

EDGE_CASES = [(p, b.conc_lo, b.idx_lo) for p in POLLUTANTS for b in bands(p)] + [
    (p, b.conc_hi, b.idx_hi) for p in POLLUTANTS for b in bands(p) if b.conc_hi is not None
]


@pytest.mark.parametrize(("pollutant", "conc", "expected"), EDGE_CASES)
def test_band_edges(pollutant, conc, expected):
    assert sub_index(pollutant, conc) == expected


# --- Hand-worked values inside bands.


@pytest.mark.parametrize(
    ("pollutant", "conc", "expected"),
    [
        # 51 + (100-51)/(60-31) * (45-31) = 74.66 -> 75
        ("pm25", 45, 75),
        # 101 + (200-101)/(90-61) * (75-61) = 148.79 -> 149
        ("pm25", 75, 149),
        # 101 + 99/149 * (180-101) = 153.49 -> 153
        ("pm10", 180, 153),
        # 51 + 49/0.9 * (1.5-1.1) = 72.78 -> 73
        ("co", 1.5, 73),
        # 0 + 50/40 * 20 = 25
        ("no2", 20, 25),
        # 201 + 99/39 * (190-169) = 254.31 -> 254
        ("o3", 190, 254),
    ],
)
def test_inside_band(pollutant, conc, expected):
    assert sub_index(pollutant, conc) == expected


def test_value_in_gap_between_bands_caps_at_lower_band():
    # 30.5 sits between Good (0-30) and Satisfactory (31-60).
    assert sub_index("pm25", 30.5) == 50
    assert sub_index("co", 1.05) == 50


def test_severe_extends_very_poor_slope_and_caps_at_500():
    # Very Poor slope for PM2.5 = 99/129; 401 + 99/129 * (300-251) = 438.6 -> 439
    assert sub_index("pm25", 300) == 439
    assert sub_index("pm25", 5000) == 500


@pytest.mark.parametrize("bad", [None, float("nan"), -1.0])
def test_missing_or_negative_gives_none(bad):
    assert sub_index("pm25", bad) is None


@pytest.mark.parametrize(
    ("aqi", "expected"),
    [
        (0, "Good"),
        (50, "Good"),
        (51, "Satisfactory"),
        (100, "Satisfactory"),
        (101, "Moderate"),
        (200, "Moderate"),
        (201, "Poor"),
        (300, "Poor"),
        (301, "Very Poor"),
        (400, "Very Poor"),
        (401, "Severe"),
        (500, "Severe"),
        (None, None),
    ],
)
def test_category(aqi, expected):
    assert category(aqi) == expected


def test_categories_are_the_six_cpcb_labels():
    assert CATEGORIES == ("Good", "Satisfactory", "Moderate", "Poor", "Very Poor", "Severe")


# --- Full pipeline on a small hourly frame.


def _hours(n, **cols):
    idx = pd.date_range("2026-11-01", periods=n, freq="h", tz="UTC")
    return pd.DataFrame(cols, index=idx)


def test_needs_16_hours_for_24h_average():
    df = compute(_hours(30, pm25_ugm3=45.0, pm10_ugm3=80.0, no2_ugm3=30.0))
    assert not df["aqi_valid"].iloc[14]
    assert df["aqi_valid"].iloc[15]
    assert pd.isna(df["aqi"].iloc[14])


def test_aqi_is_max_sub_index_and_names_main_pollutant():
    df = compute(_hours(30, pm25_ugm3=45.0, pm10_ugm3=80.0, no2_ugm3=30.0))
    last = df.iloc[-1]
    # pm25 45 -> 75, pm10 80 -> 80, no2 30 -> 38: max is PM10
    assert last["si_pm25"] == 75
    assert last["si_pm10"] == 80
    assert last["aqi"] == 80
    assert last["main_pollutant"] == "pm10"
    assert last["category"] == "Satisfactory"
    assert last["pollutants_reported"] == 3


def test_invalid_without_pm25_or_pm10():
    df = compute(_hours(30, no2_ugm3=30.0, so2_ugm3=20.0, o3_ugm3=40.0))
    assert not df["aqi_valid"].any()
    assert df["aqi"].isna().all()
    assert df["main_pollutant"].isna().all()


def test_invalid_with_fewer_than_three_pollutants():
    df = compute(_hours(30, pm25_ugm3=45.0, no2_ugm3=30.0))
    assert not df["aqi_valid"].any()


def test_o3_uses_max_8h_mean_in_last_24h():
    o3 = [100.0] * 8 + [20.0] * 16
    df = compute(_hours(24, pm25_ugm3=10.0, pm10_ugm3=10.0, o3_ugm3=o3))
    # The first 8-hour window averages 100 and stays the max for 24 hours.
    assert df["o3_8h_max"].iloc[-1] == pytest.approx(100.0)
    assert df["si_o3"].iloc[-1] == 100


def test_missing_hours_count_as_gaps_not_rows():
    df = _hours(30, pm25_ugm3=45.0, pm10_ugm3=80.0, no2_ugm3=30.0)
    sparse = df.iloc[::2]  # every other hour: never 16 readings in any 24 h
    out = compute(sparse)
    assert not out["aqi_valid"].any()


def test_nan_safe_on_empty_pollutant_columns():
    df = compute(_hours(20, pm25_ugm3=math.nan, pm10_ugm3=math.nan, no2_ugm3=math.nan))
    assert df["aqi"].isna().all()
