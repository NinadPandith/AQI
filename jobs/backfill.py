"""One-off backfill: city-hour history from the OpenAQ archive + Open-Meteo weather.

    uv run python jobs/backfill.py --since 2025-02-01 [--until 2026-12-01]
                                   [--stations 10] [--workers 32] [--no-db] [--publish]

Steps:
1. Station list from OpenAQ -> city slugs (no database needed).
2. Download every station-day file from the archive in parallel; each
   station-month is cached under data/cache/station_hourly/ so a rerun resumes.
3. Per city: clean, median across stations, fill gaps <= 3 h, CPCB AQI.
4. Weather history per city from Open-Meteo (archive + recent days).
5. Write Parquet to data/lake (city_hourly by month, city_daily by year).
6. With a database: sync cities, load the last 90 days of hours and all days,
   and update each city's data coverage. With --publish: upload the lake to the
   repo's `data` GitHub release.
"""

from __future__ import annotations

import argparse
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pandas as pd
from sqlalchemy import text

from aqi import aqi_calc, clean, daily, db, lake, pipeline, places
from aqi.config import settings
from aqi.sources import openaq, openmeteo
from aqi.sources import openaq_archive as arc

CACHE = Path("data/cache/station_hourly")
WEATHER_LAG_DAYS = 6  # Open-Meteo's archive trails real time by a few days


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


# ---------- 1-2. stations and downloads ----------


