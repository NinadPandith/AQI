import numpy as np
import pandas as pd
import pytest

from aqi import features as F

HOLIDAYS = pd.DataFrame(
    {"holiday_date": ["2026-11-08"], "name": ["Diwali"], "has_fireworks": [True]}
)
CITIES = pd.DataFrame(
    {"slug": ["agra", "pune"], "state": ["Uttar Pradesh", "Maharashtra"],
     "lat": [27.2, 18.5], "lon": [78.0, 73.9]}
)  # fmt: skip


def hourly(days: int = 12, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    ts = pd.date_range("2026-11-01", periods=days * 24, freq="h", tz="UTC")
    frames = []
    for slug, base in [("agra", 220), ("pune", 90)]:
        aqi = np.clip(base + np.cumsum(rng.normal(0, 5, len(ts))), 0, 500).round()
        frames.append(
            pd.DataFrame(
                {
                    "slug": slug,
                    "ts": ts,
                    "aqi": aqi,
                    "aqi_valid": True,
                    "pm25_ugm3": aqi * 0.6,
                    "temp_c": 20.0,
                    "rh_pct": 60.0,
                    "wind_kmh": rng.uniform(0, 20, len(ts)),
                    "wind_dir_deg": 90.0,
                    "rain_mm": 0.0,
                    "blh_m": 500.0,
                }
            )  # fmt: skip
        )
    return pd.concat(frames, ignore_index=True)


def test_build_has_every_feature_and_a_target():
    X = F.build(hourly(), CITIES, HOLIDAYS, 24)
    assert sorted(X.columns) == sorted([*F.FEATURES, "target"])
    assert X["target"].notna().all()
    assert X["aqi_lag0"].notna().all()


def test_target_is_the_aqi_horizon_hours_later():
    h = hourly()
    X = F.build(h, CITIES, HOLIDAYS, 24)
    slug, t = X.index[100]
    later = h[(h.slug == slug) & (h.ts == t + pd.Timedelta(hours=24))]["aqi"].iloc[0]
    assert X["target"].iloc[100] == later


@pytest.mark.parametrize("horizon", F.HORIZONS)
def test_no_future_data_leaks_into_history_features(horizon):
    """Changing every value after t must not change any non-weather feature at t."""
    h = hourly()
    cut = pd.Timestamp("2026-11-08 12:00", tz="UTC")
    changed = h.copy()
    after = changed["ts"] > cut
    changed.loc[after, ["aqi", "pm25_ugm3"]] = 499.0
    a = F.build(h, CITIES, HOLIDAYS, horizon, with_target=False)
    b = F.build(changed, CITIES, HOLIDAYS, horizon, with_target=False)
    at_or_before = a.index.get_level_values("ts") <= cut
    cols = [c for c in F.FEATURES if c not in F.TARGET_WEATHER]
    pd.testing.assert_frame_equal(a.loc[at_or_before, cols], b.loc[at_or_before, cols])


def test_gaps_are_not_bridged_by_lags():
    h = hourly()
    gap = (h.slug == "agra") & h.ts.between("2026-11-05 00:00", "2026-11-05 05:00")
    h = h[~gap]
    X = F.build(h, CITIES, HOLIDAYS, 24, with_target=False)
    row = X.loc[("agra", pd.Timestamp("2026-11-05 07:00", tz="UTC"))]
    assert np.isnan(row["aqi_lag3"])  # 04:00 is missing, not the value from before the gap
    assert not np.isnan(row["aqi_lag1"])


def test_invalid_hours_do_not_count_as_aqi():
    h = hourly()
    h.loc[(h.slug == "pune") & (h.ts == pd.Timestamp("2026-11-06 10:00", tz="UTC")),
          "aqi_valid"] = False  # fmt: skip
    X = F.build(h, CITIES, HOLIDAYS, 24, with_target=False)
    assert ("pune", pd.Timestamp("2026-11-06 10:00", tz="UTC")) not in X.index


def test_target_weather_comes_from_the_target_hour():
    h = hourly()
    w = h[["slug", "ts", "wind_dir_deg", *F.WEATHER]].copy()
    w["wind_kmh"] = w["ts"].dt.hour.astype(float)  # wind = hour of day, easy to check
    X = F.build(h, CITIES, HOLIDAYS, 24, weather=w, with_target=False)
    t = X.index.get_level_values("ts")
    assert (X["wind_kmh_target"].dropna() == t[X["wind_kmh_target"].notna()].hour).all()


def test_calendar_and_festival_features():
    X = F.build(hourly(), CITIES, HOLIDAYS, 24, with_target=False)
    # issue 2026-11-07 05:00 IST -> target 2026-11-08 (Diwali) in IST
    row = X.loc[("agra", pd.Timestamp("2026-11-06 23:30", tz="UTC").floor("h"))]
    assert row["festival"] == 1 and row["days_to_festival"] == 0
    assert row["region"] == F.REGIONS.index("north")
    before = X.loc[("agra", pd.Timestamp("2026-11-03 06:00", tz="UTC"))]
    assert before["days_to_festival"] == 4 and before["festival"] == 0


def test_city_order_fixes_codes_and_unknown_cities_get_minus_one():
    X = F.build(hourly(), CITIES, HOLIDAYS, 24, with_target=False, city_order=["pune"])
    assert set(X.xs("pune", level="slug")["city"]) == {0}
    assert set(X.xs("agra", level="slug")["city"]) == {-1}
