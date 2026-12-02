"""Open-Meteo: observed + forecast weather, and modelled air quality (no key).

Many cities go in one request (comma-separated coordinates); the API answers
with a list, one object per coordinate, in the same order.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import httpx
import pandas as pd
from tenacity import retry, stop_after_attempt, wait_exponential

WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
BATCH = 25  # smaller requests answer faster and time out less
TIMEOUT = httpx.Timeout(90.0, connect=30.0)

# Open-Meteo variable -> our column
WEATHER_VARS = {
    "temperature_2m": "temp_c",
    "relative_humidity_2m": "rh_pct",
    "wind_speed_10m": "wind_kmh",
    "wind_direction_10m": "wind_dir_deg",
    "precipitation": "rain_mm",
    "boundary_layer_height": "blh_m",
}
AIR_VARS = {
    "pm2_5": "pm25_ugm3",
    "pm10": "pm10_ugm3",
    "nitrogen_dioxide": "no2_ugm3",
    "sulphur_dioxide": "so2_ugm3",
    "ozone": "o3_ugm3",
    "carbon_monoxide": "co_mgm3",  # API returns µg/m³; converted below
    "ammonia": "nh3_ugm3",
}


@dataclass(frozen=True)
class City:
    city_id: int
    lat: float
    lon: float


@retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=3, max=60), reraise=True)
def _get(client: httpx.Client, url: str, params: dict) -> list[dict]:
    resp = client.get(url, params=params)
    resp.raise_for_status()
    body = resp.json()
    return body if isinstance(body, list) else [body]


def _frames(cities: Sequence[City], bodies: list[dict], mapping: dict[str, str]) -> pd.DataFrame:
    out = []
    for city, body in zip(cities, bodies, strict=True):
        hourly = body["hourly"]
        df = pd.DataFrame(
            {
                col: pd.to_numeric(pd.Series(hourly.get(var)), errors="coerce")
                for var, col in mapping.items()
            }
        )
        df["ts"] = pd.to_datetime(hourly["time"]).tz_localize("UTC")
        df["city_id"] = city.city_id
        out.append(df)
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def _fetch(
    url: str, cities: Sequence[City], mapping: dict[str, str], extra: dict
) -> tuple[list[dict], pd.DataFrame]:
    raw, frames = [], []
    with httpx.Client(timeout=TIMEOUT) as client:
        for i in range(0, len(cities), BATCH):
            chunk = cities[i : i + BATCH]
            params = {
                "latitude": ",".join(f"{c.lat:.4f}" for c in chunk),
                "longitude": ",".join(f"{c.lon:.4f}" for c in chunk),
                "hourly": ",".join(mapping),
                "timezone": "UTC",
                **extra,
            }
            bodies = _get(client, url, params)
            raw.extend(bodies)
            frames.append(_frames(chunk, bodies, mapping))
    return raw, pd.concat(frames, ignore_index=True)


def weather(
    cities: Sequence[City], past_days: int = 1, forecast_days: int = 3
) -> tuple[list[dict], pd.DataFrame]:
    """Observed (past) and forecast (future) hourly weather per city."""
    return _fetch(
        WEATHER_URL,
        cities,
        WEATHER_VARS,
        {"past_days": past_days, "forecast_days": forecast_days},
    )


def weather_history(
    cities: Sequence[City], start: str, end: str
) -> tuple[list[dict], pd.DataFrame]:
    """Historical hourly weather (YYYY-MM-DD dates) for the backfill."""
    return _fetch(ARCHIVE_URL, cities, WEATHER_VARS, {"start_date": start, "end_date": end})


def air_quality(
    cities: Sequence[City], start: str | None = None, end: str | None = None, past_days: int = 1
) -> tuple[list[dict], pd.DataFrame]:
    """Modelled hourly pollutants (CAMS), used to fill history gaps in the backfill."""
    extra = (
        {"start_date": start, "end_date": end}
        if start
        else {"past_days": past_days, "forecast_days": 1}
    )
    raw, df = _fetch(AIR_URL, cities, AIR_VARS, extra)
    if "co_mgm3" in df:
        df["co_mgm3"] = df["co_mgm3"] / 1000  # µg/m³ -> mg/m³
    return raw, df
