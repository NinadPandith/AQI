"""Indian National Air Quality Index (CPCB method).

How the AQI is built, step by step:

1. Average each pollutant over its CPCB window:
   - PM2.5, PM10, NO2, SO2, NH3: 24-hour mean (needs 16+ valid hours).
   - CO, O3: the maximum 8-hour rolling mean seen in the last 24 hours
     (each 8-hour mean needs 6+ valid hours).
2. Turn each average into a sub-index with linear interpolation inside the
   breakpoint band it falls in:

       I = (I_hi - I_lo) / (C_hi - C_lo) * (C - C_lo) + I_lo

3. AQI = the highest sub-index. That pollutant is the "main pollutant".
4. The AQI is valid only when 3+ pollutants have a sub-index and at least
   one of them is PM2.5 or PM10.

Breakpoints follow the CPCB National AQI (2014). Verify them against the
official CPCB document before relying on results.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd

CATEGORIES = ("Good", "Satisfactory", "Moderate", "Poor", "Very Poor", "Severe")

# (index band low, index band high) for each category, in order.
INDEX_BANDS = ((0, 50), (51, 100), (101, 200), (201, 300), (301, 400), (401, 500))

# Concentration band lower and upper edges, in the same order as CATEGORIES.
# The last band (Severe) is open-ended: its upper edge is None.
# Units: µg/m³, except CO in mg/m³.
CONC_BANDS: dict[str, tuple[tuple[float, float | None], ...]] = {
    "pm25": ((0, 30), (31, 60), (61, 90), (91, 120), (121, 250), (251, None)),
    "pm10": ((0, 50), (51, 100), (101, 250), (251, 350), (351, 430), (431, None)),
    "no2": ((0, 40), (41, 80), (81, 180), (181, 280), (281, 400), (401, None)),
    "so2": ((0, 40), (41, 80), (81, 380), (381, 800), (801, 1600), (1601, None)),
    "o3": ((0, 50), (51, 100), (101, 168), (169, 208), (209, 748), (749, None)),
    "co": ((0, 1.0), (1.1, 2.0), (2.1, 10), (10.1, 17), (17.1, 34), (34.1, None)),
    "nh3": ((0, 200), (201, 400), (401, 800), (801, 1200), (1201, 1800), (1801, None)),
}

POLLUTANTS = tuple(CONC_BANDS)

# Column holding the raw hourly value for each pollutant.
RAW_COLUMN = {p: f"{p}_ugm3" for p in POLLUTANTS} | {"co": "co_mgm3"}

# Column holding the averaged value the sub-index is computed from.
AVG_COLUMN = {
    "pm25": "pm25_24h",
    "pm10": "pm10_24h",
    "no2": "no2_24h",
    "so2": "so2_24h",
    "nh3": "nh3_24h",
    "co": "co_8h_max",
    "o3": "o3_8h_max",
}

EIGHT_HOUR = {"co", "o3"}
MIN_HOURS_24H = 16
MIN_HOURS_8H = 6
PRIMARY = {"pm25", "pm10"}
MIN_POLLUTANTS = 3


@dataclass(frozen=True)
class Band:
    category: str
    conc_lo: float
    conc_hi: float | None
    idx_lo: int
    idx_hi: int


def bands(pollutant: str) -> list[Band]:
    """All six bands for a pollutant, Good to Severe."""
    return [
        Band(cat, lo, hi, ilo, ihi)
        for cat, (lo, hi), (ilo, ihi) in zip(
            CATEGORIES, CONC_BANDS[pollutant], INDEX_BANDS, strict=True
        )
    ]


def _round_half_up(x: float) -> int:
    return int(math.floor(x + 0.5))


def sub_index(pollutant: str, conc: float | None) -> int | None:
    """Sub-index (0-500) for one averaged concentration, or None if missing.

    A value that falls in the small gap between two published bands
    (e.g. PM2.5 = 30.5) belongs to the lower band and is capped at that
    band's top index. The open-ended Severe band continues the Very Poor
    band's slope and is capped at 500.
    """
    if conc is None or (isinstance(conc, float) and math.isnan(conc)) or conc < 0:
        return None
    bs = bands(pollutant)
    band = bs[0]
    for b in bs:
        if conc >= b.conc_lo:
            band = b
    if band.conc_hi is None:
        prev = bs[-2]
        slope = (prev.idx_hi - prev.idx_lo) / (prev.conc_hi - prev.conc_lo)
        value = band.idx_lo + slope * (conc - band.conc_lo)
        return min(500, _round_half_up(value))
    span = band.conc_hi - band.conc_lo
    value = band.idx_lo + (band.idx_hi - band.idx_lo) / span * (conc - band.conc_lo)
    return min(band.idx_hi, _round_half_up(value))


def category(aqi: int | None) -> str | None:
    """CPCB category label for an AQI value."""
    if aqi is None or (isinstance(aqi, float) and math.isnan(aqi)):
        return None
    for cat, (_, hi) in zip(CATEGORIES, INDEX_BANDS, strict=True):
        if aqi <= hi:
            return cat
    return "Severe"


def rolling_averages(hourly: pd.DataFrame) -> pd.DataFrame:
    """Add the CPCB averaging columns to one city's hourly frame.

    `hourly` must be indexed by an hourly DatetimeIndex (no duplicates) and
    hold the RAW_COLUMN columns that are available. Missing hours are added
    as gaps so windows are measured in clock time, not row count.
    """
    if hourly.index.has_duplicates:
        raise ValueError("hourly index has duplicate timestamps")
    full = pd.date_range(hourly.index.min(), hourly.index.max(), freq="h")
    df = hourly.reindex(full)
    for p in POLLUTANTS:
        raw = RAW_COLUMN[p]
        if raw not in df:
            df[raw] = float("nan")
        series = df[raw].astype("float64")
        if p in EIGHT_HOUR:
            eight = series.rolling(8, min_periods=MIN_HOURS_8H).mean()
            df[AVG_COLUMN[p]] = eight.rolling(24, min_periods=1).max()
        else:
            df[AVG_COLUMN[p]] = series.rolling(24, min_periods=MIN_HOURS_24H).mean()
    return df.loc[hourly.index]


def add_aqi(df: pd.DataFrame) -> pd.DataFrame:
    """Add si_*, aqi, category, main_pollutant, aqi_valid, pollutants_reported.

    Expects the AVG_COLUMN columns (see rolling_averages).
    """
    out = df.copy()
    for p in POLLUTANTS:
        out[f"si_{p}"] = [sub_index(p, v) for v in out[AVG_COLUMN[p]]]
        out[f"si_{p}"] = out[f"si_{p}"].astype("Int16")
    si = out[[f"si_{p}" for p in POLLUTANTS]]
    reported = si.notna().sum(axis=1)
    has_primary = si[["si_pm25", "si_pm10"]].notna().any(axis=1)
    valid = (reported >= MIN_POLLUTANTS) & has_primary
    max_si = si.max(axis=1, skipna=True)
    si_float = si.astype("float64")
    any_si = si_float.dropna(how="all")
    main = (
        any_si.idxmax(axis=1).str.removeprefix("si_").reindex(out.index)
        if len(any_si)
        else pd.Series(None, index=out.index, dtype="object")
    )
    out["pollutants_reported"] = reported.astype("Int16")
    out["aqi_valid"] = valid
    out["aqi"] = max_si.where(valid).astype("Int16")
    out["category"] = [category(a) if pd.notna(a) else None for a in out["aqi"]]
    out["main_pollutant"] = main.where(valid)
    return out


def compute(hourly: pd.DataFrame) -> pd.DataFrame:
    """Rolling averages + AQI for one city's hourly pollutant frame."""
    return add_aqi(rolling_averages(hourly))
