"""Health advice and the cleanest-window finder.

Advice text is copied word for word from the Content Guidelines doc
(Health advice copy); the app never improvises medical guidance.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from aqi.aqi_calc import CATEGORIES, category

PROFILES = ("General", "Child", "Elderly", "Asthma / heart", "Outdoor worker")

ADVICE: dict[str, dict[str, str]] = {
    "Good": {
        "General": "Enjoy outdoor activities.",
        "Child": "Outdoor play is fine.",
        "Elderly": "Good day for a walk.",
        "Asthma / heart": "Normal activity is fine.",
        "Outdoor worker": "No precautions needed.",
    },
    "Satisfactory": {
        "General": "Outdoor activities are fine.",
        "Child": "Outdoor play is fine.",
        "Elderly": "Walks are fine.",
        "Asthma / heart": "Watch for symptoms on long outings.",
        "Outdoor worker": "No precautions needed.",
    },
    "Moderate": {
        "General": "Fine for most; cut back if you feel discomfort.",
        "Child": "Shorten long, intense play.",
        "Elderly": "Take breaks on long walks.",
        "Asthma / heart": "Reduce heavy exertion outdoors; keep medicine handy.",
        "Outdoor worker": "Take regular breaks.",
    },
    "Poor": {
        "General": "Reduce long or intense outdoor activity.",
        "Child": "Keep outdoor play short and light.",
        "Elderly": "Prefer indoor exercise.",
        "Asthma / heart": "Avoid outdoor exertion; keep medicine handy.",
        "Outdoor worker": "Take more breaks; consider an N95 mask.",
    },
    "Very Poor": {
        "General": "Avoid outdoor exercise. Wear an N95 mask outside.",
        "Child": "Keep children indoors where possible.",
        "Elderly": "Stay indoors; keep windows closed.",
        "Asthma / heart": "Stay indoors; follow your care plan.",
        "Outdoor worker": "Wear an N95 mask; rest indoors when you can.",
    },
    "Severe": {
        "General": "Stay indoors. Avoid all outdoor exertion.",
        "Child": "Keep children indoors.",
        "Elderly": "Stay indoors; use an air purifier if available.",
        "Asthma / heart": "Stay indoors; seek medical help if symptoms worsen.",
        "Outdoor worker": "Limit outdoor work; wear an N95 mask at all times outside.",
    },
}

SENSITIVE = {"Child", "Elderly", "Asthma / heart"}
SYMPTOMS_PROMPT = "If you feel chest tightness or breathlessness, contact a doctor."
CIGARETTE_PM25 = 22.0  # µg/m³ of PM2.5 over 24 h ~ one cigarette (Berkeley Earth estimate)


def advice(cat: str, profile: str = "General") -> str:
    """The one-line instruction for a category and health profile."""
    if cat not in ADVICE:
        raise ValueError(f"unknown category {cat!r}")
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}")
    return ADVICE[cat][profile]


def needs_symptoms_prompt(cat: str, profile: str) -> bool:
    return cat in {"Very Poor", "Severe"} and profile in SENSITIVE


def cigarettes(pm25_24h: float) -> int:
    """Rough cigarette equivalent of a day's PM2.5 exposure."""
    return round(pm25_24h / CIGARETTE_PM25)


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime
    aqi: int  # mean AQI over the window, rounded

    @property
    def category(self) -> str:
        return category(self.aqi)


def cleanest_window(hours: list[tuple[datetime, int]], length: int = 2) -> Window | None:
    """Lowest-AQI run of `length` consecutive hours.

    `hours` is (start of hour, AQI) for the coming hours, in order and
    consecutive. Returns None when there aren't enough hours, or when every
    hour has the same category (no better window to suggest).
    """
    if len(hours) < length:
        return None
    if len({category(a) for _, a in hours}) == 1:
        return None
    best_i, best_mean = 0, float("inf")
    for i in range(len(hours) - length + 1):
        mean = sum(a for _, a in hours[i : i + length]) / length
        if mean < best_mean:
            best_i, best_mean = i, mean
    start = hours[best_i][0]
    last = hours[best_i + length - 1][0]
    end = last.replace(minute=0) + (hours[1][0] - hours[0][0])
    return Window(start, end, round(best_mean))


assert set(ADVICE) == set(CATEGORIES)
