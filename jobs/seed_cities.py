"""Build dim_city and dim_station from the OpenAQ station list.

The hourly job also does this on every run, so new stations appear on their own.
Run once on Day 1 to check the city list before the first ingestion:

    uv run python jobs/seed_cities.py
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from aqi import places
from aqi.sources import openaq


def main() -> None:
    since = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    with openaq.Client() as client:
        stations = openaq.stations_frame(list(client.locations()), active_since=since)
    linked = places.sync(stations, source="openaq")
    print(f"{linked['city_id'].nunique()} cities, {len(linked)} stations")


if __name__ == "__main__":
    main()
