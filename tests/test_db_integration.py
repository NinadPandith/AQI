"""Runs only when TEST_DATABASE_URL points at a Postgres loaded with sql/schema.sql."""

import os

import pandas as pd
import pytest

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture
def dbmod(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", URL)
    from aqi import config, db

    config.settings.cache_clear()
    db.engine.cache_clear()
    db.table.cache_clear()
    return db


def test_sync_is_idempotent_and_links_stations(dbmod):
    from aqi import places

    stations = pd.DataFrame(
        {
            "station_id": ["t:a", "t:b", "t:c", "t:d"],
            "name": ["A", "B", "C", "D"],
            "city": ["Testpur", "Testpur", "Otherabad", None],
            "state": ["Test State", "Test State", None, None],
            "lat": [10.0, 12.0, 30.0, 1.0],
            "lon": [20.0, 22.0, 40.0, 1.0],
        }
    )
    first = places.sync(stations, source="openaq")
    second = places.sync(stations, source="openaq")  # rerun is safe
    assert len(first) == len(second) == 3  # station without a city is skipped
    with dbmod.engine().connect() as conn:
        city = pd.read_sql(
            "SELECT lat, station_count, state FROM aq.dim_city WHERE slug = 'testpur'", conn
        )
        other = pd.read_sql("SELECT state FROM aq.dim_city WHERE slug = 'otherabad'", conn)
    assert city.loc[0, "lat"] == pytest.approx(11.0)
    assert city.loc[0, "station_count"] == 2
    assert other.loc[0, "state"] == "Unknown"
