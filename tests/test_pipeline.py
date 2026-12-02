import math

import pandas as pd

from aqi.pipeline import FACT_COLS, city_hours, station_to_city


def _ts(h):
    return pd.Timestamp("2026-12-01", tz="UTC") + pd.Timedelta(hours=h)


def test_station_to_city_cleans_and_takes_median():
    readings = pd.DataFrame(
        {
            "station_id": ["a", "b", "c"],
            "ts": [_ts(0)] * 3,
            "pm25_ugm3": [100.0, 120.0, -5.0],  # -5 is impossible -> dropped
        }
    )
    station_city = pd.DataFrame({"station_id": ["a", "b", "c"], "city_id": [1, 1, 1]})
    out = station_to_city(readings, station_city)
    assert out.loc[0, "pm25_ugm3"] == 110.0
    assert out.loc[0, "station_count"] == 2


def _city_rows(hours, **vals):
    return pd.DataFrame([{"city_id": 1, "ts": _ts(h), "station_count": 2, **vals} for h in hours])


def test_city_hours_uses_history_for_rolling_windows_and_writes_recent_only():
    history = _city_rows(range(0, 24), pm25_ugm3=45.0, pm10_ugm3=80.0, no2_ugm3=30.0)
    new = _city_rows([24], pm25_ugm3=45.0, pm10_ugm3=80.0, no2_ugm3=30.0)
    weather = pd.DataFrame({"city_id": [1], "ts": [_ts(24)], "temp_c": [14.0]})
    out = city_hours(history, new, weather, write_from=_ts(22))
    assert list(out.columns) == FACT_COLS
    assert out["ts"].min() == _ts(22)
    last = out[out["ts"] == _ts(24)].iloc[0]
    assert last["aqi"] == 80 and last["aqi_valid"]
    assert last["temp_c"] == 14.0
    assert math.isnan(out[out["ts"] == _ts(22)].iloc[0]["temp_c"])


def test_new_readings_override_history_for_same_hour():
    history = _city_rows(range(0, 24), pm25_ugm3=45.0, pm10_ugm3=80.0, no2_ugm3=30.0)
    new = _city_rows([23], pm25_ugm3=500.0, pm10_ugm3=80.0, no2_ugm3=30.0)
    out = city_hours(history, new, pd.DataFrame(), write_from=_ts(23))
    assert out.iloc[0]["pm25_ugm3"] == 500.0


def test_city_spellings_merge_and_shared_names_get_state():
    from aqi.places import cities_frame

    st = pd.DataFrame(
        {
            "station_id": ["a", "b", "c", "d", "e"],
            "city": [
                "Pimpri-Chinchwad",
                "Pimpri Chinchwad",
                "Pimpri-Chinchwad",
                "Aurangabad",
                "Aurangabad",
            ],
            "state": ["Maharashtra", "Maharashtra", "Maharashtra", "Maharashtra", "Bihar"],
            "lat": [18.6, 18.7, 18.6, 19.9, 24.8],
            "lon": [73.8, 73.8, 73.8, 75.3, 84.4],
        }
    )
    c = cities_frame(st).set_index("slug")
    assert c.loc["pimpri-chinchwad", "name"] == "Pimpri-Chinchwad"
    assert c.loc["pimpri-chinchwad", "station_count"] == 3
    assert {"aurangabad-maharashtra", "aurangabad-bihar"} <= set(c.index)
    assert c.index.is_unique


def test_empty_history_from_database_is_handled():
    history = pd.DataFrame({"city_id": [], "ts": [], "pm25_ugm3": []}, dtype=object)
    new = _city_rows([0], pm25_ugm3=45.0, pm10_ugm3=80.0, no2_ugm3=30.0)
    out = city_hours(history, new, pd.DataFrame(), write_from=_ts(0))
    assert len(out) == 1
    assert not out.iloc[0]["aqi_valid"]  # one hour is not enough for a 24h average
