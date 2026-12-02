"""App copy and helpers (no database, no browser)."""

import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import messages as M  # noqa: E402
import ui  # noqa: E402

from aqi.aqi_calc import CATEGORIES  # noqa: E402


def ist(h, m=0, d=3):
    return datetime(2026, 12, d, h, m, tzinfo=M.IST)


def test_every_string_is_non_empty_and_has_no_exclamation_or_emoji():
    for name in dir(M):
        v = getattr(M, name)
        if name.isupper() and isinstance(v, str):
            assert v.strip(), name
            assert "!" not in v, name
            assert all(ord(c) < 0x1F000 for c in v), name


def test_categories_match_the_calculator():
    assert tuple(M.CATEGORIES) == CATEGORIES
    assert set(M.CATEGORY_MEANING) == set(CATEGORIES)


@pytest.mark.parametrize(
    ("ts", "text"),
    [(ist(14), "2 PM"), (ist(7, 30), "7:30 AM"), (ist(0), "12 AM"), (ist(12), "12 PM")],
)
def test_clock_is_ist_12_hour(ts, text):
    assert M.clock(ts) == text
    assert M.clock(ts.astimezone(UTC)) == text


def test_clock_range():
    assert M.clock_range(ist(14), ist(16)) == "2–4 PM"
    assert M.clock_range(ist(11), ist(13)) == "11 AM–1 PM"


def test_relative_days():
    today = date(2026, 12, 2)
    assert M.day(date(2026, 12, 2), today) == "today"
    assert M.day(date(2026, 12, 3), today) == "tomorrow"
    assert M.day(date(2026, 12, 1), today) == "yesterday"
    assert M.day(date(2026, 12, 5), today) == "Saturday"
    assert M.day(date(2026, 12, 20), today) == "20 Dec 2026"


def test_number_formats():
    assert M.around(257) == "around 260"
    assert M.aqi_label(248, "Poor") == "AQI 248 · Poor"
    assert M.pollutant_value("pm25", 112.4) == "PM2.5 112 µg/m³"
    assert M.pollutant_value("co", 1.44) == "CO 1.4 mg/m³"
    assert M.indian_number(120000) == "1,20,000"
    assert M.indian_number(999) == "999"
    assert M.change(18.2) == "Up 18%" and M.change(-4) == "Down 4%" and M.change(0.3) == "No change"


def test_updated_ago():
    now = ist(10)
    assert M.updated_ago(ist(9, 18), now) == "Updated 42 min ago"
    assert M.updated_ago(ist(7), now) == "Updated 3 h ago"


def test_header_and_cards_follow_the_patterns():
    assert M.header_strip("Lucknow", 248, "Poor", "pm25") == "Lucknow · AQI 248 · Poor · PM2.5"
    assert M.your_city("Lucknow", "Poor") == "Lucknow air is Poor right now."
    assert M.best_time(ist(14), ist(16), 183) == "Best time outside today: 2–4 PM (AQI around 180)."


@pytest.mark.parametrize(
    ("word", "pred", "lo", "hi", "cat", "expected"),
    [
        (
            "likely",
            262,
            230,
            290,
            "Poor",
            "Tomorrow will likely be Poor (AQI around 260), worse than today.",
        ),
        ("may", 280, 240, 330, "Poor", "Tomorrow may be Poor or Very Poor."),
        ("could be either", 205, 170, 240, "Poor", "Tomorrow could be Moderate or Poor."),
        (
            "likely",
            40,
            30,
            55,
            "Good",
            "Tomorrow will likely be Good (AQI around 40), better than today.",
        ),
    ],
)
def test_forecast_sentences(word, pred, lo, hi, cat, expected):
    target = datetime.now(M.IST) + timedelta(days=1)
    assert M.forecast_sentence(24, target, word, pred, lo, hi, cat, 150) == expected


def test_48h_sentence_names_the_day():
    target = datetime.now(M.IST) + timedelta(days=2)
    s = M.forecast_sentence(48, target, "may", 150, 120, 220, "Moderate", 150)
    assert s.startswith(f"By {target:%A}, air may be Moderate or Poor")


def test_accuracy_copy():
    assert (
        M.takeaway_accuracy(38.2) == "Over 30 days, forecasts were off by 38 AQI points on average."
    )
    assert (
        M.accuracy_vs_baseline(25, 36.2) == "That's 31% better than assuming tomorrow equals today."
    )
    assert M.category_right(0.8) == "Got the category right 4 times in 5."


def test_chip_text_has_enough_contrast():
    for cat, colour in M.CATEGORY_COLOUR.items():
        fg = ui.text_on(colour)
        lb, lf = ui._lum(ui._hex_rgb(colour)), ui._lum(ui._hex_rgb(fg))
        ratio = (max(lb, lf) + 0.05) / (min(lb, lf) + 0.05)
        assert ratio >= 4.5, cat
    assert ui.text_on("#FFFF00") == "#000000"  # never yellow text: dark text on the yellow chip


def test_nearest_city():
    import pandas as pd

    cities = pd.DataFrame(
        {"slug": ["delhi", "lucknow"], "lat": [28.61, 26.85], "lon": [77.21, 80.95]}
    )
    slug, km = ui.nearest(28.45, 77.03, cities)  # Gurugram
    assert slug == "delhi" and 20 < km < 30
