"""Weekly job: retrain on the full Parquet history, promote only if no worse.

    uv run python jobs/weekly_retrain.py [--cities FILE --no-db] [--out DIR]

1. Download the hourly lake from the `data` release and the cities from the DB.
2. Train and evaluate both horizons (aqi.model.train), held-out test = last 45 days.
3. Gate: the new +24h model must beat persistence on the test window, and must be
   no worse than the live model scored on that same window. (The live model was
   trained on part of that window, so the comparison favours it: a new model
   only replaces it when clearly not worse.)
4. Upload the model and its report to the `models` release, register it in
   aq.ops_model, and make it live if it passed.
"""

from __future__ import annotations

import argparse
import os
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from aqi import db, lake, model
from aqi import features as F
from aqi.ops import finish_job, start_job

MODELS_TAG = "models"


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def live_mae(live: model.Bundle, hourly, cities, holidays) -> dict[int, float]:
    """The live model's MAE on the candidate's test window, per horizon."""
    out = {}
    for h in F.HORIZONS:
        X = model.dataset(hourly, cities, holidays, h, city_order=live.cities)
        test = model.split(X, h)["test"]
        out[h] = model.evaluate(live.models[h], test)["model"]["mae"]
    return out


def gate(b: model.Bundle, live: dict[int, float] | None) -> tuple[bool, str]:
    t = b.report["24"]["test"]
    new, persist = t["model"]["mae"], t["persistence"]["mae"]
    if new >= persist:
        return False, f"+24h MAE {new:.1f} does not beat persistence ({persist:.1f})"
    if live and new > live[24]:
        return False, f"+24h MAE {new:.1f} is worse than the live model ({live[24]:.1f})"
    return True, f"+24h MAE {new:.1f} (persistence {persist:.1f})"


def register(b: model.Bundle, asset: str, promote: bool) -> None:
    r24, r48 = b.report["24"]["test"], b.report["48"]["test"]
    with db.engine().begin() as conn:
        if promote:
            conn.execute(text("UPDATE aq.ops_model SET is_live = false WHERE is_live"))
        conn.execute(
            text(
                """
                INSERT INTO aq.ops_model (model_version, train_start, train_end, val_mae_24h,
                  val_mae_48h, baseline_mae_24h, val_category_acc_24h, hf_path, is_live)
                VALUES (:v, :s, :e, :m24, :m48, :b24, :c24, :path, :live)
                """
            ),
            {
                "v": b.version, "s": b.train_start, "e": b.train_end,
                "m24": r24["model"]["mae"], "m48": r48["model"]["mae"],
                "b24": r24["persistence"]["mae"], "c24": r24["model"]["category_acc"],
                "path": asset, "live": promote,
            },
        )  # fmt: skip


def current_live() -> model.Bundle | None:
    with db.engine().connect() as conn:
        asset = conn.execute(text("SELECT hf_path FROM aq.ops_model WHERE is_live")).scalar()
    if not asset:
        return None
    files = lake.download(MODELS_TAG, asset, Path("data/models"))
    return model.Bundle.load(files[0]) if files else None


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--cities", help="Parquet with slug, state, lat, lon (instead of the DB)")
    p.add_argument("--no-db", action="store_true", help="train and report only")
    p.add_argument("--out", default="data/models")
    a = p.parse_args()
    run_id = None if a.no_db else start_job("weekly_retrain")
    try:
        if not a.no_db:
            log(f"fetched {lake.fetch(pattern='city_hourly.*.parquet')} lake files")
        hourly = lake.read_city_hourly()
        if a.cities:
            cities = pd.read_parquet(a.cities)
        else:
            with db.engine().connect() as conn:
                cities = pd.read_sql("SELECT slug, state, lat, lon FROM aq.dim_city", conn)
        holidays = F.load_holidays()
        log(f"{len(hourly):,} city-hours, {hourly['slug'].nunique()} cities")

        version = datetime.now(UTC).strftime("%Y%m%d-%H%M")
        b = model.train(hourly, cities, holidays, version, log=log)
        live = None if a.no_db else current_live()
        lmae = live_mae(live, hourly, cities, holidays) if live else None
        ok, why = gate(b, lmae)
        log(("PROMOTE: " if ok else "KEEP CURRENT: ") + why)

        out = Path(a.out)
        asset = f"model-{version}.json.gz"
        report = model.report_markdown(b, lmae) + f"\n**Decision:** {why}\n"
        b.save(out / asset)
        (out / f"model-{version}.md").write_text(report)
        if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
            Path(summary).write_text(report)
        log(f"saved {out / asset}")

        if not a.no_db:
            lake.upload(
                MODELS_TAG, [out / asset, out / f"model-{version}.md"],
                "Models: AQI forecast", "Trained forecast models and their evaluation reports.",
            )  # fmt: skip
            register(b, asset, promote=ok)
            finish_job(run_id, "success", rows_written=1, error=None if ok else why)
    except Exception as exc:
        if run_id is not None:
            finish_job(run_id, "failed", error=repr(exc))
        raise


if __name__ == "__main__":
    main()
