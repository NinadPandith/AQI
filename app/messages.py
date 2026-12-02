"""Every user-facing string, from the Content Guidelines doc.

Fixed strings are constants; anything with data in it is a small function, so
the same situation always gets the same words. Formatting rules (IST, 12-hour
clock, "around 260", "Updated 42 min ago") live here too.
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

# ---------- app ----------

APP_TITLE = "India Air Quality"
APP_TAGLINE = "Live air quality, 24–48 hour forecasts and health advice for every Indian city."

PAGE = {
    "home": "Live map",
    "city": "City deep dive",
    "forecast": "Forecast",
    "health": "Health advisor",
    "compare": "Compare cities",
    "about": "How it works",
}

# ---------- categories (CPCB names and colours) ----------

CATEGORY_COLOUR = {
    "Good": "#00B050",
    "Satisfactory": "#92D050",
    "Moderate": "#FFFF00",
    "Poor": "#FF9900",
    "Very Poor": "#FF0000",
    "Severe": "#C00000",
}
CATEGORY_MEANING = {
    "Good": "Air is clean.",
    "Satisfactory": "Fine for most people.",
    "Moderate": "Sensitive groups should take care.",
    "Poor": "Most people may feel it with long exposure.",
    "Very Poor": "Unhealthy for everyone outdoors for long.",
    "Severe": "Hazardous. Stay indoors if you can.",
}
CATEGORY_IMPACT = {
    "Good": "Minimal impact",
    "Satisfactory": "Minor breathing discomfort for sensitive people",
    "Moderate": "Discomfort for people with lung, asthma or heart disease",
    "Poor": "Breathing discomfort for most people on prolonged exposure",
    "Very Poor": "Respiratory illness on prolonged exposure",
    "Severe": "Affects healthy people; serious for those with illness",
}
CATEGORIES = list(CATEGORY_COLOUR)

POLLUTANT_LABEL = {
    "pm25": "PM2.5",
    "pm10": "PM10",
    "no2": "NO2",
    "so2": "SO2",
    "o3": "O3",
    "co": "CO",
    "nh3": "NH3",
}
POLLUTANT_PLAIN = {
    "pm25": "PM2.5 (fine dust that reaches deep into the lungs)",
    "pm10": "PM10 (coarse dust from roads, building work and soil)",
    "no2": "NO2 (a gas from vehicle and power plant exhaust)",
    "so2": "SO2 (a gas from burning coal and oil)",
    "o3": "O3 (ozone, formed by sunlight acting on exhaust gases)",
    "co": "CO (carbon monoxide, from incomplete burning)",
    "nh3": "NH3 (ammonia, mostly from farming and waste)",
}
POLLUTANT_UNIT = {p: "µg/m³" for p in POLLUTANT_LABEL} | {"co": "mg/m³"}

# ---------- fixed disclaimers and credits (word for word) ----------

DISCLAIMER_HEALTH = (
    "General guidance based on CPCB categories, not medical advice. "
    "If you have symptoms, talk to a doctor."
)
DISCLAIMER_FORECAST = (
    "Forecasts are estimates from a statistical model and can be wrong. "
    "Check official CPCB bulletins for alerts."
)
DISCLAIMER_FOOTER = "Independent student project. Not affiliated with CPCB or any government body."
SOURCES_FOOTER = "Data: CPCB (via data.gov.in), OpenAQ, Open-Meteo, NASA FIRMS."
GITHUB_URL = "https://github.com/NinadPandith/AQI"

# ---------- system messages ----------

LOADING = "Fetching the latest air data…"
LOCATION_PROMPT = "Find air quality near you. We use your location once and don't store it."
USE_LOCATION = "Use my location"
CHOOSE_CITY = "Choose a city"
LOCATION_DENIED = "No problem. Pick your city instead."
SEARCH_CITIES = "Search cities"
AQI_UNAVAILABLE = "AQI unavailable: not enough pollutants reported. Raw readings are below."
COMPARE_LIMIT = "You can compare up to 4 cities. Remove one to add another."
TRY_AGAIN = "Try again"
DB_DOWN_NO_SNAPSHOT = "We can't load data right now. Please try again in a minute."
PICK_CITY_FIRST = "Pick a city to see this page."
CITY_SEARCH_HELP = "Type a city name."


def no_station_near(city: str, km: float) -> str:
    return f"No monitoring station near you. Showing the nearest city, {city} ({km:.0f} km away)."


def reading_old(city: str, hours: float) -> str:
    return f"Last reading from {city} was {hours:.0f} h ago. Showing that value."


def no_forecast(city: str, days: int) -> str:
    return f"Forecasts need 90 days of data. {city} has {days} so far."


def forecast_pending(city: str) -> str:
    return f"No forecast for {city} yet. A new one is made every day at 7 AM."


def dataset_delayed(hours: float) -> str:
    return f"Data is delayed. Last update {hours:.0f} h ago."


def db_down(snapshot_time: datetime) -> str:
    when = clock(snapshot_time)
    return f"We can't load data right now. Showing the last saved snapshot from {when}."


def unknown_city(text: str) -> str:
    return f'We couldn\'t find "{text}".'


def empty_search(text: str) -> str:
    return f'No city matches "{text}". Try a nearby larger city.'


def csv_ready(city: str, start: date, end: date) -> str:
    return f"Daily AQI for {city}, {date_text(start)}–{date_text(end)}."


def date_text(d: date) -> str:
    """Absolute date: '2 Dec 2026'."""
    return f"{d.day} {d.strftime('%b %Y')}"


# ---------- formatting ----------


def to_ist(ts: datetime) -> datetime:
    return ts.astimezone(IST) if ts.tzinfo else ts.replace(tzinfo=ZoneInfo("UTC")).astimezone(IST)


def clock(ts: datetime) -> str:
    """'2 PM', '7:30 AM' (IST, 12-hour)."""
    t = to_ist(ts)
    h = t.hour % 12 or 12
    ampm = "AM" if t.hour < 12 else "PM"
    return f"{h} {ampm}" if t.minute == 0 else f"{h}:{t.minute:02d} {ampm}"


def clock_range(start: datetime, end: datetime) -> str:
    """'2–4 PM', '11 AM–1 PM'."""
    a, b = clock(start), clock(end)
    if a[-2:] == b[-2:] and ":" not in a:
        return f"{a[:-3]}–{b}"
    return f"{a}–{b}"


def day(d: date | datetime, today: date | None = None) -> str:
    """'today', 'tomorrow', 'Sunday' within a week, else '2 Dec 2026'."""
    if isinstance(d, datetime):
        d = to_ist(d).date()
    today = today or datetime.now(IST).date()
    delta = (d - today).days
    if delta == 0:
        return "today"
    if delta == 1:
        return "tomorrow"
    if delta == -1:
        return "yesterday"
    if 1 < delta < 7:
        return d.strftime("%A")
    return f"{d.day} {d.strftime('%b %Y')}"


def updated_ago(ts: datetime, now: datetime | None = None) -> str:
    now = now or datetime.now(IST)
    mins = (now - ts).total_seconds() / 60
    if mins < 60:
        return f"Updated {max(int(mins), 0)} min ago"
    if mins < 24 * 60:
        return f"Updated {int(mins // 60)} h ago"
    return f"Updated {day(ts)}"


def around(aqi: float) -> str:
    """Forecast AQI, rounded to the nearest 10: 'around 260'."""
    return f"around {int(round(aqi / 10.0) * 10)}"


def aqi_label(aqi: float, cat: str) -> str:
    """'AQI 248 · Poor'."""
    return f"AQI {int(aqi)} · {cat}"


def pollutant_value(p: str, v: float) -> str:
    """'PM2.5 112 µg/m³', 'CO 1.4 mg/m³'."""
    val = f"{v:.1f}" if p == "co" else f"{v:.0f}"
    return f"{POLLUTANT_LABEL[p]} {val} {POLLUTANT_UNIT[p]}"


def indian_number(n: int) -> str:
    """1,20,000 style grouping."""
    s = str(abs(int(n)))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return ("-" if n < 0 else "") + s


def change(pct: float) -> str:
    """'Up 18% from last year'."""
    pct = round(pct)
    if pct == 0:
        return "No change"
    return f"{'Up' if pct > 0 else 'Down'} {abs(pct)}%"


# ---------- page copy ----------


def header_strip(city: str, aqi: float, cat: str, pollutant: str | None) -> str:
    parts = [city, f"AQI {int(aqi)}", cat]
    if pollutant:
        parts.append(POLLUTANT_LABEL.get(pollutant, pollutant))
    return " · ".join(parts)


def your_city(city: str, cat: str) -> str:
    return f"{city} air is {cat} right now."


def main_pollutant_line(p: str) -> str:
    return f"{POLLUTANT_PLAIN.get(p, p)} is the main pollutant."


def best_time(start: datetime, end: datetime, aqi: float) -> str:
    return f"Best time outside today: {clock_range(start, end)} (AQI {around(aqi)})."


def same_all_day(cat: str) -> str:
    return f"Air stays {cat} all day. No better window today."


def cigarettes_line(n: int) -> str:
    unit = "cigarette" if n == 1 else "cigarettes"
    return f"Breathing today's air is roughly like smoking {n} {unit}."


# ---------- takeaways (one sentence with a number, from the data) ----------


def takeaway_map(n_bad: int, n_total: int) -> str:
    if n_bad == 0:
        return f"None of the {n_total} cities with a reading is Poor or worse right now."
    return f"{n_bad} of {n_total} cities are Poor or worse right now."


def takeaway_trend(city: str, mean_now: float, mean_before: float | None, period: str) -> str:
    base = f"{city} averaged AQI {mean_now:.0f} {period}"
    if mean_before:
        pct = (mean_now - mean_before) / mean_before * 100
        if abs(pct) >= 1:
            return f"{base}, {'up' if pct > 0 else 'down'} {abs(pct):.0f}% from the period before."
    return base + "."


def takeaway_bad_days(n_bad: int, n_days: int) -> str:
    return f"AQI was Poor or worse on {n_bad} of the last {n_days} days."


def takeaway_hours(worst: datetime, best: datetime) -> str:
    return f"Air is usually worst around {clock(worst)} and cleanest around {clock(best)}."


def takeaway_season(months: str, aqi: float) -> str:
    return f"{months} is the most polluted stretch, averaging AQI {aqi:.0f}."


def takeaway_compare(a: str, b: str, diff: int, period: str) -> str:
    if diff == 0:
        return f"{a} and {b} had the same number of Poor-or-worse days {period}."
    return f"{a} had {diff} more Poor-or-worse days than {b} {period}."


def takeaway_accuracy(mae: float) -> str:
    return f"Over 30 days, forecasts were off by {mae:.0f} AQI points on average."


def accuracy_vs_baseline(mae: float, baseline: float) -> str:
    pct = (baseline - mae) / baseline * 100
    if pct > 0:
        return f"That's {pct:.0f}% better than assuming tomorrow equals today."
    return f"That's {abs(pct):.0f}% worse than assuming tomorrow equals today."


LIVE_ACCURACY_SOON = (
    "Live accuracy appears here once forecasts have been checked against real readings."
)


def test_accuracy(mae: float) -> str:
    return (
        f"On 45 days of held-out test data, forecasts were off by {mae:.0f} AQI points on average."
    )


def category_right(acc: float) -> str:
    """'Got the category right 4 times in 5.'"""
    for n in (5, 10):
        k = round(acc * n)
        if abs(k / n - acc) <= 0.05:
            return f"Got the category right {k} times in {n}."
    return f"Got the category right {acc:.0%} of the time."


# ---------- forecast sentences (Content Guidelines → confidence words) ----------


UPPER_EDGE = {"Good": 50, "Satisfactory": 100, "Moderate": 200, "Poor": 300, "Very Poor": 400}


def _neighbour(cat: str, pred: float, lo: float, hi: float) -> str:
    """The adjacent category the forecast could slip into: the side its likely range
    crosses, or else the category edge it sits closest to."""
    i = CATEGORIES.index(cat)
    lower = UPPER_EDGE.get(CATEGORIES[i - 1]) if i > 0 else None
    upper = UPPER_EDGE.get(cat)
    if upper is None:
        return CATEGORIES[i - 1]
    if lower is None:
        return CATEGORIES[i + 1]
    crosses_up, crosses_down = hi > upper, lo <= lower
    if crosses_up != crosses_down:
        return CATEGORIES[i + 1] if crosses_up else CATEGORIES[i - 1]
    return CATEGORIES[i + 1] if upper - pred < pred - lower else CATEGORIES[i - 1]


def forecast_sentence(
    horizon: int,
    target: datetime,
    word: str,
    pred: float,
    lo: float,
    hi: float,
    cat: str,
    today_aqi: float | None,
) -> str:
    """'Tomorrow will likely be Poor (AQI around 260), worse than today.'"""
    when = day(target).capitalize() if horizon == 24 else f"By {day(target)}, air"
    if word == "likely":
        s = f"{when} will likely be {cat} (AQI {around(pred)})"
        if today_aqi is not None and abs(pred - today_aqi) >= 15:
            s += ", worse than today" if pred > today_aqi else ", better than today"
        return s + "."
    other = _neighbour(cat, pred, lo, hi)
    pair = sorted([cat, other], key=CATEGORIES.index)
    if word == "may":
        return f"{when} may be {pair[0]} or {pair[1]}."
    return f"{when} could be {pair[0]} or {pair[1]}."
