import re
from pathlib import Path

import pytest

from aqi.aqi_calc import CATEGORIES, CONC_BANDS, INDEX_BANDS
from aqi.sources import cpcb

SCHEMA = Path(__file__).parents[1] / "sql" / "schema.sql"


def _sql_breakpoints():
    text = SCHEMA.read_text()
    pattern = r"\('(\w+)','([A-Za-z ]+)',([\d.]+),([\d.]+|NULL),(\d+),(\d+)\)"
    rows = {}
    for p, cat, lo, hi, ilo, ihi in re.findall(pattern, text):
        rows[(p, cat)] = (float(lo), None if hi == "NULL" else float(hi), int(ilo), int(ihi))
    return rows


def test_sql_breakpoints_match_python():
    sql = _sql_breakpoints()
    assert len(sql) == len(CONC_BANDS) * len(CATEGORIES)
    for p, conc in CONC_BANDS.items():
        for cat, (lo, hi), (ilo, ihi) in zip(CATEGORIES, conc, INDEX_BANDS, strict=True):
            assert sql[(p, cat)] == (lo, hi, ilo, ihi), (p, cat)


SAMPLE = {
    "country": "India",
    "state": "Uttar_Pradesh",
    "city": "Lucknow",
    "station": "Talkatora District Industries Center, Lucknow - CPCB",
    "last_update": "02-12-2026 10:00:00",
    "latitude": "26.8344",
    "longitude": "80.8879",
    "pollutant_id": "PM2.5",
    "min_value": "80",
    "max_value": "250",
    "avg_value": "142",
}


def test_parse_record():
    r = cpcb.parse_record(SAMPLE)
    assert r.pollutant == "pm25"
    assert r.value == 142
    assert r.lat == pytest.approx(26.8344)
    assert r.ts.hour == 10 and r.ts.day == 2


def test_parse_record_alternate_field_names_and_na():
    rec = SAMPLE | {"pollutant_id": "OZONE", "pollutant_avg": "NA"}
    del rec["avg_value"]
    r = cpcb.parse_record(rec)
    assert r.pollutant == "o3"
    assert r.value is None


def test_unknown_pollutant_is_skipped():
    assert cpcb.parse_record(SAMPLE | {"pollutant_id": "BENZENE"}) is None


def test_station_id_is_stable():
    a = cpcb.station_id("Delhi", "Delhi", "Anand Vihar, Delhi - DPCC")
    assert a == "cpcb:delhi-delhi-anand-vihar-delhi-dpcc"
