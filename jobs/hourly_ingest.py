"""Hourly job: stations -> latest readings -> city AQI -> fct_city_hourly.

    uv run python jobs/hourly_ingest.py [--limit N]

Steps:
1. Fetch the India station list from OpenAQ (1 request) and sync cities/stations.
2. Fetch each active station's latest readings (throttled to the rate limit).
   One station failing never stops the run.
3. Save a trimmed copy of the raw readings to raw_pollution.
4. Median per city and hour, then AQI with the last 30 hours as context.
5. Fetch observed weather + 72h forecast from Open-Meteo for every city.
6. Upsert fct_city_hourly (last `refetch_hours` hours) and fct_weather_forecast.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime, timedelta

import pandas as pd
from sqlalchemy import text

from aqi import db, pipeline, places
from aqi.config import settings
from aqi.sources import openaq, openmeteo


def start_job(name: str) -> int:
    with db.engine().begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO aq.ops_job_run (job, status) VALUES (:j, 'running') RETURNING run_id"
            ),
            {"j": name},
        ).scalar_one()


def finish_job(run_id: int, status: str, **fields) -> None:
    url = None
    if os.environ.get("GITHUB_RUN_ID"):
        url = (
            f"{os.environ.get('GITHUB_SERVER_URL')}/{os.environ.get('GITHUB_REPOSITORY')}"
            f"/actions/runs/{os.environ['GITHUB_RUN_ID']}"
        )
    with db.engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE aq.ops_job_run SET finished_at = now(), status = :s, "
                "cities_ok = :ok, cities_failed = :bad, rows_written = :rows, "
                "error = :err, gh_run_url = :url WHERE run_id = :id"
            ),
            {
                "s": status,
                "ok": fields.get("cities_ok"),
                "bad": fields.get("cities_failed"),
                "rows": fields.get("rows_written"),
                "err": (fields.get("error") or "")[:500] or None,
                "url": url,
                "id": run_id,
            },
        )


def load_history(since: datetime) -> pd.DataFrame:
    cols = ", ".join(["city_id", "ts", *pipeline.RAW_COLS, "station_count"])
    with db.engine().connect() as conn:
        return pd.read_sql(
            text(f"SELECT {cols} FROM aq.fct_city_hourly WHERE ts >= :since"),
            conn,
            params={"since": since},
        )


def run(limit: int | None = None) -> dict:
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    errors: list[str] = []
    with openaq.Client() as client:
        locations = list(client.locations())
        active_since = (now - timedelta(days=3)).isoformat()
        stations = openaq.stations_frame(locations, active_since=active_since)
        linked = places.sync(stations, source="openaq")
        if limit:
            linked = linked.head(limit)

        frames, trimmed = [], []
        for _, st in linked.iterrows():
            try:
                latest = client.latest(int(st["openaq_id"]))
            except Exception as exc:  # one station never stops the run
                errors.append(f"{st['station_id']}: {exc}")
                continue
            trimmed.append(
                {
                    "s": st["station_id"],
                    "r": [
                        [r["sensorsId"], r["value"], r["datetime"]["utc"]]
                        for r in latest.get("results", [])
                    ],
                }
            )
            frames.append(openaq.readings_frame(st, latest))

    frames = [f for f in frames if len(f)]
    if not frames:
        raise RuntimeError("no readings from any station")
    readings = pd.concat(frames, ignore_index=True)
    readings = readings[readings["ts"] >= pd.Timestamp(now - timedelta(hours=24))]
    with db.engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO aq.raw_pollution (source, request_key, payload) "
                "VALUES ('openaq', :k, CAST(:p AS jsonb))"
            ),
            {"k": f"latest:{now.isoformat()}", "p": json.dumps(trimmed)},
        )

    city_new = pipeline.station_to_city(readings, linked)

    cities = places.city_list()
    if limit:
        cities = cities[cities["city_id"].isin(linked["city_id"])]
    observed, future, weather_error = fetch_weather(cities, now)
    if weather_error:
        errors.append(weather_error)

    write_from = pd.Timestamp(now - timedelta(hours=settings().refetch_hours))
    history = load_history(now - timedelta(hours=pipeline.HISTORY_HOURS + 6))
    facts = pipeline.city_hours(history, city_new, observed, write_from)
    rows = db.upsert(facts, "fct_city_hourly", keys=["city_id", "ts"])
    db.upsert(future, "fct_weather_forecast", keys=["city_id", "issued_at", "target_ts"])

    return {
        "cities_ok": int(city_new["city_id"].nunique()),
        "cities_failed": int(cities["city_id"].nunique() - city_new["city_id"].nunique()),
        "rows_written": rows,
        "error": "; ".join(errors[:5]) or None,
        "stations_failed": len(errors),
    }


def fetch_weather(
    cities: pd.DataFrame, now: datetime
) -> tuple[pd.DataFrame, pd.DataFrame, str | None]:
    """Observed and forecast weather. A weather outage never loses the pollution data:
    on failure both frames are empty and the error is returned for the job log."""
    city_objs = [openmeteo.City(r.city_id, r.lat, r.lon) for r in cities.itertuples()]
    try:
        _, weather = openmeteo.weather(city_objs, past_days=2, forecast_days=3)
    except Exception as exc:
        return pd.DataFrame(), pd.DataFrame(), f"weather: {exc!r}"
    observed = weather[weather["ts"] <= pd.Timestamp(now)]
    future = weather[weather["ts"] > pd.Timestamp(now)].assign(issued_at=pd.Timestamp(now))
    return observed, future.rename(columns={"ts": "target_ts"}), None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="only the first N stations (for testing)")
    args = parser.parse_args()
    run_id = start_job("hourly_ingest")
    try:
        result = run(args.limit)
    except Exception as exc:
        finish_job(run_id, "failed", error=repr(exc))
        raise
    status = "partial" if result["stations_failed"] else "success"
    finish_job(run_id, status, **result)
    print(json.dumps(result, default=str))
    sys.exit(0)


if __name__ == "__main__":
    main()
