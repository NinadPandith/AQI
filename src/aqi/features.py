"""Model features for the +24h / +48h city AQI forecast.

Everything except the target-hour weather is built from data at or before the
issue time t (see tests/test_features.py for the leak test). Target-hour
weather is an input by design: in training it is the observed weather at t+h
(a stand-in for a perfect weather forecast); live, it is Open-Meteo's forecast.

Rows are one city at one issue hour. Times are binned in IST because people,
traffic and festivals follow the local clock.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

HORIZONS = (24, 48)
LAGS = (0, 1, 3, 24, 48)
WEATHER = ["temp_c", "rh_pct", "wind_kmh", "rain_mm", "blh_m"]
IST = "Asia/Kolkata"

REGION = {
    "Delhi": "north", "Haryana": "north", "Punjab": "north", "Chandigarh": "north",
    "Himachal Pradesh": "north", "Jammu and Kashmir": "north", "Ladakh": "north",
    "Uttarakhand": "north", "Uttar Pradesh": "north", "Rajasthan": "north",
    "Bihar": "east", "Jharkhand": "east", "Odisha": "east", "West Bengal": "east",
    "Madhya Pradesh": "central", "Chhattisgarh": "central",
    "Gujarat": "west", "Maharashtra": "west", "Goa": "west",
    "Karnataka": "south", "Kerala": "south", "Tamil Nadu": "south", "Telangana": "south",
    "Andhra Pradesh": "south", "Puducherry": "south",
    "Assam": "northeast", "Meghalaya": "northeast", "Mizoram": "northeast",
    "Nagaland": "northeast", "Manipur": "northeast", "Tripura": "northeast",
    "Sikkim": "northeast", "Arunachal Pradesh": "northeast",
}  # fmt: skip
REGIONS = ["north", "east", "central", "west", "south", "northeast", "unknown"]

HISTORY = [f"aqi_lag{k}" for k in LAGS] + [f"pm25_lag{k}" for k in LAGS]
ROLLING = ["aqi_mean24", "aqi_max24", "aqi_mean168"]
TARGET_WEATHER = [f"{c}_target" for c in WEATHER] + ["wind_dir_sin", "wind_dir_cos"]
TIME = ["hour", "dow", "month", "weekend"]
CITY = ["city", "lat", "lon", "region"]
EVENTS = ["festival", "days_to_festival", "days_since_festival"]
FEATURES = HISTORY + ROLLING + TARGET_WEATHER + TIME + CITY + EVENTS
CATEGORICAL = ["city", "region"]


def grid(hourly: pd.DataFrame) -> pd.DataFrame:
    """Per city, a gap-free hourly series: (slug, ts) index with aqi, pm25 and weather.

    AQI counts only where valid; missing hours stay NaN so lags never slide
    across a gap.
    """
    h = hourly.copy()
    h["ts"] = pd.to_datetime(h["ts"], utc=True)
    h["aqi"] = pd.to_numeric(h["aqi"], errors="coerce").astype("float64")
    h.loc[~h["aqi_valid"].fillna(False).astype(bool), "aqi"] = np.nan
    cols = ["aqi", "pm25_ugm3", *WEATHER, "wind_dir_deg"]
    for c in cols:
        h[c] = pd.to_numeric(h.get(c), errors="coerce").astype("float64")
    frames = []
    for slug, g in h.groupby("slug", sort=True):
        g = g.drop_duplicates("ts", keep="last").set_index("ts")[cols].sort_index()
        full = pd.date_range(g.index.min(), g.index.max(), freq="h", name="ts")
        frames.append(g.reindex(full).assign(slug=slug))
    out = pd.concat(frames).reset_index().set_index(["slug", "ts"])
    return out


def history_features(g: pd.DataFrame) -> pd.DataFrame:
    """Lags and rolling stats at each hour, using only that hour and earlier."""
    by = g.groupby(level="slug", sort=False)
    out = pd.DataFrame(index=g.index)
    for k in LAGS:
        out[f"aqi_lag{k}"] = by["aqi"].shift(k)
        out[f"pm25_lag{k}"] = by["pm25_ugm3"].shift(k)
    roll = by["aqi"].rolling
    out["aqi_mean24"] = roll(24, min_periods=12).mean().droplevel(0)
    out["aqi_max24"] = roll(24, min_periods=12).max().droplevel(0)
    out["aqi_mean168"] = roll(168, min_periods=72).mean().droplevel(0)
    return out


def target_weather(index: pd.MultiIndex, weather: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """Weather at t + horizon for each (slug, t). `weather` has slug, ts, WEATHER, wind_dir_deg."""
    w = weather.copy()
    w["ts"] = pd.to_datetime(w["ts"], utc=True) - pd.Timedelta(hours=horizon)
    w = w.drop_duplicates(["slug", "ts"], keep="last").set_index(["slug", "ts"])
    w = w.reindex(index)
    out = pd.DataFrame(index=index)
    for c in WEATHER:
        out[f"{c}_target"] = pd.to_numeric(w.get(c), errors="coerce")
    rad = np.deg2rad(pd.to_numeric(w.get("wind_dir_deg"), errors="coerce"))
    out["wind_dir_sin"] = np.sin(rad)
    out["wind_dir_cos"] = np.cos(rad)
    return out


def _festival_days(holidays: pd.DataFrame) -> np.ndarray:
    fw = holidays[holidays["has_fireworks"].astype(str).str.lower().isin(["true", "1"])]
    return np.sort(pd.to_datetime(fw["holiday_date"]).values.astype("datetime64[D]"))


def calendar_features(
    index: pd.MultiIndex,
    horizon: int,
    cities: pd.DataFrame,
    holidays: pd.DataFrame,
    city_order: list[str] | None = None,
) -> pd.DataFrame:
    """Time, city and festival features for the target hour.

    city_order fixes the city codes (the trained model's list); unknown cities get -1.
    """
    slugs = index.get_level_values("slug")
    target = index.get_level_values("ts") + pd.Timedelta(hours=horizon)
    local = target.tz_convert(IST)
    out = pd.DataFrame(index=index)
    out["hour"] = local.hour
    out["dow"] = local.day_of_week
    out["month"] = local.month
    out["weekend"] = (local.day_of_week >= 5).astype("int8")

    meta = cities.set_index("slug")
    codes = {s: i for i, s in enumerate(city_order or sorted(meta.index))}
    out["city"] = pd.Series(slugs.map(codes), index=index).fillna(-1).astype("int32")
    out["lat"] = slugs.map(meta["lat"]).astype("float64")
    out["lon"] = slugs.map(meta["lon"]).astype("float64")
    region = slugs.map(meta["state"]).map(REGION).fillna("unknown")
    out["region"] = region.map({r: i for i, r in enumerate(REGIONS)}).astype("int32")

    days = local.tz_localize(None).values.astype("datetime64[D]")
    fest = _festival_days(holidays)
    if len(fest):
        nxt = np.searchsorted(fest, days, side="left")
        prev = np.searchsorted(fest, days, side="right") - 1
        far = np.timedelta64(365, "D")
        to_next = np.where(nxt < len(fest), fest[np.minimum(nxt, len(fest) - 1)] - days, far)
        since = np.where(prev >= 0, days - fest[np.maximum(prev, 0)], far)
        to_next = to_next.astype("timedelta64[D]").astype(int)
        since = since.astype("timedelta64[D]").astype(int)
    else:
        to_next = since = np.full(len(days), 365)
    out["festival"] = ((to_next == 0) | (since <= 1)).astype("int8")  # the day and 1 after
    out["days_to_festival"] = np.minimum(to_next, 60)
    out["days_since_festival"] = np.minimum(since, 60)
    return out


def build(
    hourly: pd.DataFrame,
    cities: pd.DataFrame,
    holidays: pd.DataFrame,
    horizon: int,
    weather: pd.DataFrame | None = None,
    with_target: bool = True,
    city_order: list[str] | None = None,
) -> pd.DataFrame:
    """Feature rows (index slug, ts=issue time) for one horizon.

    weather: target-hour weather source; defaults to the observed weather in
    `hourly` (training). Live, pass the weather forecast (slug, ts, ...).
    Only rows with a valid AQI at t are kept; with_target adds `target` and
    keeps only rows where it is known.
    """
    g = grid(hourly)
    X = history_features(g)
    X = X[X["aqi_lag0"].notna()]
    if weather is None:
        weather = g.reset_index()[["slug", "ts", *WEATHER, "wind_dir_deg"]]
    X = X.join(target_weather(X.index, weather, horizon))
    X = X.join(calendar_features(X.index, horizon, cities, holidays, city_order))
    if with_target:
        tgt = g["aqi"].groupby(level="slug", sort=False).shift(-horizon)
        X["target"] = tgt.reindex(X.index)
        X = X[X["target"].notna()]
    return X


def load_holidays(path: str = "data/holidays.csv") -> pd.DataFrame:
    return pd.read_csv(path)
