"""Job bookkeeping shared by every scheduled job (aq.ops_job_run)."""

from __future__ import annotations

import os

from sqlalchemy import text

from aqi import db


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
