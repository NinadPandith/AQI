"""City deep dive — gauge, trend, pollutant breakdown, daily and seasonal patterns."""

import messages as M
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import ui

import data
from aqi.aqi_calc import category as cat_of

slug = ui.need_city()
name = ui.city_name(slug)
st.title(M.PAGE["city"])
status = ui.header(slug)

RANGES = {"24h": 1, "7d": 7, "30d": 30, "1y": 365}
POLLS = ["aqi", *M.POLLUTANT_LABEL]
raw = {p: ("co_mgm3" if p == "co" else f"{p}_ugm3") for p in M.POLLUTANT_LABEL}

hours30 = data.hourly(slug, 30)
last = hours30.iloc[-1] if len(hours30) else None

# ---------- gauge + main pollutant ----------
c1, c2 = st.columns([1, 1.4], vertical_alignment="center")
with c1:
    if status["aqi"] is not None:
        steps = [
            {"range": [lo, hi], "color": ui.colour(cat)}
            for cat, (lo, hi) in zip(
                M.CATEGORIES,
                [(0, 50), (50, 100), (100, 200), (200, 300), (300, 400), (400, 500)],
                strict=True,
            )
        ]
        fig = go.Figure(
            go.Indicator(
                mode="gauge+number",
                value=status["aqi"],
                gauge={
                    "axis": {"range": [0, 500]},
                    "bar": {"color": "#222", "thickness": 0.25},
                    "steps": steps,
                },
                title={"text": M.aqi_label(status["aqi"], status["category"])},
            )
        )
        fig.update_layout(height=260, margin=dict(l=30, r=30, t=40, b=10))
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    else:
        st.info(M.AQI_UNAVAILABLE)
with c2:
    if status["aqi"] is not None:
        st.markdown(f"**{M.CATEGORY_MEANING[status['category']]}**")
        if status["pollutant"]:
            st.write(M.main_pollutant_line(status["pollutant"]))
    if last is not None:
        vals = [
            M.pollutant_value(p, last[raw[p]]) for p in M.POLLUTANT_LABEL if pd.notna(last[raw[p]])
        ]
        if vals:
            st.caption("Latest readings: " + " · ".join(vals))

b1, b2, b3 = st.columns(3)
if b1.button("Tomorrow's forecast", width="stretch"):
    ui.go("forecast")
if b2.button("Get health advice", width="stretch"):
    ui.go("health")
if b3.button("Compare cities", width="stretch"):
    ui.go("compare", cities=slug)

# ---------- trend ----------
st.subheader("Trend")
rng = st.query_params.get("range", "7d")
rng = st.pills("Range", list(RANGES), default=rng if rng in RANGES else "7d", key="range")
rng = rng or "7d"
st.query_params["range"] = rng
pol = (
    st.pills(
        "Measure",
        POLLS,
        default="aqi",
        key="pol",
        format_func=lambda p: "AQI" if p == "aqi" else M.POLLUTANT_LABEL[p],
    )
    or "aqi"
)
days = RANGES[rng]

if days <= 7:
    h = (
        hours30[hours30["ts"] > hours30["ts"].max() - pd.Timedelta(days=days)]
        if len(hours30)
        else hours30
    )
    x = h["ts"].dt.tz_convert(M.IST) if len(h) else []
    col = "aqi" if pol == "aqi" else raw[pol]
    y = h[col] if len(h) else []
    if pol == "aqi" and len(h):
        y = h["aqi"].where(h["aqi_valid"])
    title = f"Hourly {'AQI' if pol == 'aqi' else M.POLLUTANT_LABEL[pol]}, last {rng}"
    mean_now = pd.Series(y).mean() if len(h) else None
else:
    d = data.daily([slug], days)
    x = d["day"]
    col = {"aqi": "aqi_mean", "pm25": "pm25_mean", "pm10": "pm10_mean"}.get(pol)
    if col is None:
        st.caption("Daily history is kept for AQI, PM2.5 and PM10. Showing AQI.")
        col, pol = "aqi_mean", "aqi"
    y = d[col] if len(d) else []
    title = f"Daily {'AQI' if pol == 'aqi' else M.POLLUTANT_LABEL[pol]}, last {rng}"
    mean_now = pd.Series(y).mean() if len(d) else None
    if pol == "aqi" and len(d):
        bad = int((d["aqi_mean"] > 200).sum())
        st.markdown(M.takeaway_bad_days(bad, int(d["aqi_mean"].notna().sum())))

if pol == "aqi" and mean_now is not None and days <= 7 and pd.notna(mean_now):
    period = {"24h": "over the last 24 hours", "7d": "over the last 7 days"}[rng]
    st.markdown(M.takeaway_trend(name, mean_now, None, period))

