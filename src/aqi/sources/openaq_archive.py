"""OpenAQ public archive on S3: one gzipped CSV per station per day, 15-minute readings.

Layout: records/csv.gz/locationid={id}/year={yyyy}/month={mm}/location-{id}-{yyyymmdd}.csv.gz
Columns: location_id, sensors_id, location, datetime (local, with offset), lat, lon,
         parameter, units, value

No API key and no rate limit, so the backfill downloads days in parallel.
"""

from __future__ import annotations

import gzip
import io
import re
from datetime import date

import httpx
import pandas as pd
from tenacity import retry, stop_after_attempt, wait_exponential

from aqi.aqi_calc import RAW_COLUMN
from aqi.clean import convert_value
from aqi.sources.openaq import CPCB_UNITS, POLLUTANTS

BUCKET = "https://openaq-data-archive.s3.amazonaws.com"
_KEY = re.compile(r"<Key>([^<]+)</Key>")


def month_prefix(location_id: int, year: int, month: int) -> str:
    return f"records/csv.gz/locationid={location_id}/year={year}/month={month:02d}/"


def months_between(start: date, end: date) -> list[tuple[int, int]]:
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


@retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=2, max=30), reraise=True)
def list_keys(client: httpx.Client, prefix: str) -> list[str]:
    resp = client.get(BUCKET + "/", params={"list-type": "2", "prefix": prefix})
    resp.raise_for_status()
    return _KEY.findall(resp.text)


@retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=2, max=30), reraise=True)
def fetch_day(client: httpx.Client, key: str) -> bytes:
    resp = client.get(f"{BUCKET}/{key}")
    resp.raise_for_status()
    return resp.content


def parse_day(raw: bytes) -> pd.DataFrame:
    """Parse one gzipped day file into rows of our pollutants only."""
    text = gzip.decompress(raw)
    df = pd.read_csv(
        io.BytesIO(text),
        usecols=["location_id", "datetime", "parameter", "units", "value"],
        dtype={"parameter": "string", "units": "string"},
    )
    return df[df["parameter"].isin(POLLUTANTS)]


def to_station_hours(df: pd.DataFrame, station_id: str) -> pd.DataFrame:
    """15-minute readings -> one row per UTC hour with the mean of each pollutant.

    Units follow the live-ingestion rule: CPCB sensors labelled "ppb" are read
    in CPCB units (µg/m³, CO in mg/m³).
    """
    if df.empty:
        return pd.DataFrame(columns=["station_id", "ts"])
    d = df.copy()
    d["ts"] = pd.to_datetime(d["datetime"], utc=True).dt.floor("h")
    d["value"] = pd.to_numeric(d["value"], errors="coerce")
    d = d.dropna(subset=["value"])
    d = d[d["value"] >= 0]
    conv = []
    for p, u, v in zip(d["parameter"], d["units"], d["value"], strict=True):
        unit = CPCB_UNITS[p] if u == "ppb" else u
        try:
            conv.append(convert_value(p, v, unit))
        except ValueError:
            conv.append(float("nan"))
    d["value"] = conv
    d["col"] = d["parameter"].map(RAW_COLUMN)
    wide = d.pivot_table(index="ts", columns="col", values="value", aggfunc="mean")
    wide.columns.name = None
    wide = wide.reset_index()
    wide.insert(0, "station_id", station_id)
    return wide
