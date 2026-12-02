"""Postgres access: engine and idempotent upserts."""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache

import pandas as pd
from sqlalchemy import Engine, MetaData, Table, create_engine
from sqlalchemy.dialects.postgresql import insert

from aqi.config import settings

SCHEMA = "aq"


@lru_cache
def engine() -> Engine:
    url = settings().database_url
    if url is None:
        raise RuntimeError("DATABASE_URL is not set")
    dsn = url.get_secret_value().replace("postgres://", "postgresql+psycopg://", 1)
    dsn = dsn.replace("postgresql://", "postgresql+psycopg://", 1)
    return create_engine(dsn, pool_pre_ping=True)


@lru_cache
def table(name: str) -> Table:
    return Table(name, MetaData(schema=SCHEMA), autoload_with=engine())


def _records(df: pd.DataFrame) -> list[dict]:
    clean = df.astype(object).where(pd.notna(df), None)
    return clean.to_dict(orient="records")


MAX_PARAMS = 60_000  # Postgres allows at most 65,535 bind parameters per statement


def upsert(df: pd.DataFrame, name: str, keys: Sequence[str], chunk: int = 5000) -> int:
    """INSERT ... ON CONFLICT (keys) DO UPDATE for every row. Returns rows sent."""
    if df.empty:
        return 0
    tbl = table(name)
    cols = [c for c in df.columns if c in tbl.c]
    rows = _records(df[cols])
    chunk = max(1, min(chunk, MAX_PARAMS // len(cols)))
    with engine().begin() as conn:
        for i in range(0, len(rows), chunk):
            stmt = insert(tbl).values(rows[i : i + chunk])
            update = {c: stmt.excluded[c] for c in cols if c not in keys}
            stmt = (
                stmt.on_conflict_do_update(index_elements=list(keys), set_=update)
                if update
                else stmt.on_conflict_do_nothing(index_elements=list(keys))
            )
            conn.execute(stmt)
    return len(rows)
