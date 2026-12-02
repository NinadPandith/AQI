"""Home — live India map, your-city card, worst/best now."""

import messages as M
import pydeck as pdk
import streamlit as st
import ui

import data

slug = ui.current_city()
latest = data.latest()
cities = ui.city_frame()

st.title(M.PAGE["home"])

# ---------- your city / first visit ----------
if slug:
    s = ui.city_status(slug)
    name = ui.city_name(slug)
    with st.container(border=True):
        if s["aqi"] is None:
            st.markdown(f"**{name}**")
            st.write(M.AQI_UNAVAILABLE)
        else:
            c1, c2 = st.columns([1, 2], vertical_alignment="center")
            c1.markdown(
                f'<div class="aq-big">{s["aqi"]}</div>{ui.chip(s["category"])}',
                unsafe_allow_html=True,
            )
            c2.markdown(f"**{M.your_city(name, s['category'])}**")
            c2.write(M.CATEGORY_MEANING[s["category"]])
            if s["hours_old"] > ui.STALE_HOURS:
                c2.caption(M.reading_old(name, s["hours_old"]))
        b1, b2, b3 = st.columns(3)
        if b1.button("See forecast", width="stretch"):
            ui.go("forecast")
        if b2.button("Get health advice", width="stretch"):
            ui.go("health")
        if b3.button("See city details", width="stretch"):
            ui.go("city")
else:
    if bad := st.session_state.pop("bad_city", None):
        st.warning(M.unknown_city(bad))
    with st.container(border=True):
        st.markdown(f"**{M.LOCATION_PROMPT}**")
        c1, c2 = st.columns(2)
        with c1:
            ui.location_button("home_geo")
        with c2:
            ui.city_picker("home_city", label=M.CHOOSE_CITY)
        ui.quick_picks("home_quick")

# ---------- map ----------
st.subheader("Air quality now, by city")
if latest.empty:
    st.info(M.dataset_delayed(24))
else:
    shown = st.pills(
        "Show categories",
        M.CATEGORIES,
        selection_mode="multi",
        default=M.CATEGORIES,
        key="map_cats",
    )
    df = latest[latest["category"].isin(shown or [])].copy()
    n_bad = int((latest["aqi"] > 200).sum())
    st.markdown(M.takeaway_map(n_bad, len(latest)))

    df["color"] = df["category"].map(lambda c: list(ui._hex_rgb(ui.colour(c))) + [220])
    df["updated"] = df["ts"].map(lambda t: M.updated_ago(t.to_pydatetime()))
    df["label"] = [M.aqi_label(a, c) for a, c in zip(df["aqi"], df["category"], strict=True)]
    df["radius"] = 9000 + df["aqi"].clip(0, 500) * 40
    layer = pdk.Layer(
        "ScatterplotLayer",
        data=df[["slug", "name", "lat", "lon", "color", "label", "updated", "radius"]],
        id="cities",
        get_position="[lon, lat]",
        get_fill_color="color",
        get_radius="radius",
        radius_min_pixels=4,
        radius_max_pixels=18,
        pickable=True,
        stroked=True,
        get_line_color=[40, 40, 40, 160],
        line_width_min_pixels=1,
    )
    deck = pdk.Deck(
        layers=[layer],
        initial_view_state=pdk.ViewState(latitude=22.5, longitude=80.0, zoom=3.6),
        tooltip={"html": "<b>{name}</b><br/>{label}<br/>{updated}"},
    )
    event = st.pydeck_chart(
        deck,
        on_select="rerun",
        selection_mode="single-object",
        key="map",
        height=520,
        alt=M.takeaway_map(n_bad, len(latest)),
    )
    picked = (event.selection.objects or {}).get("cities") if event else None
    if picked:
        ui.set_city(picked[0]["slug"])
        ui.go("city")
    st.caption(f"Source: CPCB monitoring stations via OpenAQ. {M.updated_ago(latest['ts'].max())}.")

    # ---------- worst / best now ----------
    st.subheader("Worst and best right now")
    st.caption("Select a row to open that city.")
    table = latest.assign(
        City=latest["name"] + ", " + latest["state"],
        AQI=latest["aqi"].astype(int),
        Category=latest["category"],
        Pollutant=latest["main_pollutant"].map(M.POLLUTANT_LABEL),
    )
    worst = table.sort_values("aqi", ascending=False).head(10).reset_index(drop=True)
    best = table.sort_values("aqi").head(10).reset_index(drop=True)
    col_cfg = {"City": st.column_config.TextColumn(width="large")}
    left, right = st.columns(2)
    for box, title, t, key in [
        (left, "10 worst", worst, "worst"),
        (right, "10 best", best, "best"),
    ]:
        with box:
            st.markdown(f"**{title}**")
            styled = t[["City", "AQI", "Category", "Pollutant"]].style.map(
                lambda c: f"background-color:{ui.colour(c)};color:{ui.text_on(ui.colour(c))}",
                subset=["Category"],
            )
            ev = st.dataframe(
                styled,
                hide_index=True,
                on_select="rerun",
                selection_mode="single-row",
                key=f"tbl_{key}",
                column_config=col_cfg,
                width="stretch",
            )
            if ev and ev.selection.rows:
                ui.set_city(t.loc[ev.selection.rows[0], "slug"])
                ui.go("city")

ui.footer()
