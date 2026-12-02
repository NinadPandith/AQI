"""CPCB real-time air quality via the data.gov.in API.

Resource: "Real time Air Quality Index from various locations".
One record = one station x one pollutant, with min / max / avg values.

NOTE: field names below were written from the dataset's documented shape and
must be checked against a live response (keys differ between API versions,
e.g. `avg_value` vs `pollutant_avg`). The parser accepts both spellings.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import datetime

import httpx
from pydantic import BaseModel, field_validator
from tenacity import retry, stop_after_attempt, wait_exponential

from aqi.config import settings

BASE_URL = "https://api.data.gov.in/resource/3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69"
PAGE_SIZE = 1000

# CPCB pollutant ids -> our pollutant codes
POLLUTANT_CODES = {
    "PM2.5": "pm25",
    "PM10": "pm10",
    "NO2": "no2",
    "SO2": "so2",
    "CO": "co",
    "OZONE": "o3",
    "O3": "o3",
    "NH3": "nh3",
}


class Reading(BaseModel):
    """One pollutant reading from one station."""

    state: str
    city: str
    station: str
    lat: float | None
    lon: float | None
    ts: datetime  # naive, IST as published
    pollutant: str
    value: float | None

    @field_validator("value", "lat", "lon", mode="before")
    @classmethod
    def _na_to_none(cls, v):
        if v in (None, "", "NA", "NaN", "None"):
            return None
        return v


def station_id(state: str, city: str, station: str) -> str:
    """Stable id for a CPCB station (the feed has no numeric id)."""
    raw = f"{state}|{city}|{station}".lower()
    return "cpcb:" + re.sub(r"[^a-z0-9]+", "-", raw).strip("-")


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def parse_record(rec: dict) -> Reading | None:
    """Turn one API record into a Reading; None for pollutants we don't use."""
    code = POLLUTANT_CODES.get(str(rec.get("pollutant_id", "")).strip().upper())
    if code is None:
        return None
    value = rec.get("avg_value", rec.get("pollutant_avg"))
    return Reading(
        state=rec["state"].strip(),
        city=rec["city"].strip(),
        station=rec["station"].strip(),
        lat=rec.get("latitude"),
        lon=rec.get("longitude"),
        ts=datetime.strptime(rec["last_update"].strip(), "%d-%m-%Y %H:%M:%S"),
        pollutant=code,
        value=value,
    )


@retry(stop=stop_after_attempt(4), wait=wait_exponential(multiplier=2, max=30), reraise=True)
def _get_page(client: httpx.Client, offset: int) -> dict:
    key = settings().datagov_api_key
    if key is None:
        raise RuntimeError("DATAGOV_API_KEY is not set")
    resp = client.get(
        BASE_URL,
        params={
            "api-key": key.get_secret_value(),
            "format": "json",
            "limit": PAGE_SIZE,
            "offset": offset,
        },
    )
    resp.raise_for_status()
    return resp.json()


def fetch_pages() -> Iterator[dict]:
    """Yield every raw page (for the raw_pollution table)."""
    with httpx.Client(timeout=settings().http_timeout_s) as client:
        offset = 0
        while True:
            page = _get_page(client, offset)
            yield page
            records = page.get("records", [])
            total = int(page.get("total", 0))
            offset += len(records)
            if not records or offset >= total:
                break


def readings(pages: list[dict]) -> list[Reading]:
    out = []
    for page in pages:
        for rec in page.get("records", []):
            r = parse_record(rec)
            if r is not None:
                out.append(r)
    return out
