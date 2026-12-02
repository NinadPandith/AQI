from datetime import UTC, datetime, timedelta

import pytest

from aqi.aqi_calc import CATEGORIES
from aqi.health import (
    PROFILES,
    advice,
    cigarettes,
    cleanest_window,
    needs_symptoms_prompt,
)


@pytest.mark.parametrize("cat", CATEGORIES)
@pytest.mark.parametrize("profile", PROFILES)
def test_every_category_and_profile_has_advice(cat, profile):
    text = advice(cat, profile)
    assert text and text.endswith(".")


def test_advice_never_names_a_medicine_or_plain_mask():
    for cat in CATEGORIES:
        for profile in PROFILES:
            text = advice(cat, profile).lower()
            assert "inhaler" not in text
            if "mask" in text:
                assert "n95 mask" in text


def test_unknown_inputs_raise():
    with pytest.raises(ValueError):
        advice("Terrible")
    with pytest.raises(ValueError):
        advice("Good", "Athlete")


def test_symptoms_prompt_only_for_sensitive_at_very_poor_or_worse():
    assert needs_symptoms_prompt("Severe", "Asthma / heart")
    assert needs_symptoms_prompt("Very Poor", "Child")
    assert not needs_symptoms_prompt("Poor", "Child")
    assert not needs_symptoms_prompt("Severe", "General")


def test_cigarettes():
    assert cigarettes(242) == 11


def _hours(aqis):
    start = datetime(2026, 12, 2, 0, tzinfo=UTC)
    return [(start + timedelta(hours=i), a) for i, a in enumerate(aqis)]


def test_cleanest_window_finds_lowest_two_hours():
    w = cleanest_window(_hours([260, 250, 240, 180, 190, 230, 270]))
    assert w.start.hour == 3
    assert w.end.hour == 5
    assert w.aqi == 185
    assert w.category == "Moderate"


def test_no_window_when_whole_day_same_category():
    assert cleanest_window(_hours([210, 250, 290, 230])) is None


def test_no_window_when_too_few_hours():
    assert cleanest_window(_hours([120])) is None
