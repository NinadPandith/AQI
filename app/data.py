"""Read-only data access for the dashboard (app_reader role, aq.v_* views + dim_city).

Every query is cached (10 min; the map 30 min; freshness 1 min). The last good
result of each query is also kept in memory, so if the database goes down the
app shows that snapshot with a notice instead of an error page.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

import pandas as pd
import streamlit as st
from sqlalchemy import create_engine, text

PAGE_TTL = 600
MAP_TTL = 1800
FRESH_TTL = 60


class DataUnavailable(Exception):
    """The database can't be reached and there's no saved snapshot."""


@st.cache_resource
def _engine():
    url = os.environ.get("APP_DATABASE_URL")
    if not url:
        try:
            url = st.secrets["APP_DATABASE_URL"]
        except Exception:
            url = None
    if not url:
        raise DataUnavailable("APP_DATABASE_URL is not set")
    url = url.replace("postgres://", "postgresql+psycopg://", 1)
    url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return create_engine(url, pool_pre_ping=True, pool_size=2, max_overflow=2)


@st.cache_resource
def _snapshots() -> dict:
    return {}


def _run(sql: str, params: dict) -> pd.DataFrame:
    with _engine().connect() as conn:
        return pd.read_sql(text(sql), conn, params=params)


@st.cache_data(ttl=PAGE_TTL, show_spinner=False)
def _q_page(sql: str, params: tuple) -> pd.DataFrame:
    return _run(sql, dict(params))


@st.cache_data(ttl=MAP_TTL, show_spinner=False)
def _q_map(sql: str, params: tuple) -> pd.DataFrame:
    return _run(sql, dict(params))


@st.cache_data(ttl=FRESH_TTL, show_spinner=False)
def _q_fresh(sql: str, params: tuple) -> pd.DataFrame:
    return _run(sql, dict(params))


def query(sql: str, ttl: str = "page", **params) -> pd.DataFrame:
    """Cached query; on failure, the last good result (and a flag in session state)."""
    fn = {"page": _q_page, "map": _q_map, "fresh": _q_fresh}[ttl]
    items = tuple(sorted(params.items()))
    key = (sql, items)
    snaps = _snapshots()
    try:
        df = fn(sql, items)
    except Exception as exc:
        if key in snaps:
            st.session_state["snapshot_from"] = snaps[key][0]
            return snaps[key][1].copy()
        raise DataUnavailable(str(exc)) from exc
    snaps[key] = (datetime.now(UTC), df)
    return df.copy()


def retry() -> None:
    st.cache_data.clear()
    st.session_state.pop("snapshot_from", None)


# ---------- queries ----------


def cities() -> pd.DataFrame:
    return query(
        "SELECT slug, name, state, lat, lon, station_count, valid_days, coverage_score, "
        "has_forecast FROM aq.dim_city ORDER BY name",
        ttl="map",
    )


def latest() -> pd.DataFrame:
    df = query("SELECT * FROM aq.v_city_latest", ttl="map")
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    return df


def freshness() -> pd.Series | None:
    df = query("SELECT * FROM aq.v_data_freshness", ttl="fresh")
    return None if df.empty or pd.isna(df["latest_ts"].iloc[0]) else df.iloc[0]


def hourly(slug: str, days: int) -> pd.DataFrame:
    df = query(
        "SELECT * FROM aq.v_city_hourly_recent WHERE slug = :slug "
        "AND ts > now() - make_interval(days => :days) ORDER BY ts",
        slug=slug,
        days=days,
    )
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    return df


def daily(slugs: list[str], days: int | None) -> pd.DataFrame:
    if not slugs:
        return pd.DataFrame()
    df = query(
        "SELECT * FROM aq.v_city_daily WHERE slug = ANY(string_to_array(:slugs, ',')) "
        "AND (CAST(:days AS integer) IS NULL OR day > current_date - CAST(:days AS integer)) "
        "ORDER BY day",
        slugs=",".join(slugs),
        days=days,
    )
    df["day"] = pd.to_datetime(df["day"])
    return df


def forecast_latest(slug: str) -> pd.DataFrame:
    df = query("SELECT * FROM aq.v_forecast_latest WHERE slug = :slug", slug=slug)
    for c in ("issued_at", "target_ts"):
        df[c] = pd.to_datetime(df[c], utc=True)
    return df


def forecast_history(slug: str, horizon: int) -> pd.DataFrame:
    df = query(
        "SELECT * FROM aq.v_forecast_history WHERE slug = :slug AND horizon_h = :h "
        "ORDER BY target_ts",
        slug=slug,
        h=horizon,
    )
    for c in ("issued_at", "target_ts"):
        df[c] = pd.to_datetime(df[c], utc=True)
    return df


def accuracy(slug: str) -> pd.DataFrame:
    return query("SELECT * FROM aq.v_forecast_accuracy_30d WHERE slug = :slug", slug=slug)


def accuracy_overall() -> pd.DataFrame:
    return query("SELECT * FROM aq.v_forecast_accuracy_overall_30d")


def model_live() -> pd.Series | None:
    df = query("SELECT * FROM aq.v_model_live")
    return None if df.empty else df.iloc[0]