if len(x):
    fig = go.Figure(
        go.Scatter(
            x=x,
            y=y,
            mode="lines",
            line=dict(color="#0E7C7B", width=2),
            connectgaps=False,
            name=title,
        )
    )
    if pol == "aqi":
        for lo, cat in [
            (0, "Good"),
            (51, "Satisfactory"),
            (101, "Moderate"),
            (201, "Poor"),
            (301, "Very Poor"),
            (401, "Severe"),
        ]:
            hi = {0: 50, 51: 100, 101: 200, 201: 300, 301: 400, 401: 500}[lo]
            fig.add_hrect(y0=lo, y1=hi, fillcolor=ui.colour(cat), opacity=0.12, line_width=0)
        ytitle = "AQI"
    else:
        ytitle = f"{M.POLLUTANT_LABEL[pol]} ({M.POLLUTANT_UNIT[pol]})"
    fig.update_layout(
        title=title,
        height=340,
        margin=dict(l=10, r=10, t=50, b=10),
        yaxis_title=ytitle,
        showlegend=False,
    )
    st.plotly_chart(fig, width="stretch")
    st.caption("Source: CPCB stations via OpenAQ; city value is the median across stations.")
else:
    st.info(M.reading_old(name, 24 * days))

# ---------- pollutant breakdown ----------
if last is not None:
    si = {p: last.get(f"si_{p}") for p in M.POLLUTANT_LABEL}
    si = {p: v for p, v in si.items() if pd.notna(v)}
    if si:
        st.subheader("What makes up the AQI")
        top = max(si, key=si.get)
        st.markdown(
            f"{M.POLLUTANT_LABEL[top]} has the highest sub-index ({int(si[top])}), "
            "so it sets the AQI."
        )
        order = sorted(si, key=si.get)
        cats = [cat_of(si[p]) for p in order]
        fig = go.Figure(
            go.Bar(
                x=[si[p] for p in order],
                y=[M.POLLUTANT_LABEL[p] for p in order],
                orientation="h",
                marker_color=[ui.colour(c) for c in cats],
                text=[f"{int(si[p])} · {c}" for p, c in zip(order, cats, strict=True)],
                textposition="outside",
            )
        )
        fig.update_layout(
            height=60 + 38 * len(order),
            margin=dict(l=10, r=40, t=10, b=10),
            xaxis_title="Sub-index",
            xaxis_range=[0, max(si.values()) * 1.25 + 10],
        )
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})

# ---------- patterns ----------
st.subheader("Patterns")
p1, p2 = st.columns(2)
with p1:
    # AQI is a 24-hour average, so it hides the daily cycle: use hourly PM2.5 instead
    hv = hours30[hours30["pm25_ugm3"].notna()] if len(hours30) else hours30
    if len(hv) >= 48:
        by = hv.assign(h=hv["ts"].dt.tz_convert(M.IST).dt.hour).groupby("h")["pm25_ugm3"].mean()
        base = pd.Timestamp("2026-01-01", tz=M.IST)
        st.markdown(
            M.takeaway_hours(
                base + pd.Timedelta(hours=int(by.idxmax())),
                base + pd.Timedelta(hours=int(by.idxmin())),
            )
        )
        labels = [M.clock(base + pd.Timedelta(hours=int(h))) for h in by.index]
        fig = go.Figure(go.Bar(x=labels, y=by.values, marker_color="#0E7C7B"))
        fig.update_layout(
            title="Average PM2.5 by hour, last 30 days",
            height=300,
            margin=dict(l=10, r=10, t=50, b=10),
            yaxis_title="PM2.5 (µg/m³)",
        )
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    else:
        st.caption("Not enough recent hours for a daily pattern yet.")
with p2:
    dall = data.daily([slug], None)
    dv = dall[dall["aqi_mean"].notna()] if len(dall) else dall
    if len(dv) >= 60:
        m = dv.groupby(dv["day"].dt.month)["aqi_mean"].mean()
        names = {i: pd.Timestamp(2026, i, 1).strftime("%b") for i in range(1, 13)}
        roll = pd.concat([m, m]).rolling(3).mean().iloc[len(m) :]
        end = int(roll.idxmax())
        months = [names[((end - k - 1) % 12) + 1] for k in (2, 1, 0)]
        st.markdown(M.takeaway_season(f"{months[0]}–{months[2]}", float(roll.max())))
        fig = go.Figure(
            go.Bar(
                x=[names[i] for i in m.index],
                y=m.values,
                marker_color=[ui.colour(c) for c in [cat_of(v) for v in m.values]],
            )
        )
        fig.update_layout(
            title=f"Average AQI by month, since {dv['day'].min():%b %Y}",
            height=300,
            margin=dict(l=10, r=10, t=50, b=10),
            yaxis_title="AQI",
        )
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    else:
        st.caption("Not enough history for a seasonal pattern yet.")

# ---------- download ----------
if len(dall):
    csv = dall.drop(columns=["slug"]).to_csv(index=False).encode()
    st.caption(M.csv_ready(name, dall["day"].min().date(), dall["day"].max().date()))
    st.download_button("Download CSV", csv, file_name=f"{slug}-daily-aqi.csv", mime="text/csv")

ui.footer()
