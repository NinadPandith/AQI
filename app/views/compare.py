"""Compare cities — overlaid daily AQI, days by category, year-over-year change."""

from datetime import date

import messages as M
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import ui

import data

st.title(M.PAGE["compare"])
cities = ui.city_frame()
labels = {r.slug: r.name for r in cities.itertuples()}
RANGES = {"30d": 30, "1y": 365, "all": None}
PALETTE = ["#0E7C7B", "#7A4DB3", "#D1495B", "#E09F3E"]

slug = ui.current_city()
param = [s for s in st.query_params.get("cities", "").split(",") if s in labels]
start = param or ([slug] if slug else [])
picked = st.multiselect(
    "Cities",
    list(labels),
    default=start[:4],
    format_func=labels.get,
    max_selections=4,
    placeholder=M.CITY_SEARCH_HELP,
    help=M.COMPARE_LIMIT,
)
st.query_params["cities"] = ",".join(picked)
if len(picked) < 2:
    st.info("Pick at least 2 cities to compare.")
    ui.footer()
    st.stop()

rng = (
    st.pills(
        "Range",
        list(RANGES),
        default=st.query_params.get("range", "1y")
        if st.query_params.get("range") in RANGES
        else "1y",
        key="cmp_range",
    )
    or "1y"
)
st.query_params["range"] = rng
d = data.daily(picked, RANGES[rng])
d = d[d["aqi_mean"].notna()]
period = {"30d": "in the last 30 days", "1y": "in the last year", "all": "since records began"}[rng]

# ---------- takeaway ----------
bad = d[d["aqi_mean"] > 200].groupby("slug").size().reindex(picked, fill_value=0)
a, b = bad.idxmax(), bad.idxmin()
st.markdown(M.takeaway_compare(labels[a], labels[b], int(bad[a] - bad[b]), period))

# ---------- overlay ----------
fig = go.Figure()
for i, s in enumerate(picked):
    g = d[d["slug"] == s]
    if rng != "30d":
        g = g.set_index("day")["aqi_mean"].rolling("7D").mean().reset_index()
    fig.add_trace(
        go.Scatter(
            x=g["day"],
            y=g["aqi_mean"],
            mode="lines",
            name=labels[s],
            line=dict(color=PALETTE[i], width=2),
            hovertemplate=f"{labels[s]} · AQI %{{y:.0f}} · %{{x|%-d %b %Y}}<extra></extra>",
        )
    )
fig.update_layout(
    title="Daily AQI" + ("" if rng == "30d" else " (7-day average)"),
    height=360,
    margin=dict(l=10, r=10, t=50, b=10),
    yaxis_title="AQI",
    legend=dict(orientation="h", y=-0.15),
)
st.plotly_chart(fig, width="stretch")

# ---------- days by category ----------
counts = (
    d.groupby(["slug", "category"])
    .size()
    .unstack(fill_value=0)
    .reindex(index=picked, columns=M.CATEGORIES, fill_value=0)
)
fig = go.Figure()
for cat in M.CATEGORIES:
    fig.add_trace(
        go.Bar(
            y=[labels[s] for s in counts.index],
            x=counts[cat],
            name=cat,
            orientation="h",
            marker_color=ui.colour(cat),
            marker_line=dict(color="#333", width=0.5),
            hovertemplate=f"%{{y}} · %{{x}} {cat} days<extra></extra>",
        )
    )
fig.update_layout(
    barmode="stack",
    title=f"Days by category, {period.removeprefix('in ')}",
    height=120 + 50 * len(picked),
    margin=dict(l=10, r=10, t=50, b=10),
    xaxis_title="Days",
    legend=dict(orientation="h", y=-0.45, traceorder="normal"),
)
st.plotly_chart(fig, width="stretch")

# ---------- year over year ----------
st.subheader("This year vs last year")
today = date.today()
full = data.daily(picked, 800)
full = full[full["aqi_mean"].notna()]
rows = []
for s in picked:
    g = full[full["slug"] == s]
    this = g[g["day"] >= pd.Timestamp(today.year, 1, 1)]
    last = g[
        (g["day"] >= pd.Timestamp(today.year - 1, 1, 1))
        & (g["day"] <= pd.Timestamp(today.year - 1, today.month, today.day))
    ]
    if len(this) and len(last):
        pct = (this["aqi_mean"].mean() - last["aqi_mean"].mean()) / last["aqi_mean"].mean() * 100
        rows.append(
            {
                "slug": s,
                "City": labels[s],
                f"Average AQI {today.year}": round(this["aqi_mean"].mean()),
                f"Same period {today.year - 1}": round(last["aqi_mean"].mean()),
                "Change": M.change(pct),
            }
        )
if rows:
    yoy = pd.DataFrame(rows)
    st.caption(f"1 Jan to {today.day} {today:%b} each year. Select a row to open that city.")
    ev = st.dataframe(
        yoy.drop(columns=["slug"]),
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="yoy",
        width="stretch",
    )
    if ev and ev.selection.rows:
        ui.set_city(yoy.loc[ev.selection.rows[0], "slug"])
        ui.go("city")
else:
    st.caption("Not enough history to compare years yet.")

st.caption("Source: CPCB stations via OpenAQ; daily values need 16+ valid hours.")
ui.footer()
