from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from aqi import daily, lake
from aqi.sources import openaq_archive as arc

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def day_hours():
    raw = (FIX / "archive_location-17-20261101.csv.gz").read_bytes()
    return arc.to_station_hours(arc.parse_day(raw), "openaq:17")


def test_archive_day_becomes_24_utc_hours(day_hours):
    # 15-minute readings for one IST day -> hourly rows spanning that day in UTC
    assert 20 <= len(day_hours) <= 25
    assert str(day_hours["ts"].dt.tz) == "UTC"
    assert (day_hours["ts"].dt.minute == 0).all()
    assert day_hours["ts"].is_unique


def test_archive_units_follow_cpcb_rule(day_hours):
    assert day_hours["pm25_ugm3"].between(1, 1000).all()
    if "co_mgm3" in day_hours:
        assert day_hours["co_mgm3"].dropna().lt(30).all()  # mg/m³, not µg or ppb


def test_months_between():
    assert arc.months_between(date(2025, 11, 5), date(2026, 2, 1)) == [
        (2025, 11),
        (2025, 12),
        (2026, 1),
        (2026, 2),
    ]


def _hourly(n_valid, aqi=150):
    ts = pd.date_range("2026-11-01 18:30", periods=24, freq="h", tz="UTC")  # = 2 Nov IST
    return pd.DataFrame(
        {
            "slug": "delhi",
            "ts": ts,
            "aqi": [aqi] * 24,
            "aqi_valid": [True] * n_valid + [False] * (24 - n_valid),
            "main_pollutant": "pm25",
            "pm25_ugm3": 80.0,
            "pm10_ugm3": 150.0,
            "temp_c": 15.0,
            "wind_kmh": 5.0,
            "rain_mm": 0.0,
        }
    )


def test_daily_uses_ist_days_and_needs_16_valid_hours():
    d = daily.city_daily(_hourly(20))
    assert list(d["day"].astype(str)) == ["2026-11-02"]
    row = d.iloc[0]
    assert row["aqi_mean"] == 150 and row["category"] == "Moderate"
    assert row["valid_hours"] == 20

    short = daily.city_daily(_hourly(10)).iloc[0]
    assert pd.isna(short["aqi_mean"]) and short["category"] is None


def test_lake_merge_replaces_same_keys(tmp_path):
    a = _hourly(24, aqi=100)
    b = _hourly(24, aqi=300).iloc[:5]
    lake.write_city_hourly(a, root=tmp_path)
    lake.write_city_hourly(b, root=tmp_path)
    out = lake.read_city_hourly(root=tmp_path)
    assert len(out) == 24
    assert (out.sort_values("ts")["aqi"].head(5) == 300).all()


@pytest.mark.parametrize(
    ("rel", "asset"),
    [
        ("city_hourly/year=2026/month=11/part-0.parquet", "city_hourly.2026-11.parquet"),
        ("city_daily/year=2025/part-0.parquet", "city_daily.2025.parquet"),
    ],
)
def test_release_asset_names_round_trip(tmp_path, rel, asset):
    assert lake.asset_name(tmp_path / rel, root=tmp_path) == asset
    assert lake.lake_path(asset, root=tmp_path) == tmp_path / rel


def test_publish_finds_every_lake_file(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        lake, "_gh", lambda *a, **k: calls.append(a) or type("R", (), {"returncode": 0})()
    )
    lake.write_city_hourly(_hourly(24), root=tmp_path)
    lake.write_city_daily(daily.city_daily(_hourly(24)), root=tmp_path)
    assert lake.publish(root=tmp_path) == 2  # Nov 2026 hourly, 2026 daily
    uploaded = [a for c in calls if c[:2] == ("release", "upload") for a in c[3:]]
    names = sorted(Path(u).name for u in uploaded if u.endswith(".parquet"))
    assert names == ["city_daily.2026.parquet", "city_hourly.2026-11.parquet"]
