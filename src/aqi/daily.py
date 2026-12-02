"""City-day summaries (IST calendar days) from city-hour facts."""

from __future__ import annotations

import pandas as pd

from aqi.aqi_calc import category

MIN_VALID_HOURS = 16  # a day counts as valid with 16+ valid hourly AQI values


def city_daily(hourly: pd.DataFrame, key: str = "slug") -> pd.DataFrame:
    """One row per city and IST day: AQI mean/max, category, main pollutant, means."""
    if hourly.empty:
        return pd.DataFrame()
    h = hourly.copy()
    h["day"] = pd.to_datetime(h["ts"], utc=True).dt.tz_convert("Asia/Kolkata").dt.date
    valid = h[h["aqi_valid"].astype(bool)]

    agg = valid.groupby([key, "day"]).agg(
        aqi_mean=("aqi", "mean"),
        aqi_max=("aqi", "max"),
        valid_hours=("aqi", "count"),
        main_pollutant=("main_pollutant", lambda s: s.mode().iloc[0] if len(s.mode()) else None),
    )
    means = h.groupby([key, "day"]).agg(
        pm25_mean=("pm25_ugm3", "mean"),
        pm10_mean=("pm10_ugm3", "mean"),
        temp_mean_c=("temp_c", "mean"),
        wind_mean_kmh=("wind_kmh", "mean"),
        rain_sum_mm=("rain_mm", lambda s: s.sum(min_count=1)),
    )
    out = means.join(agg, how="left").reset_index()
    out["valid_hours"] = out["valid_hours"].fillna(0).astype("int16")
    ok = out["valid_hours"] >= MIN_VALID_HOURS
    out["aqi_mean"] = out["aqi_mean"].round().where(ok).astype("Int16")
    out["aqi_max"] = out["aqi_max"].where(ok).astype("Int16")
    out["main_pollutant"] = out["main_pollutant"].where(ok)
    out["category"] = [category(a) if pd.notna(a) else None for a in out["aqi_mean"]]
    return out
