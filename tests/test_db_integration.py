"""Runs only when TEST_DATABASE_URL points at a Postgres loaded with sql/schema.sql."""

import os
import sys
from pathlib import Path

import pandas as pd
import pytest

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture
def seeded(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", URL)
    from aqi import config, db

    config.settings.cache_clear()
    db.engine.cache_clear()
    db.table.cache_clear()
    sys.path.insert(0, str(Path(__file__).parents[1] / "jobs"))
    import seed_cities

    return db, seed_cities


def _reading(city, station, lat, lon, state="Test_State"):
    from aqi.sources.cpcb import parse_record

    return parse_record(
        {
            "state": state,
            "city": city,
            "station": station,
            "last_update": "02-12-2026 10:00:00",
            "latitude": str(lat),
            "longitude": str(lon),
            "pollutant_id": "PM2.5",
            "avg_value": "100",
        }
    )


def test_seed_is_idempotent_and_links_stations(seeded):
    db, seed_cities = seeded
    readings = [
        _reading("Testpur", "Station A", 10.0, 20.0),
        _reading("Testpur", "Station B", 12.0, 22.0),
        _reading("Otherabad", "Station C", 30.0, 40.0),
    ]
    assert seed_cities.seed(readings) == (2, 3)
    assert seed_cities.seed(readings) == (2, 3)  # rerun is safe
    with db.engine().connect() as conn:
        city = pd.read_sql(
            "SELECT lat, lon, station_count FROM aq.dim_city WHERE slug = 'testpur'", conn
        )
        n = pd.read_sql(
            "SELECT count(*) AS n FROM aq.dim_station s JOIN aq.dim_city c USING (city_id) "
            "WHERE c.slug IN ('testpur', 'otherabad')",
            conn,
        )
    assert city.loc[0, "lat"] == pytest.approx(11.0)
    assert city.loc[0, "station_count"] == 2
    assert n.loc[0, "n"] == 3
