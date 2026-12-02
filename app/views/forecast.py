"""Forecast — tomorrow card, 48h line with band, drivers, predicted vs actual, accuracy."""

from datetime import UTC, datetime

import messages as M
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import ui

import data
from aqi.aqi_calc import category as cat_of

slug = ui.need_city()
name = ui.city_name(slug)
st.title(M.PAGE["forecast"])
status = ui.header(slug)
cities = ui.city_frame()
info = cities[cities["slug"] == slug].iloc[0]
now = datetime.now(UTC)

fc = data.forecast_latest(slug)
fc = fc[fc["target_ts"] > pd.Timestamp(now)]


def nearest_with_forecast() -> str | None:
    pool = cities[cities["has_forecast"] & (cities["slug"] != slug)]
    if pool.empty:
        return None
    best, _ = ui.nearest(info["lat"], info["lon"], pool.reset_index(drop=True))
    return best


if fc.empty:
    if not info["has_forecast"]:
        st.info(M.no_forecast(name, int(info["valid_days"])))
    else:
        st.info(M.forecast_pending(name))
    if other := nearest_with_forecast():
        other_name = ui.city_name(other)
        if st.button(f"See forecast for {other_name}"):
            ui.set_city(other)
            st.rerun()
else:
    rows = {int(r.horizon_h): r for r in fc.itertuples()}
    issued = fc["issued_at"].max().to_pydatetime()
    if (now - issued).total_seconds() > 30 * 3600:
        st.caption(
            f"This forecast was made {M.day(issued)} at {M.clock(issued)}; "
            "today's update hasn't arrived yet."
        )

    # ---------- summary cards ----------
    cols = st.columns(len(rows))
    for col, h in zip(cols, sorted(rows), strict=True):
        r = rows[h]
        target = r.target_ts.to_pydatetime()
        with col.container(border=True):
            st.markdown(f"**{M.day(target).capitalize()}**, {M.clock(target)}")
            st.markdown(
                f'<div class="aq-big">{M.around(r.aqi_pred).replace("around ", "~")}</div>'
                f"{ui.chip(r.category_pred)}",
                unsafe_allow_html=True,
            )
            st.write(
                M.forecast_sentence(
                    h,
                    target,
                    r.confidence_word,
                    r.aqi_pred,
                    r.aqi_lo,
                    r.aqi_hi,
                    r.category_pred,
                    status["aqi"],
                )
            )
            st.caption(f"Likely range: AQI {r.aqi_lo}–{r.aqi_hi}")

    # ---------- 48h line ----------
    st.subheader("Next 48 hours")
    recent = data.hourly(slug, 2)
    recent = recent[recent["aqi_valid"]]
    fig = go.Figure()
    if len(recent):
        fig.add_trace(
            go.Scatter(
                x=recent["ts"].dt.tz_convert(M.IST),
                y=recent["aqi"],
                mode="lines",
                name="Measured",
                line=dict(color="#555", width=2),
                hovertemplate="AQI %{y} · %{x|%-I %p}<extra>Measured</extra>",
            )
        )
    start_ts = (
        recent["ts"].iloc[-1] if len(recent) else fc["target_ts"].min() - pd.Timedelta(hours=24)
    )
    start_aqi = float(recent["aqi"].iloc[-1]) if len(recent) else None
    xs = [start_ts] + [rows[h].target_ts for h in sorted(rows)]
    xs = [pd.Timestamp(x).tz_convert(M.IST) for x in xs]
    pred = [start_aqi] + [rows[h].aqi_pred for h in sorted(rows)]
    lo = [start_aqi] + [rows[h].aqi_lo for h in sorted(rows)]
    hi = [start_aqi] + [rows[h].aqi_hi for h in sorted(rows)]
    if start_aqi is None:
        xs, pred, lo, hi = xs[1:], pred[1:], lo[1:], hi[1:]
    fig.add_trace(
        go.Scatter(x=xs, y=hi, mode="lines", line=dict(width=0), hoverinfo="skip", showlegend=False)
    )
    fig.add_trace(
        go.Scatter(
            x=xs,
            y=lo,
            mode="lines",
            line=dict(width=0),
            fill="tonexty",
            fillcolor="rgba(14,124,123,0.18)",
            name="Likely range",
            hoverinfo="skip",
        )
    )
    cats = [cat_of(p) for p in pred]
    fig.add_trace(
        go.Scatter(
            x=xs,
            y=pred,
            mode="lines+markers",
            name="Forecast",
            line=dict(color="#0E7C7B", width=3, dash="dot"),
            marker=dict(
                size=10, color=[ui.colour(c) for c in cats], line=dict(color="#222", width=1)
            ),
            customdata=cats,
            hovertemplate="AQI %{y:.0f} · %{customdata} · %{x|%-I %p, %a}<extra>Forecast</extra>",
        )
    )
    fig.update_layout(
        height=340,
        margin=dict(l=10, r=10, t=10, b=10),
        yaxis_title="AQI",
        showlegend=False,
        hovermode="closest",
        xaxis=dict(tickformat="%-I %p<br>%-d %b"),
    )
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    st.caption("Grey: measured. Dotted: forecast, with the likely range shaded.")

    # ---------- drivers ----------
    drivers = rows[min(rows)].drivers or []
    if drivers:
        st.subheader("Why")
        for d in drivers[:3]:
            arrow = (
                ":material/arrow_upward:" if d["direction"] == "up" else ":material/arrow_downward:"
            )
            st.markdown(f"{arrow} {d['words']}")

