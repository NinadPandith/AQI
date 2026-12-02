"""Health advisor — advice for a profile, cleanest 2-hour window, tomorrow, cigarettes."""

from datetime import UTC, datetime, timedelta

import messages as M
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import ui

import data
from aqi import health
from aqi.aqi_calc import category as cat_of

PROFILE_KEYS = {
    "general": "General",
    "child": "Child",
    "elderly": "Elderly",
    "asthma": "Asthma / heart",
    "outdoor": "Outdoor worker",
}
KEY_OF = {v: k for k, v in PROFILE_KEYS.items()}
DAY_HOURS = range(6, 22)  # suggest windows between 6 AM and 10 PM

slug = ui.need_city()
name = ui.city_name(slug)
st.title(M.PAGE["health"])
status = ui.header(slug)

chosen = PROFILE_KEYS.get(st.query_params.get("profile", "general"), "General")
profile = (
    st.pills(
        "Health profile",
        health.PROFILES,
        default=chosen,
        key="profile",
        help="Choose who the advice is for.",
    )
    or "General"
)
st.query_params["profile"] = KEY_OF[profile]

# ---------- today's advice ----------
with st.container(border=True):
    if status["aqi"] is None:
        st.write(M.AQI_UNAVAILABLE)
    else:
        cat = status["category"]
        st.markdown(
            f"{ui.chip(cat, M.aqi_label(status['aqi'], cat))} &nbsp; **{profile}**",
            unsafe_allow_html=True,
        )
        st.markdown(f"### {health.advice(cat, profile)}")
        if health.needs_symptoms_prompt(cat, profile):
            st.write(health.SYMPTOMS_PROMPT)
    st.caption(M.DISCLAIMER_HEALTH)

# ---------- cleanest window ----------
st.subheader("Best time to be outside")
week = data.hourly(slug, 7)
week = week[week["pm25_ugm3"].notna()]
if len(week) >= 48 and status["aqi"] is not None:
    # The AQI is a 24-hour average, so its hourly shape comes from hourly PM2.5:
    # expected AQI at hour h = today's AQI x (usual PM2.5 at h / usual daily PM2.5).
    local = week["ts"].dt.tz_convert(M.IST)
    pm_by_hour = week.groupby(local.dt.hour)["pm25_ugm3"].mean()
    ratio = pm_by_hour / max(pm_by_hour.mean(), 1)
    now = datetime.now(UTC).astimezone(M.IST).replace(minute=0, second=0, microsecond=0)
    next24 = [now + timedelta(hours=k) for k in range(1, 25)]
    expected = [
        (t, int(min(500, round(status["aqi"] * ratio[t.hour]))))
        for t in next24
        if t.hour in ratio.index
    ]
    daytime = [(t, a) for t, a in expected if t.hour in DAY_HOURS]
    # the first run of consecutive daytime hours (today if hours remain, else tomorrow)
    run = []
    for t, a in daytime:
        if run and t - run[-1][0] != timedelta(hours=1):
            if len(run) >= 2:
                break
            run = []
        run.append((t, a))
    win = health.cleanest_window(run, 2)
    if win:
        line = M.best_time(win.start, win.end, win.aqi)
        if run and run[0][0].date() != now.date():
            line = line.replace("today", "tomorrow")
        st.markdown(f"**{line}**")
    elif run:
        st.markdown(f"**{M.same_all_day(cat_of(run[0][1]))}**")
    xs = [t for t, _ in expected]
    ys = [a for _, a in expected]
    cats = [cat_of(a) for a in ys]
    fig = go.Figure(
        go.Bar(
            x=[M.clock(t) for t in xs],
            y=ys,
            marker_color=[ui.colour(c) for c in cats],
            customdata=cats,
            hovertemplate="AQI %{y} · %{customdata} · %{x}<extra></extra>",
        )
    )
    fig.update_layout(
        height=240,
        margin=dict(l=10, r=10, t=10, b=10),
        yaxis_title="Expected AQI",
        xaxis=dict(type="category", tickangle=-45),
    )
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    st.caption(
        f"Expected AQI for the next 24 hours: today's AQI shaped by {name}'s usual "
        "hour-by-hour PM2.5 over the last 7 days."
    )
else:
    st.caption("Not enough recent hours to suggest a time yet.")

# ---------- tomorrow ----------
fc = data.forecast_latest(slug)
fc = fc[(fc["horizon_h"] == 24) & (fc["target_ts"] > pd.Timestamp.now(tz="UTC"))]
with st.container(border=True):
    st.markdown("**Tomorrow**")
    if len(fc):
        r = fc.iloc[0]
        st.write(
            M.forecast_sentence(
                24,
                r["target_ts"].to_pydatetime(),
                r["confidence_word"],
                r["aqi_pred"],
                r["aqi_lo"],
                r["aqi_hi"],
                r["category_pred"],
                status["aqi"],
            )
        )
        st.write(health.advice(r["category_pred"], profile))
    else:
        st.write("No forecast for tomorrow yet.")
    if st.button("See forecast"):
        ui.go("forecast")

# ---------- cigarettes ----------
day = data.hourly(slug, 1)
pm = day["pm25_ugm3"].mean() if len(day) else None
if pm is not None and pd.notna(pm) and len(day) >= 16:
    n = health.cigarettes(pm)
    if n >= 1:
        st.write(M.cigarettes_line(n))
        st.page_link(st.session_state["pages"]["about"], label="How this is worked out")

ui.footer()
