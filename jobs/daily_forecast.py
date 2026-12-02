"""Daily job (07:00 IST): score -> forecast -> daily rollup -> coverage -> export -> prune.

    uv run python jobs/daily_forecast.py [--no-export]

1. Score past forecasts whose target hour has passed (fills aqi_actual, abs_error).
2. Forecast +24h and +48h for every city with has_forecast, using the live model
   from the `models` release, the last 10 days of city hours and the latest
   weather forecast. Writes aq.fct_forecast with the band, confidence word and
   top-3 drivers.
3. Recompute fct_city_daily for the last 3 IST days, then each city's coverage.
4. Export recent city hours and days to the Parquet lake (`data` release).
5. Prune: city hours older than 90 days (only after a successful export) and
   raw rows older than 7 days.
Each step runs even if an earlier one failed; the job is 'partial' if any did.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from aqi import daily, db, lake, model, pipeline, places
from aqi import features as F
from aqi.aqi_calc import category
from aqi.config import settings
from aqi.ops import finish_job, start_job

MODELS_TAG = "models"
MODEL_DIR = Path("data/models")
HISTORY_DAYS = 10  # 7-day rolling mean + 48 h lags + slack
STALE_HOURS = 6  # a city whose latest valid hour is older than this gets no forecast


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def read_sql(sql: str, **params) -> pd.DataFrame:
    with db.engine().connect() as conn:
        return pd.read_sql(text(sql), conn, params=params)


# ---------- 1. score ----------


def score() -> int:
    with db.engine().begin() as conn:
        return conn.execute(
            text(
                """
                UPDATE aq.fct_forecast f SET
                  aqi_actual = h.aqi, category_actual = h.category,
                  abs_error = abs(h.aqi - f.aqi_pred), scored_at = now()
                FROM aq.fct_city_hourly h
                WHERE h.city_id = f.city_id AND h.ts = f.target_ts AND h.aqi_valid
                  AND f.scored_at IS NULL
                """
            )
        ).rowcount


# ---------- 2. forecast ----------


def live_bundle() -> model.Bundle | None:
    row = read_sql("SELECT model_version, hf_path FROM aq.ops_model WHERE is_live")
    if row.empty:
        return None
    asset = row["hf_path"].iloc[0]
    path = MODEL_DIR / asset
    if not path.exists():
        lake.download(MODELS_TAG, asset, MODEL_DIR)
    return model.Bundle.load(path)


def recent_hourly(days: int = HISTORY_DAYS) -> pd.DataFrame:
    return read_sql(
        f"""
        SELECT c.slug, h.ts, h.aqi, h.aqi_valid, h.pm25_ugm3,
               {", ".join("h." + c for c in pipeline.WEATHER_COLS)}
        FROM aq.fct_city_hourly h JOIN aq.dim_city c USING (city_id)
        WHERE h.ts >= now() - make_interval(days => :d)
        """,
        d=days,
    )


def weather_ahead() -> pd.DataFrame:
    """Each city's latest weather forecast, as (slug, ts, weather columns)."""
    return read_sql(
        f"""
        WITH latest AS (
          SELECT city_id, max(issued_at) AS issued_at
          FROM aq.fct_weather_forecast GROUP BY city_id
        )
        SELECT c.slug, w.target_ts AS ts,
               {", ".join("w." + c for c in pipeline.WEATHER_COLS)}
        FROM aq.fct_weather_forecast w
        JOIN latest l USING (city_id, issued_at)
        JOIN aq.dim_city c USING (city_id)
        """
    )


def live_accuracy() -> dict[tuple[str, int], float]:
    """Category hit rate per city and horizon over the last 30 days (10+ scored)."""
    df = read_sql(
        """
        SELECT c.slug, f.horizon_h,
               avg((f.category_pred = f.category_actual)::int) AS acc, count(*) AS n
        FROM aq.fct_forecast f JOIN aq.dim_city c USING (city_id)
        WHERE f.scored_at IS NOT NULL AND f.target_ts > now() - interval '30 days'
        GROUP BY c.slug, f.horizon_h
        """
    )
    df = df[df["n"] >= 10]
    return {(r.slug, int(r.horizon_h)): float(r.acc) for r in df.itertuples()}


def forecast_rows(
    bundle: model.Bundle,
    hourly: pd.DataFrame,
    cities: pd.DataFrame,
    weather: pd.DataFrame,
    now: pd.Timestamp,
    accuracy: dict[tuple[str, int], float],
) -> pd.DataFrame:
    """One row per eligible city and horizon, shaped like aq.fct_forecast (with slug)."""
    holidays = F.load_holidays()
    out = []
    for h in F.HORIZONS:
        X = F.build(
            hourly, cities, holidays, h, weather=weather, with_target=False,
            city_order=bundle.cities,
        )  # fmt: skip
        X = X.groupby(level="slug").tail(1)  # each city's latest valid hour
        ts = X.index.get_level_values("ts")
        X = X[ts >= now - pd.Timedelta(hours=STALE_HOURS)]
        if X.empty:
            continue
        pred = model.predict_frame(bundle.models[h], X).round().astype(int)
        why = model.drivers(bundle.models[h]["point"], X)
        fallback = bundle.city_accuracy(h)
        for (slug, t), p, d, now_aqi in zip(
            X.index, pred.itertuples(index=False), why, X["aqi_lag0"], strict=True
        ):
            acc = accuracy.get((slug, h), fallback.get(slug))
            out.append(
                {
                    "slug": slug,
                    "issued_at": now,
                    "horizon_h": h,
                    "target_ts": t + pd.Timedelta(hours=h),
                    "aqi_at_issue": int(now_aqi),
                    "aqi_pred": p.aqi_pred,
                    "aqi_lo": p.aqi_lo,
                    "aqi_hi": p.aqi_hi,
                    "category_pred": category(p.aqi_pred),
                    "confidence_word": model.confidence_word(p.aqi_pred, acc),
                    "drivers": d,
                    "model_version": bundle.version,
                }
            )
    return pd.DataFrame(out)


