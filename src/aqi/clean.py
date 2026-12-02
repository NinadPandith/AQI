"""Cleaning rules for station readings, and city-level aggregation.

Order of operations for one batch of station readings:
1. to_utc            - every timestamp to UTC (naive times are assumed IST)
2. convert_units     - ppb / ppm to µg/m³ (CO to mg/m³)
3. drop_impossible   - negative, sentinel and physically impossible values -> NaN
4. city_median       - median across stations per city and hour
5. fill_small_gaps   - interpolate gaps of 3 hours or less, per city
"""

from __future__ import annotations

import pandas as pd

from aqi.aqi_calc import POLLUTANTS, RAW_COLUMN

IST = "Asia/Kolkata"
MAX_GAP_HOURS = 3

# Values above these are treated as sensor faults (µg/m³; CO in mg/m³).
PHYSICAL_MAX = {
    "pm25": 1500.0,
    "pm10": 3000.0,
    "no2": 2000.0,
    "so2": 3000.0,
    "o3": 1500.0,
    "co": 100.0,
    "nh3": 3000.0,
}

# Sentinels some feeds use for "no data".
SENTINELS = {999.0, 9999.0, -999.0, -9999.0}

# Molecular weights (g/mol) for ppb -> µg/m³ at 25 °C, 1 atm (molar volume 24.45 L).
MOLAR_VOLUME = 24.45
MOLECULAR_WEIGHT = {"no2": 46.01, "so2": 64.07, "o3": 48.00, "co": 28.01, "nh3": 17.03}


def to_utc(ts: pd.Series) -> pd.Series:
    """Parse timestamps and convert to UTC. Naive values are read as IST."""
    parsed = pd.to_datetime(ts)
    if parsed.dt.tz is None:
        parsed = parsed.dt.tz_localize(IST)
    return parsed.dt.tz_convert("UTC")


def convert_value(pollutant: str, value: float, unit: str) -> float:
    """Convert one reading to the unit the AQI uses (µg/m³, CO in mg/m³)."""
    unit = unit.strip().lower().replace("µ", "u").replace("μ", "u")
    target_mg = pollutant == "co"
    if unit in {"ug/m3", "ug/m³"}:
        return value / 1000 if target_mg else value
    if unit in {"mg/m3", "mg/m³"}:
        return value if target_mg else value * 1000
    if unit in {"ppb", "ppm"}:
        ppb = value * 1000 if unit == "ppm" else value
        ugm3 = ppb * MOLECULAR_WEIGHT[pollutant] / MOLAR_VOLUME
        return ugm3 / 1000 if target_mg else ugm3
    raise ValueError(f"unknown unit {unit!r} for {pollutant}")


def drop_impossible(df: pd.DataFrame) -> pd.DataFrame:
    """Set negative, sentinel and implausibly high values to NaN."""
    out = df.copy()
    for p in POLLUTANTS:
        col = RAW_COLUMN[p]
        if col not in out:
            continue
        s = out[col].astype("float64")
        bad = (s < 0) | s.isin(SENTINELS) | (s > PHYSICAL_MAX[p])
        out[col] = s.mask(bad)
    return out


def city_median(stations: pd.DataFrame) -> pd.DataFrame:
    """Median of station values per (city_id, ts), plus station_count.

    `stations` has columns city_id, station_id, ts and RAW_COLUMN columns.
    station_count counts stations with at least one pollutant that hour.
    """
    cols = [RAW_COLUMN[p] for p in POLLUTANTS if RAW_COLUMN[p] in stations]
    has_data = stations[cols].notna().any(axis=1)
    grouped = stations.groupby(["city_id", "ts"])
    med = grouped[cols].median()
    count = stations[has_data].groupby(["city_id", "ts"])["station_id"].nunique()
    med["station_count"] = count.reindex(med.index).fillna(0).astype("int16")
    return med.reset_index()


def fill_small_gaps(city: pd.DataFrame, max_gap: int = MAX_GAP_HOURS) -> pd.DataFrame:
    """Fill gaps of `max_gap` hours or less in one city's hourly frame.

    `city` is indexed by an hourly UTC DatetimeIndex. Missing hours are
    added; runs of up to `max_gap` missing hours between two real readings
    are linearly interpolated, longer gaps stay NaN. Adds is_interpolated.
    """
    full = pd.date_range(city.index.min(), city.index.max(), freq="h")
    df = city.reindex(full)
    cols = [RAW_COLUMN[p] for p in POLLUTANTS if RAW_COLUMN[p] in df]
    filled_any = pd.Series(False, index=df.index)
    for col in cols:
        s = df[col]
        isna = s.isna()
        run_id = (~isna).cumsum()
        run_len = isna.groupby(run_id).transform("sum")
        interp = s.interpolate(method="time", limit_area="inside")
        fill_ok = isna & (run_len <= max_gap) & interp.notna()
        df[col] = s.where(~fill_ok, interp)
        filled_any |= fill_ok
    df["is_interpolated"] = filled_any
    return df