def station_month(
    client: httpx.Client, station: pd.Series, year: int, month: int, start: date, end: date
) -> pd.DataFrame:
    path = CACHE / station["station_id"].replace(":", "_") / f"{year}-{month:02d}.parquet"
    this_month = (year, month) == (date.today().year, date.today().month)
    if path.exists() and not this_month:
        return pd.read_parquet(path)
    keys = arc.list_keys(client, arc.month_prefix(int(station["openaq_id"]), year, month))
    keep = []
    for k in keys:
        d = datetime.strptime(k.rsplit("-", 1)[1][:8], "%Y%m%d").date()
        if start <= d <= end:
            keep.append(k)
    frames = [arc.parse_day(arc.fetch_day(client, k)) for k in keep]
    frames = [f for f in frames if len(f)]
    raw = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    hours = arc.to_station_hours(raw, station["station_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    hours.to_parquet(path, index=False)
    return hours


def download(stations: pd.DataFrame, start: date, end: date, workers: int) -> None:
    jobs = [
        (st, y, m) for _, st in stations.iterrows() for (y, m) in arc.months_between(start, end)
    ]
    log(f"downloading {len(jobs)} station-months with {workers} workers")
    done, failed, t0 = 0, 0, time.monotonic()
    limits = httpx.Limits(max_connections=workers, max_keepalive_connections=workers)
    with (
        httpx.Client(timeout=httpx.Timeout(60.0, connect=20.0), limits=limits) as client,
        ThreadPoolExecutor(max_workers=workers) as pool,
    ):
        futs = {pool.submit(station_month, client, st, y, m, start, end): st for st, y, m in jobs}
        for fut in as_completed(futs):
            try:
                fut.result()
            except Exception as exc:
                failed += 1
                if failed <= 5:
                    log(f"  failed {futs[fut]['station_id']}: {exc!r}")
            done += 1
            if done % 500 == 0 or done == len(jobs):
                rate = done / max(time.monotonic() - t0, 1)
                log(f"  {done}/{len(jobs)} station-months ({rate:.1f}/s), {failed} failed")


# ---------- 3. city AQI ----------


def city_series(slug: str, station_ids: list[str]) -> pd.DataFrame:
    frames = []
    for sid in station_ids:
        for f in sorted((CACHE / sid.replace(":", "_")).glob("*.parquet")):
            df = pd.read_parquet(f)
            if len(df):
                frames.append(df)
    if not frames:
        return pd.DataFrame()
    st = pd.concat(frames, ignore_index=True)
    st["city_id"] = 0  # placeholder; cities are keyed by slug in the lake
    for col in pipeline.RAW_COLS:
        if col not in st:
            st[col] = float("nan")
    st = clean.drop_impossible(st)
    med = clean.city_median(st).drop(columns=["city_id"])
    med = med.set_index("ts").sort_index()
    filled = clean.fill_small_gaps(med)
    filled["station_count"] = filled["station_count"].fillna(0).astype("int16")
    out = aqi_calc.compute(filled).rename_axis("ts").reset_index()
    out.insert(0, "slug", slug)
    return out


# ---------- 4. weather ----------


WEATHER_CACHE = Path("data/cache/weather")


def weather_for(cities: pd.DataFrame, start: date, end: date) -> pd.DataFrame:
    """Weather history per city, cached per city so reruns only fetch what's missing.

    Open-Meteo's free tier limits calls per IP per day, and long date ranges count
    as many calls. So cities are fetched one at a time with a pause, and after 3
    refusals in a row the job stops asking and carries on with what it has.
    """
    arch_end = min(end, date.today() - timedelta(days=WEATHER_LAG_DAYS))
    WEATHER_CACHE.mkdir(parents=True, exist_ok=True)
    frames, fetched, refused = [], 0, 0
    for r in cities.itertuples():
        path = WEATHER_CACHE / f"{r.slug}.parquet"
        if path.exists():
            cached = pd.read_parquet(path)
            if len(cached) and cached["ts"].min() <= pd.Timestamp(start, tz="UTC") + pd.Timedelta(
                hours=6
            ):
                frames.append(cached)
                continue
        if refused >= 3 or start > arch_end:
            continue
        try:
            _, w = openmeteo.weather_history(
                [openmeteo.City(0, r.lat, r.lon)], start.isoformat(), arch_end.isoformat()
            )
        except Exception as exc:
            refused += 1
            log(f"  weather refused for {r.slug} ({refused} in a row): {type(exc).__name__}")
            time.sleep(20)
            continue
        refused = 0
        w = w.drop(columns=["city_id"]).assign(slug=r.slug)
        w.to_parquet(path, index=False)
        frames.append(w)
        fetched += 1
        time.sleep(1.5)
    have = sum(1 for _ in WEATHER_CACHE.glob("*.parquet"))
    log(f"  weather history: {fetched} fetched now, {have}/{len(cities)} cities cached")

    try:  # the last few days, which the archive doesn't have yet
        objs = [openmeteo.City(i, r.lat, r.lon) for i, r in enumerate(cities.itertuples())]
        _, recent = openmeteo.weather(objs, past_days=WEATHER_LAG_DAYS + 2, forecast_days=1)
        recent["slug"] = recent.pop("city_id").map(dict(enumerate(cities["slug"])))
        frames.append(recent)
    except Exception as exc:
        log(f"  recent weather skipped: {type(exc).__name__}")
    if not frames:
        return pd.DataFrame(columns=["slug", "ts", *pipeline.WEATHER_COLS])
    w = pd.concat(frames, ignore_index=True)
    return w.drop_duplicates(["slug", "ts"], keep="first")


# ---------- 6. database ----------


def load_db(hourly: pd.DataFrame, days: pd.DataFrame, stations: pd.DataFrame) -> None:
    places.sync(stations, source="openaq")
    with db.engine().connect() as conn:
        ids = pd.read_sql("SELECT city_id, slug FROM aq.dim_city", conn)
    since = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=settings().hourly_retention_days)
    recent = hourly[pd.to_datetime(hourly["ts"], utc=True) >= since].merge(ids, on="slug")
    n = db.upsert(recent.reindex(columns=pipeline.FACT_COLS), "fct_city_hourly", ["city_id", "ts"])
    log(f"loaded {n} city-hours (last {settings().hourly_retention_days} days)")
    d = days.merge(ids, on="slug").drop(columns=["slug"])
    n = db.upsert(d, "fct_city_daily", ["city_id", "day"])
    log(f"loaded {n} city-days")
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


# ---------- main ----------


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--since", default="2025-02-01")
    p.add_argument("--until", default=date.today().isoformat())
    p.add_argument("--stations", type=int, help="only the first N stations (testing)")
    p.add_argument("--workers", type=int, default=32)
    p.add_argument("--no-db", action="store_true", help="write Parquet only")
    p.add_argument("--publish", action="store_true", help="upload the lake to the GitHub release")
    a = p.parse_args()
    start, end = date.fromisoformat(a.since), date.fromisoformat(a.until)

    with openaq.Client() as client:
        locs = list(client.locations())
    since = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    stations = openaq.stations_frame(locs, active_since=since)
    if a.stations:
        stations = stations.head(a.stations)
    stations, cities = places.with_slugs(stations)
    log(f"{len(stations)} stations in {len(cities)} cities, {start} to {end}")

    download(stations, start, end, a.workers)

    log("computing city AQI")
    per_city = []
    for slug, g in stations.groupby("slug"):
        s = city_series(slug, g["station_id"].tolist())
        if len(s):
            per_city.append(s)
    hourly = pd.concat(per_city, ignore_index=True)
    lo = pd.Timestamp(start, tz="UTC")
    hi = pd.Timestamp(end + timedelta(days=1), tz="UTC")
    hourly = hourly[(hourly["ts"] >= lo) & (hourly["ts"] < hi)]
    log(f"{len(hourly):,} city-hours, {hourly['aqi_valid'].mean():.0%} with a valid AQI")

    log("fetching weather history")
    weather = weather_for(cities[cities["slug"].isin(hourly["slug"].unique())], start, end)
    hourly = hourly.drop(columns=pipeline.WEATHER_COLS, errors="ignore").merge(
        weather[["slug", "ts", *pipeline.WEATHER_COLS]], on=["slug", "ts"], how="left"
    )
    log(f"weather matched for {hourly['temp_c'].notna().mean():.0%} of hours")

    days = daily.city_daily(hourly)
    lake.write_city_hourly(hourly)
    lake.write_city_daily(days)
    log(f"wrote lake: {len(days):,} city-days")

    if not a.no_db:
        load_db(hourly, days, stations)
    if a.publish:
        log(f"published {lake.publish()} files to the '{lake.RELEASE_TAG}' release")
    log("done")


if __name__ == "__main__":
    main()
