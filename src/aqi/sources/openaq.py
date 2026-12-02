"""OpenAQ v3: CPCB station list and latest readings for India.

OpenAQ mirrors the CPCB continuous monitoring network (~576 active stations).
The API key is sent in the X-API-Key header. Rate limit: 60 requests/minute,
so the latest-readings loop is throttled.

OpenAQ leaves `locality` empty for Indian stations, so the city and state
are parsed from CPCB's station naming pattern "Site, City - AGENCY".
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass

import httpx
import pandas as pd
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from aqi.clean import convert_value
from aqi.config import settings

BASE = "https://api.openaq.org/v3"
INDIA = 9
REQUESTS_PER_MINUTE = 55  # stay under the 60/min limit

POLLUTANTS = {"pm25", "pm10", "no2", "so2", "o3", "co", "nh3"}

# Only the government CPCB network (not low-cost sensors).
PROVIDERS = {"CPCB"}

# OpenAQ labels many CPCB sensors "ppb", but the values are in CPCB's own units
# (e.g. CO "1.41 ppb" is 1.41 mg/m³; ambient CO is never ~1 ppb). So for CPCB
# sensors labelled "ppb" we read values in CPCB units instead.
CPCB_UNITS = {p: "ug/m3" for p in POLLUTANTS} | {"co": "mg/m3"}

CITY_ALIASES = {"New Delhi": "Delhi", "Bangalore": "Bengaluru", "Gurgaon": "Gurugram"}

# Pollution control board suffix -> state.
AGENCY_STATE = {
    "DPCC": "Delhi",
    "HSPCB": "Haryana",
    "MPCB": "Maharashtra",
    "GPCB": "Gujarat",
    "KSPCB": "Karnataka",  # also Kerala's board; resolved by latitude below
    "TSPCB": "Telangana",  # also Tripura's board; resolved by longitude below
    "TNPCB": "Tamil Nadu",
    "WBPCB": "West Bengal",
    "WBSPCB": "West Bengal",
    "UPPCB": "Uttar Pradesh",
    "RSPCB": "Rajasthan",
    "BSPCB": "Bihar",
    "MPPCB": "Madhya Pradesh",
    "PPCB": "Punjab",
    "APPCB": "Andhra Pradesh",
    "OSPCB": "Odisha",
    "JSPCB": "Jharkhand",
    "CECB": "Chhattisgarh",
    "HPPCB": "Himachal Pradesh",
    "UKPCB": "Uttarakhand",
    "ASPCB": "Assam",
    "APCB": "Assam",
    "MSPCB": "Meghalaya",
    "JKSPCB": "Jammu and Kashmir",
    "GSPCB": "Goa",
    "SSPCB": "Sikkim",
    "APSPCB": "Arunachal Pradesh",
    "NPCB": "Nagaland",
    "MIPCB": "Mizoram",
    "PCCP": "Puducherry",
    "CPCC": "Chandigarh",
    "PCBA": "Assam",
    "JKPCC": "Jammu and Kashmir",
    "LPCC": "Ladakh",
    "SMC": "Gujarat",
}

_AGENCY = re.compile(r"[A-Z][A-Z&.]{1,9}")
# A dash used as a separator has a space on at least one side ("Sector-18" is not split).
_SEP = re.compile(r"\s+-\s*|\s*-\s+")

STATES = (
    "Andhra Pradesh",
    "Arunachal Pradesh",
    "Assam",
    "Bihar",
    "Chhattisgarh",
    "Goa",
    "Gujarat",
    "Haryana",
    "Himachal Pradesh",
    "Jharkhand",
    "Karnataka",
    "Kerala",
    "Madhya Pradesh",
    "Maharashtra",
    "Manipur",
    "Meghalaya",
    "Mizoram",
    "Nagaland",
    "Odisha",
    "Punjab",
    "Rajasthan",
    "Sikkim",
    "Tamil Nadu",
    "Telangana",
    "Tripura",
    "Uttar Pradesh",
    "Uttarakhand",
    "West Bengal",
    "Delhi",
    "Chandigarh",
    "Puducherry",
    "Jammu and Kashmir",
    "Ladakh",
)


@dataclass(frozen=True)
class StationName:
    site: str
    city: str | None
    agency: str | None


def parse_name(name: str) -> StationName:
    """Split 'Site, City - Agency' (and its variants) into parts.

    Patterns seen in the CPCB network:
      "R K Puram, Delhi - DPCC"          site, city - agency
      "Thrissur- Kerala PCB" after comma  dash with one-sided space
      "Collectorate - Gaya - BSPCB"      site - city - agency
      "Haldia - WBSPCB"                  city - agency
      "Mumbai"                           bare city
    """
    if "," in name:
        site, tail = (s.strip() for s in name.rsplit(",", 1))
        bits = [b.strip() for b in _SEP.split(tail, maxsplit=1)]
        city = bits[0]
        agency = bits[1] if len(bits) > 1 else None
    else:
        bits = [b.strip() for b in _SEP.split(name)]
        if len(bits) >= 3:
            site, city, agency = " - ".join(bits[:-2]), bits[-2], bits[-1]
        elif len(bits) == 2 and _AGENCY.fullmatch(bits[1]):
            site, city, agency = bits[0], bits[0], bits[1]
        elif len(bits) == 2:
            site, city, agency = bits[0], bits[1], None
        elif len(name.split()) <= 2:
            site, city, agency = name, name, None
        else:
            site, city, agency = name, None, None
    if city:
        city = CITY_ALIASES.get(city, city)
    return StationName(site=site, city=city or None, agency=agency or None)


def state_for(agency: str | None, lat: float, lon: float) -> str | None:
    if agency:
        for state in STATES:
            if state.lower() in agency.lower():
                return state
    state = AGENCY_STATE.get(agency or "")
    if agency == "KSPCB" and lat < 12.8 and lon < 77.3:
        return "Kerala"
    if agency == "TSPCB" and lon > 88:
        return "Tripura"
    return state


def _retryable(exc: BaseException) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in {429, 500, 502, 503, 504}
    return isinstance(exc, httpx.TransportError)


class Client:
    """Throttled OpenAQ client. Key from OPENAQ_API_KEY, or injected by a proxy."""

    def __init__(self) -> None:
        key = settings().openaq_api_key
        headers = {"X-API-Key": key.get_secret_value()} if key else {}
        self._http = httpx.Client(base_url=BASE, headers=headers, timeout=settings().http_timeout_s)
        self._min_interval = 60 / REQUESTS_PER_MINUTE
        self._last = 0.0

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Client:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @retry(
        retry=retry_if_exception(_retryable),
        stop=stop_after_attempt(4),
        wait=wait_exponential(multiplier=5, max=60),
        reraise=True,
    )
    def get(self, path: str, **params) -> dict:
        wait = self._min_interval - (time.monotonic() - self._last)
        if wait > 0 and not os.environ.get("AQI_NO_THROTTLE"):
            time.sleep(wait)
        self._last = time.monotonic()
        resp = self._http.get(path, params=params)
        resp.raise_for_status()
        return resp.json()

    def locations(self) -> Iterator[dict]:
        page = 1
        while True:
            body = self.get("/locations", countries_id=INDIA, limit=1000, page=page)
            yield from body["results"]
            if len(body["results"]) < 1000:
                break
            page += 1

    def latest(self, location_id: int) -> dict:
        return self.get(f"/locations/{location_id}/latest", limit=100)


def stations_frame(locations: list[dict], active_since: str) -> pd.DataFrame:
    """Active stations with parsed city/state and their pollutant sensors.

    Returns one row per station: station_id, openaq_id, name, city, state,
    lat, lon, sensors ({sensor_id: (pollutant, unit)}).
    """
    rows = []
    for loc in locations:
        last = (loc.get("datetimeLast") or {}).get("utc")
        if not last or last < active_since or loc.get("isMobile"):
            continue
        if (loc.get("provider") or {}).get("name") not in PROVIDERS:
            continue
        sensors = {
            s["id"]: (s["parameter"]["name"], s["parameter"]["units"])
            for s in loc.get("sensors", [])
            if s["parameter"]["name"] in POLLUTANTS
        }
        if not sensors:
            continue
        lat = loc["coordinates"]["latitude"]
        lon = loc["coordinates"]["longitude"]
        parsed = parse_name(loc["name"])
        rows.append(
            {
                "station_id": f"openaq:{loc['id']}",
                "openaq_id": loc["id"],
                "name": loc["name"],
                "city": parsed.city,
                "state": state_for(parsed.agency, lat, lon),
                "lat": lat,
                "lon": lon,
                "sensors": sensors,
            }
        )
    df = pd.DataFrame(rows)
    return _fill_missing_places(df) if len(df) else df


def _fill_missing_places(df: pd.DataFrame, max_km: float = 25.0) -> pd.DataFrame:
    """Fill missing city/state.

    State: first from other stations in the same city (national agencies such
    as CPCB, IMD and IITM run stations in many states), then from the nearest
    station within `max_km`. City: from the nearest station within `max_km`.
    """
    out = df.copy()
    known_state = out[out["state"].notna() & out["city"].notna()]
    city_state = known_state.groupby("city")["state"].agg(lambda s: s.mode().iloc[0])
    need = out["state"].isna() & out["city"].isin(city_state.index)
    out.loc[need, "state"] = out.loc[need, "city"].map(city_state)

    known = out[out["city"].notna() & out["state"].notna()]
    for i, row in out.iterrows():
        if pd.notna(row["city"]) and pd.notna(row["state"]):
            continue
        cands = known[known.index != i]
        if cands.empty:
            continue
        d = _km(row["lat"], row["lon"], cands["lat"], cands["lon"])
        j = d.idxmin()
        if d[j] <= max_km:
            if pd.isna(row["city"]):
                out.at[i, "city"] = cands.at[j, "city"]
            if pd.isna(row["state"]):
                out.at[i, "state"] = cands.at[j, "state"]
    return out


def _km(lat, lon, lats, lons):
    import numpy as np

    lat1, lon1, lat2, lon2 = map(np.radians, (lat, lon, lats, lons))
    a = (
        np.sin((lat2 - lat1) / 2) ** 2
        + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    )
    return pd.Series(6371 * 2 * np.arcsin(np.sqrt(a)), index=lats.index)


def readings_frame(station: pd.Series, latest: dict) -> pd.DataFrame:
    """One station's latest values -> rows of (station_id, ts, pollutant column)."""
    from aqi.aqi_calc import RAW_COLUMN

    rows = []
    for r in latest.get("results", []):
        meta = station["sensors"].get(r["sensorsId"])
        if meta is None or r.get("value") is None:
            continue
        pollutant, label = meta
        unit = CPCB_UNITS[pollutant] if label == "ppb" else label
        ts = pd.Timestamp(r["datetime"]["utc"]).floor("h")
        value = convert_value(pollutant, float(r["value"]), unit)
        rows.append({"station_id": station["station_id"], "ts": ts, RAW_COLUMN[pollutant]: value})
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    return df.groupby(["station_id", "ts"], as_index=False).first()
