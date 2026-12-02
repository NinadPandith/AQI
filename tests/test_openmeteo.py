import json
from pathlib import Path

import pandas as pd

from aqi.sources.openmeteo import AIR_VARS, WEATHER_VARS, City, _frames

FIX = Path(__file__).parent / "fixtures"


def test_weather_frames_from_recorded_response():
    bodies = json.loads((FIX / "openmeteo_weather.json").read_text())
    cities = [City(1, 28.61, 77.21), City(2, 19.08, 72.88)]
    df = _frames(cities, bodies, WEATHER_VARS)
    assert set(df["city_id"]) == {1, 2}
    assert str(df["ts"].dt.tz) == "UTC"
    assert {"temp_c", "rh_pct", "wind_kmh", "wind_dir_deg", "rain_mm", "blh_m"} <= set(df.columns)
    assert (
        df.groupby("city_id")["ts"]
        .apply(lambda s: s.diff().dropna().eq(pd.Timedelta("1h")).all())
        .all()
    )


def test_air_frames_are_numeric_even_when_a_variable_is_missing():
    bodies = json.loads((FIX / "openmeteo_air.json").read_text())
    df = _frames([City(1, 28.61, 77.21)], bodies, AIR_VARS)
    for col in AIR_VARS.values():
        assert pd.api.types.is_float_dtype(df[col]), col
    assert df["pm25_ugm3"].notna().any()
