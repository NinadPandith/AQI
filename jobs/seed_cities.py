"""Build dim_station and dim_city from the live CPCB station list.

Run once on Day 1, then again whenever stations are added:

    uv run python jobs/seed_cities.py
"""

from __future__ import annotations

import pandas as pd

from aqi import db
from aqi.sources import cpcb


def stations_frame(readings: list[cpcb.Reading]) -> pd.DataFrame:
    rows = {
        cpcb.station_id(r.state, r.city, r.station): {
            "state": r.state,
            "city": r.city,
            "station": r.station,
            "lat": r.lat,
            "lon": r.lon,
        }
        for r in readings
    }
    df = pd.DataFrame.from_dict(rows, orient="index").rename_axis("station_id").reset_index()
    return df


def cities_frame(stations: pd.DataFrame) -> pd.DataFrame:
    """One row per city; centre = mean of its stations' coordinates."""
    cities = (
        stations.dropna(subset=["lat", "lon"])
        .groupby(["state", "city"], as_index=False)
        .agg(lat=("lat", "mean"), lon=("lon", "mean"), station_count=("station_id", "nunique"))
        .rename(columns={"city": "name"})
    )
    # Two states can share a city name: add the state to the slug only when needed.
    dup = cities["name"].duplicated(keep=False)
    cities["slug"] = [
        cpcb.slugify(f"{n} {s}" if d else n)
        for n, s, d in zip(cities["name"], cities["state"], dup, strict=True)
    ]
    return cities


def seed(readings: list[cpcb.Reading]) -> tuple[int, int]:
    """Upsert cities, then stations linked to their city_id."""
    stations = stations_frame(readings)
    cities = cities_frame(stations)
    db.upsert(cities, "dim_city", keys=["slug"])
    with db.engine().connect() as conn:
        ids = pd.read_sql("SELECT city_id, name AS city, state FROM aq.dim_city", conn)
    linked = stations.merge(ids, on=["city", "state"], how="inner")
    linked = linked.rename(columns={"station": "name"}).assign(source="cpcb", is_active=True)
    db.upsert(
        linked[["station_id", "city_id", "name", "lat", "lon", "source", "is_active"]],
        "dim_station",
        keys=["station_id"],
    )
    return len(cities), len(linked)


def main() -> None:
    pages = list(cpcb.fetch_pages())
    n_cities, n_stations = seed(cpcb.readings(pages))
    print(f"{n_cities} cities, {n_stations} stations")


if __name__ == "__main__":
    main()
