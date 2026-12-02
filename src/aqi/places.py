"""Cities and stations: build them from the station list and keep them in sync."""

from __future__ import annotations

import re

import pandas as pd
from sqlalchemy import text

from aqi import db
from aqi.config import settings

UNKNOWN_STATE = "Unknown"


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _keyed(stations: pd.DataFrame) -> pd.DataFrame:
    """Stations with a city, a filled state and a spelling-proof city key."""
    st = stations.dropna(subset=["city", "lat", "lon"]).copy()
    st["city"] = st["city"].str.strip()
    st["state"] = st["state"].fillna(UNKNOWN_STATE)
    st["city_key"] = st["city"].map(slugify)
    return st[st["city_key"] != ""]


def cities_frame(stations: pd.DataFrame) -> pd.DataFrame:
    """One row per city; centre = mean of its stations' coordinates.

    Spellings that slugify the same ("Pimpri Chinchwad" / "Pimpri-Chinchwad")
    are one city, shown under the most common spelling. A city name found in
    two states gets the state in its slug.
    """
    st = _keyed(stations)
    cities = st.groupby(["city_key", "state"], as_index=False).agg(
        name=("city", lambda s: s.mode().iloc[0]),
        lat=("lat", "mean"),
        lon=("lon", "mean"),
        station_count=("station_id", "nunique"),
    )
    dup = cities["city_key"].duplicated(keep=False)
    cities["slug"] = [
        slugify(f"{k} {s}") if d else k
        for k, s, d in zip(cities["city_key"], cities["state"], dup, strict=True)
    ]
    return cities.drop(columns=["city_key"])


def with_slugs(stations: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(stations with their city slug, cities) without touching the database."""
    cities = cities_frame(stations)
    keyed = cities.assign(city_key=cities["name"].map(slugify))
    st = _keyed(stations).merge(keyed[["city_key", "state", "slug"]], on=["city_key", "state"])
    return st, cities


def sync(stations: pd.DataFrame, source: str) -> pd.DataFrame:
    """Upsert cities and stations. Returns stations with their city_id."""
    cities = cities_frame(stations)
    db.upsert(cities, "dim_city", keys=["slug"])
    with db.engine().connect() as conn:
        ids = pd.read_sql("SELECT city_id, name, state FROM aq.dim_city", conn)
    ids["city_key"] = ids["name"].map(slugify)
    linked = _keyed(stations).merge(ids[["city_id", "city_key", "state"]], on=["city_key", "state"])
    dim = linked.assign(source=source, is_active=True)[
        ["station_id", "city_id", "name", "lat", "lon", "source", "is_active"]
    ]
    db.upsert(dim, "dim_station", keys=["station_id"])
    return linked


def city_list() -> pd.DataFrame:
    with db.engine().connect() as conn:
        return pd.read_sql("SELECT city_id, slug, name, lat, lon FROM aq.dim_city", conn)


def refresh_coverage() -> None:
    """Recompute each city's valid days, 90-day coverage and forecast eligibility."""
    with db.engine().begin() as conn:
        conn.execute(
            text(
                """
                UPDATE aq.dim_city c SET
                  valid_days = s.valid_days,
                  coverage_score = s.coverage,
                  has_forecast = s.valid_days >= :min_days,
                  updated_at = now()
                FROM (
                  SELECT city_id,
                         count(*) FILTER (WHERE valid_hours >= 16) AS valid_days,
                         avg(valid_hours) FILTER (WHERE day > current_date - 90) / 24.0
                           AS coverage
                  FROM aq.fct_city_daily
                  GROUP BY city_id
                ) s
                WHERE s.city_id = c.city_id
                """
            ),
            {"min_days": settings().min_forecast_days},
        )
