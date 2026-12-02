"""About / how it works — architecture, sources, AQI method, model, limitations."""

import messages as M
import pandas as pd
import streamlit as st

import data
from aqi.aqi_calc import CONC_BANDS, INDEX_BANDS

st.title(M.PAGE["about"])
st.write(M.APP_TAGLINE)

# ---------- architecture (recruiter shortcut) ----------
st.subheader("Architecture")
st.graphviz_chart(
    """
digraph {
  rankdir=LR; bgcolor="transparent";
  node [shape=box, style="rounded,filled", fillcolor="#E8F4F4", color="#0E7C7B",
        fontname="Helvetica", fontsize=11];
  edge [color="#555"];
  openaq [label="OpenAQ API\\n(CPCB stations)"]; meteo [label="Open-Meteo\\nweather"];
  archive [label="OpenAQ archive\\n(S3, history)"];
  hourly [label="Hourly ingest\\nGitHub Actions"]; daily [label="Daily forecast\\nGitHub Actions"];
  weekly [label="Weekly retrain\\nGitHub Actions"];
  pg [label="Supabase Postgres\\n90 days hourly,\\nall daily, forecasts", fillcolor="#FFF4D6",
      color="#B07D00"];
  lake [label="Parquet history\\n(GitHub release)", fillcolor="#FFF4D6", color="#B07D00"];
  app [label="Streamlit app\\n(read-only role)", fillcolor="#E6E0F3", color="#6A4C9C"];
  openaq -> hourly; meteo -> hourly; hourly -> pg;
  archive -> lake; pg -> daily -> pg; daily -> lake;
  lake -> weekly; weekly -> pg [label=" model"]; pg -> app;
}
""",
    width="stretch",
)
st.caption(
    "Every hour a job fetches station readings and weather, computes each city's AQI and "
    "saves it. Each morning a model forecasts the next 48 hours; each week it is retrained "
    "and only replaces the old one if it is at least as accurate."
)
st.link_button("Code on GitHub", M.GITHUB_URL)

# ---------- data ----------
st.subheader("Data sources")
st.markdown(
    """
- **CPCB continuous monitoring stations**, read through [OpenAQ](https://openaq.org)
  (licence: each source's terms; CPCB data is published by the Government of India).
  Every station that reported in the last 3 days is included.
- **[Open-Meteo](https://open-meteo.com)** for observed and forecast weather
  (CC BY 4.0).
- **OpenAQ's public archive** for history since February 2025.
- A city's value is the **median across its monitoring stations** each hour.
  Gaps of up to 3 hours are filled by interpolation; longer gaps stay empty.
"""
)

# ---------- AQI method ----------
st.subheader("How the AQI is calculated")
st.markdown(
    """
The Air Quality Index (AQI) follows CPCB's National AQI method:

1. Average each pollutant: 24 hours for PM2.5, PM10, NO2, SO2 and NH3 (needs 16+ hours of
   data); the highest 8-hour average of the day for CO and O3.
2. Turn each average into a **sub-index** (0–500) using the breakpoints below, by straight-line
   interpolation inside its band.
3. The AQI is the **highest sub-index**; that pollutant is the main pollutant.
4. The AQI only counts when at least 3 pollutants are reported, including PM2.5 or PM10.
"""
)
bp = pd.DataFrame(
    {
        "Category": M.CATEGORIES,
        "AQI": [f"{lo}–{hi}" for lo, hi in INDEX_BANDS],
        **{
            f"{M.POLLUTANT_LABEL[p]} ({M.POLLUTANT_UNIT[p]})": [
                f"{lo}–{hi}" if hi is not None else f"{lo}+" for lo, hi in CONC_BANDS[p]
            ]
            for p in CONC_BANDS
        },
    }
)
st.dataframe(bp, hide_index=True, width="stretch")

# ---------- model ----------
st.subheader("How we forecast")
st.markdown(
    """
- One **LightGBM** model for each horizon (24 and 48 hours ahead), trained on all cities
  together, plus two more models that give the likely range (5th and 95th percentile).
- **Inputs:** the city's AQI and PM2.5 now and 1, 3, 24 and 48 hours ago; its 24-hour and
  7-day averages; the forecast weather for the target hour (wind, temperature, humidity, rain,
  mixing height); time of day, weekday and month; the city and region; and days to and from
  Diwali.
- **Testing:** trained on older data and tested on the most recent 45 days it never saw.
  It has to beat the simple rule "tomorrow equals today" to go live.
- **Confidence words:** "likely" when this city's category was right 75%+ of the time,
  "may" at 50–75%, and "could be either" below that or within 20 points of a category edge.
- **Why** lines come from SHAP values (each input's push up or down on the forecast),
  grouped and turned into plain words.
"""
)
model = data.model_live()
if model is not None and pd.notna(model["val_mae_24h"]):
    c1, c2, c3 = st.columns(3)
    c1.metric("Error, 24 h ahead (test)", f"{model['val_mae_24h']:.0f} AQI points")
    c2.metric("Error, 48 h ahead (test)", f"{model['val_mae_48h']:.0f} AQI points")
    if pd.notna(model["baseline_mae_24h"]):
        gain = (1 - model["val_mae_24h"] / model["baseline_mae_24h"]) * 100
        c3.metric("Better than 'tomorrow = today'", f"{gain:.0f}%")
    st.caption(
        f"Model {model['model_version']}, trained on data from {model['train_start']} "
        f"to {model['train_end']}."
    )
overall = data.accuracy_overall()
overall = overall[overall["n_scored"] >= 50]
for r in overall.sort_values("horizon_h").itertuples():
    st.write(
        f"Live, {r.horizon_h} hours ahead: "
        + M.takeaway_accuracy(r.mae)
        + " "
        + M.accuracy_vs_baseline(r.mae, r.baseline_mae)
    )

# ---------- health ----------
st.subheader("Health advice and the cigarette comparison")
st.markdown(
    """
- Advice follows CPCB's health impact for each category, one fixed line per category and
  health profile. It is general guidance, not medical advice.
- **Cigarette comparison:** Berkeley Earth estimates that breathing 22 µg/m³ of PM2.5 for a day
  harms health about as much as smoking one cigarette. We divide the last 24 hours' average
  PM2.5 by 22. It is a rough comparison, not a medical measure.
- **Best time outside** takes today's AQI and shapes it by the city's usual hour-by-hour
  PM2.5 over the last 7 days, then picks the cleanest 2 daytime hours.
"""
)

# ---------- limitations ----------
st.subheader("Limitations")
st.markdown(
    """
- City values come from the stations inside each city; one station may not represent a
  whole city.
- Stations sometimes stop reporting. We show the last reading with its age rather than guess.
- History starts in February 2025, so seasonal patterns rest on under two years of data.
- Forecasts are weakest when the weather changes suddenly or during festivals and crop
  residue fire season.
"""
)

st.divider()
st.caption(f"{M.SOURCES_FOOTER} {M.DISCLAIMER_FOOTER}")