# ---------- predicted vs actual ----------
st.subheader("Forecast vs what happened, last 30 days")
h_param = st.query_params.get("h", "24")
horizon = (
    st.segmented_control(
        "Forecast horizon",
        [24, 48],
        default=48 if h_param == "48" else 24,
        format_func=lambda h: f"{h} hours ahead",
        key="horizon",
    )
    or 24
)
st.query_params["h"] = str(horizon)
hist = data.forecast_history(slug, horizon)
if hist.empty:
    st.caption("Forecasts are checked against what happened once their time has passed.")
else:
    x = hist["target_ts"].dt.tz_convert(M.IST)
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=x,
            y=hist["aqi_hi"],
            mode="lines",
            line=dict(width=0),
            hoverinfo="skip",
            showlegend=False,
        )
    )
    fig.add_trace(
        go.Scatter(
            x=x,
            y=hist["aqi_lo"],
            mode="lines",
            line=dict(width=0),
            fill="tonexty",
            fillcolor="rgba(14,124,123,0.15)",
            hoverinfo="skip",
            name="Likely range",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=x,
            y=hist["aqi_pred"],
            mode="lines+markers",
            name="Forecast",
            line=dict(color="#0E7C7B", dash="dot"),
            hovertemplate="Forecast AQI %{y} · %{x|%-d %b, %-I %p}<extra></extra>",
        )
    )
    done = hist[hist["aqi_actual"].notna()]
    fig.add_trace(
        go.Scatter(
            x=done["target_ts"].dt.tz_convert(M.IST),
            y=done["aqi_actual"],
            mode="lines+markers",
            name="Actual",
            line=dict(color="#555"),
            hovertemplate="Actual AQI %{y} · %{x|%-d %b, %-I %p}<extra></extra>",
        )
    )
    fig.update_layout(
        height=320,
        margin=dict(l=10, r=10, t=10, b=10),
        yaxis_title="AQI",
        legend=dict(orientation="h", y=1.1),
        xaxis=dict(type="date", tickformat="%-d %b"),
    )
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})

# ---------- accuracy card ----------
with st.container(border=True):
    st.markdown("**How accurate are these forecasts?**")
    acc = data.accuracy(slug)
    acc = acc[(acc["horizon_h"] == horizon) & (acc["n_scored"] >= 10)]
    overall = data.accuracy_overall()
    overall = overall[(overall["horizon_h"] == horizon) & (overall["n_scored"] >= 50)]
    model = data.model_live()
    if len(acc):
        a = acc.iloc[0]
        st.write(
            M.takeaway_accuracy(a["mae"])
            + " "
            + M.accuracy_vs_baseline(a["mae"], a["baseline_mae"])
        )
        st.write(M.category_right(a["category_acc"]))
        st.caption(f"{name}, {int(a['n_scored'])} forecasts checked.")
    elif len(overall):
        a = overall.iloc[0]
        st.write(
            M.takeaway_accuracy(a["mae"])
            + " "
            + M.accuracy_vs_baseline(a["mae"], a["baseline_mae"])
        )
        st.write(M.category_right(a["category_acc"]))
        st.caption(f"All cities; not enough checked forecasts for {name} yet.")
    elif model is not None:
        mae = model["val_mae_24h"] if horizon == 24 else model["val_mae_48h"]
        line = M.test_accuracy(mae)
        if horizon == 24 and pd.notna(model["baseline_mae_24h"]):
            line += " " + M.accuracy_vs_baseline(mae, model["baseline_mae_24h"])
        st.write(line)
        st.caption(
            "Live accuracy appears here once forecasts have been checked against real readings."
        )
    st.page_link(st.session_state["pages"]["about"], label="How we forecast")

st.caption(M.DISCLAIMER_FORECAST)
ui.footer()
