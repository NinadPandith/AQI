"""Turn station readings + weather into fct_city_hourly rows.

Pure functions (no I/O) so they can be tested without a database.
"""

from __future__ import annotations

import pandas as pd

from aqi import aqi_calc, clean
from aqi.aqi_calc import POLLUTANTS, RAW_COLUMN

RAW_COLS = [RAW_COLUMN[p] for p in POLLUTANTS]
WEATHER_COLS = ["temp_c", "rh_pct", "wind_kmh", "wind_dir_deg", "rain_mm", "blh_m"]
HISTORY_HOURS = 30  # enough for the 24-hour rolling windows

FACT_COLS = (
    ["city_id", "ts", *RAW_COLS]
    + list(aqi_calc.AVG_COLUMN.values())
    + [f"si_{p}" for p in POLLUTANTS]
    + [
        "aqi",
        "category",
        "main_pollutant",
        "aqi_valid",
        "pollutants_reported",
        "station_count",
        *WEATHER_COLS,
        "is_interpolated",
    ]
)


def station_to_city(readings: pd.DataFrame, station_city: pd.DataFrame) -> pd.DataFrame:
    """Clean station readings and take the median per city and hour."""
    df = readings.merge(station_city[["station_id", "city_id"]], on="station_id", how="inner")
    for col in RAW_COLS:
        if col not in df:
            df[col] = float("nan")
    df = clean.drop_impossible(df)
    return clean.city_median(df)


def city_hours(
    history: pd.DataFrame, new: pd.DataFrame, weather: pd.DataFrame, write_from: pd.Timestamp
) -> pd.DataFrame:
    """Recompute AQI for every city and return rows with ts >= write_from.

    history: recent fct_city_hourly raw values (city_id, ts, RAW_COLS, station_count)
    new:     this run's city medians (same columns); wins over history on overlap
    weather: observed weather (city_id, ts, WEATHER_COLS)
    """
    cols = ["city_id", "ts", *RAW_COLS, "station_count"]
    hist = history.reindex(columns=cols)
    fresh = new.reindex(columns=cols)
    both = pd.concat([hist, fresh], ignore_index=True)
    both = both.drop_duplicates(subset=["city_id", "ts"], keep="last")
    both[RAW_COLS] = both[RAW_COLS].astype("float64")
    both["station_count"] = pd.to_numeric(both["station_count"]).astype("float64")
    both["ts"] = pd.to_datetime(both["ts"], utc=True)
    out = []
    for city_id, g in both.groupby("city_id"):
        g = g.set_index("ts").sort_index()
        filled = clean.fill_small_gaps(g.drop(columns=["city_id"]))
        filled["station_count"] = filled["station_count"].fillna(0)
        result = aqi_calc.compute(filled)
        result["city_id"] = city_id
        out.append(result.rename_axis("ts").reset_index())
    if not out:
        return pd.DataFrame(columns=FACT_COLS)
    facts = pd.concat(out, ignore_index=True)
    facts = facts[facts["ts"] >= write_from]
    w = weather.reindex(columns=["city_id", "ts", *WEATHER_COLS])
    facts = facts.merge(w, on=["city_id", "ts"], how="left")
    facts["station_count"] = facts["station_count"].astype("int16")
    return facts.reindex(columns=FACT_COLS)
