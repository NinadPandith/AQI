import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pandas as pd

sys.path.insert(0, str(Path(__file__).parents[1] / "jobs"))
import hourly_ingest  # noqa: E402


def test_weather_outage_is_reported_not_raised(monkeypatch):
    def boom(*a, **k):
        raise httpx.ConnectTimeout("handshake timed out")

    monkeypatch.setattr(hourly_ingest.openmeteo, "weather", boom)
    cities = pd.DataFrame({"city_id": [1], "lat": [28.6], "lon": [77.2]})
    observed, future, err = hourly_ingest.fetch_weather(cities, datetime(2026, 12, 2, tzinfo=UTC))
    assert observed.empty and future.empty
    assert "ConnectTimeout" in err


def test_weather_split_into_observed_and_forecast(monkeypatch):
    ts = pd.date_range("2026-12-02 10:00", periods=4, freq="h", tz="UTC")
    frame = pd.DataFrame({"city_id": 1, "ts": ts, "temp_c": [10.0, 11.0, 12.0, 13.0]})
    monkeypatch.setattr(hourly_ingest.openmeteo, "weather", lambda *a, **k: ([], frame))
    cities = pd.DataFrame({"city_id": [1], "lat": [28.6], "lon": [77.2]})
    now = datetime(2026, 12, 2, 11, tzinfo=UTC)
    observed, future, err = hourly_ingest.fetch_weather(cities, now)
    assert err is None
    assert len(observed) == 2 and len(future) == 2
    assert {"issued_at", "target_ts"} <= set(future.columns)


def test_backfill_weather_stops_after_three_refusals(monkeypatch, tmp_path):
    import backfill

    calls = []

    def refuse(*a, **k):
        calls.append(1)
        raise httpx.ConnectTimeout("refused")

    monkeypatch.setattr(backfill, "WEATHER_CACHE", tmp_path)
    monkeypatch.setattr(backfill.openmeteo, "weather_history", refuse)
    monkeypatch.setattr(backfill.openmeteo, "weather", refuse)
    monkeypatch.setattr(backfill.time, "sleep", lambda s: None)
    cities = pd.DataFrame(
        {"slug": [f"c{i}" for i in range(6)], "lat": [20.0] * 6, "lon": [78.0] * 6}
    )
    from datetime import date

    w = backfill.weather_for(cities, date(2025, 2, 1), date(2026, 11, 1))
    assert len(calls) == 3 + 1  # 3 history refusals, then 1 try for recent days
    assert w.empty
