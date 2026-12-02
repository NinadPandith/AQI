import json
from pathlib import Path

import pytest

from aqi.sources.openaq import parse_name, readings_frame, state_for, stations_frame

FIX = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize(
    ("name", "city", "agency"),
    [
        ("R K Puram, Delhi - DPCC", "Delhi", "DPCC"),
        ("Anand Vihar, New Delhi - DPCC", "Delhi", "DPCC"),
        ("Collectorate - Gaya - BSPCB", "Gaya", "BSPCB"),
        ("Haldia - WBSPCB", "Haldia", "WBSPCB"),
        ("Municipal Corporation Office, Dharuhera -  HSPCB", "Dharuhera", "HSPCB"),
        ("Mumbai", "Mumbai", None),
        ("NASA GSFC Rutgers Calib. N8", None, None),
    ],
)
def test_parse_name(name, city, agency):
    p = parse_name(name)
    assert p.city == city
    assert p.agency == agency


def test_state_for_shared_board_codes():
    assert state_for("KSPCB", 12.97, 77.59) == "Karnataka"  # Bengaluru
    assert state_for("KSPCB", 8.52, 76.94) == "Kerala"  # Thiruvananthapuram
    assert state_for("TSPCB", 17.39, 78.49) == "Telangana"
    assert state_for("TSPCB", 23.83, 91.28) == "Tripura"
    assert state_for(None, 0, 0) is None


@pytest.fixture
def stations():
    locs = json.loads((FIX / "openaq_locations.json").read_text())["results"]
    return stations_frame(locs, active_since="2026-12-01")


def test_stations_frame_keeps_only_active_with_pollutant_sensors(stations):
    assert len(stations) == 43  # 3 stale stations and 1 non-CPCB station dropped
    assert stations["station_id"].str.startswith("openaq:").all()
    assert stations["sensors"].map(len).gt(0).all()


def test_every_station_gets_a_city(stations):
    assert stations["city"].notna().all()


def test_readings_frame_converts_units_and_floors_to_hour():
    locs = json.loads((FIX / "openaq_locations.json").read_text())["results"]
    st = stations_frame(locs, active_since="2026-12-01")
    row = st[st["openaq_id"] == 17].iloc[0]
    latest = json.loads((FIX / "openaq_latest_17.json").read_text())
    df = readings_frame(row, latest)
    assert len(df) >= 1
    assert (df["ts"].dt.minute == 0).all()
    assert str(df["ts"].dt.tz) == "UTC"
    assert df.filter(like="_ugm3").notna().any().any()
    # CO labelled "ppb" (1.41) is really mg/m³; CO labelled µg/m³ (4300) becomes 4.3 mg/m³
    assert sorted(df["co_mgm3"].dropna().round(2)) == [1.41, 4.3]


@pytest.mark.parametrize(
    ("name", "city", "state"),
    [
        ("Corporation Ground, Thrissur- Kerala PCB", "Thrissur", "Kerala"),
        ("Bardowali, Agartala - Tripura SPCB", "Agartala", "Tripura"),
        ("Pan Bazaar, Guwahati - APCB", "Guwahati", "Assam"),
        ("Bandhavgar Colony, Satna - Birla Cement", "Satna", None),
        ("Sector-18, Panipat - HSPCB", "Panipat", "Haryana"),
    ],
)
def test_mixed_case_agencies(name, city, state):
    p = parse_name(name)
    assert p.city == city
    assert state_for(p.agency, 25.0, 85.0) == state