def forecast(now: pd.Timestamp) -> tuple[int, int]:
    """Returns (cities forecast, eligible cities)."""
    bundle = live_bundle()
    if bundle is None:
        raise RuntimeError("no live model yet: run the weekly retrain workflow first")
    cities = read_sql("SELECT city_id, slug, state, lat, lon, has_forecast FROM aq.dim_city")
    eligible = cities[cities["has_forecast"]]
    hourly = recent_hourly()
    hourly = hourly[hourly["slug"].isin(eligible["slug"])]
    rows = forecast_rows(bundle, hourly, cities, weather_ahead(), now, live_accuracy())
    if rows.empty:
        return 0, len(eligible)
    rows = rows.merge(cities[["slug", "city_id"]], on="slug").drop(columns=["slug"])
    db.upsert(rows, "fct_forecast", ["city_id", "issued_at", "horizon_h"])
    return int(rows["city_id"].nunique()), len(eligible)


# ---------- 3. daily rollup ----------


def rollup(days: int = 3) -> int:
    start = (pd.Timestamp.now(tz=F.IST).normalize() - pd.Timedelta(days=days)).tz_convert(UTC)
    cols = ", ".join(["city_id", "ts", "aqi", "aqi_valid", "main_pollutant", "pm25_ugm3",
                      "pm10_ugm3", *pipeline.WEATHER_COLS])  # fmt: skip
    h = read_sql(f"SELECT {cols} FROM aq.fct_city_hourly WHERE ts >= :s", s=start)
    d = daily.city_daily(h, key="city_id")
    n = db.upsert(d, "fct_city_daily", ["city_id", "day"])
    places.refresh_coverage()
    return n


# ---------- 4. export ----------


def export(root: Path = lake.LOCAL) -> int:
    """Append recent DB rows to the lake, starting where the lake ends. Returns files sent."""
    now = pd.Timestamp.now(tz="UTC")
    floor = now - pd.Timedelta(days=settings().hourly_retention_days - 1)
    months = pd.period_range(floor.tz_localize(None), now.tz_localize(None), freq="M")
    for m in months:
        lake.fetch(root, f"city_hourly.{m.year}-{m.month:02d}.parquet")
    have = [lake.lake_path(f"city_hourly.{m.year}-{m.month:02d}.parquet", root) for m in months]
    have = [p for p in have if p.exists()]
    lake_end = max((pd.read_parquet(p, columns=["ts"])["ts"].max() for p in have), default=None)
    since = max(floor, (lake_end - pd.Timedelta(hours=6)) if lake_end is not None else floor)

    cols = ", ".join("h." + c for c in pipeline.FACT_COLS if c != "city_id")
    hourly = read_sql(
        f"SELECT c.slug, {cols} FROM aq.fct_city_hourly h JOIN aq.dim_city c USING (city_id) "
        "WHERE h.ts >= :s",
        s=since,
    )
    days = read_sql(
        "SELECT c.slug, d.* FROM aq.fct_city_daily d JOIN aq.dim_city c USING (city_id) "
        "WHERE d.day >= :d",
        d=since.tz_convert(F.IST).date(),
    ).drop(columns=["city_id"])
    for y in sorted({d.year for d in days["day"]}):
        lake.fetch(root, f"city_daily.{y}.parquet")
    files = lake.write_city_hourly(hourly, root) + lake.write_city_daily(days, root)
    log(f"  export: {len(hourly):,} hours and {len(days):,} days since {since:%Y-%m-%d %H:%M}")
    return lake.publish(root, files)


# ---------- 5. prune ----------


def prune(exported: bool) -> dict:
    out = {}
    with db.engine().begin() as conn:
        for tbl in ("raw_pollution", "raw_weather"):
            out[tbl] = conn.execute(
                text(f"DELETE FROM aq.{tbl} WHERE fetched_at < now() - make_interval(days => :d)"),
                {"d": settings().raw_retention_days},
            ).rowcount
        if exported:
            out["fct_city_hourly"] = conn.execute(
                text("DELETE FROM aq.fct_city_hourly WHERE ts < now() - make_interval(days => :d)"),
                {"d": settings().hourly_retention_days},
            ).rowcount
    return out


# ---------- main ----------


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--no-export", action="store_true", help="skip the Parquet export and prune")
    a = p.parse_args()
    run_id = start_job("daily_forecast")
    now = pd.Timestamp.now(tz="UTC").floor("min")
    errors, result = [], {}

    def step(name, fn, *args):
        try:
            value = fn(*args)
            result[name] = value
            log(f"{name}: {value}")
            return value
        except Exception as exc:
            errors.append(f"{name}: {exc!r}")
            log(f"{name} FAILED: {exc!r}")
            return None

    step("scored", score)
    done = step("forecast", forecast, now)
    step("daily_rows", rollup)
    sent = None if a.no_export else step("exported_files", export)
    step("pruned", prune, sent is not None)

    ok, eligible = done if done else (0, 0)
    status = "failed" if done is None else ("partial" if errors else "success")
    finish_job(
        run_id, status, cities_ok=ok, cities_failed=eligible - ok,
        rows_written=ok * len(F.HORIZONS), error="; ".join(errors) or None,
    )  # fmt: skip
    print(json.dumps(result, default=str))
    if done is None:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
