"""Shared layout and state: selected city (URL + session), sidebar, header strip, footer.

City priority on load (App Flow → Navigation rules): URL `city` → last city in
the session → browser location (only when the user asks) → city picker.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from pathlib import Path

import messages as M
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

import data

STALE_HOURS = 3  # a city reading older than this is shown greyed
PIPELINE_STALE_MIN = 120
POPULAR = ["delhi", "mumbai", "bengaluru", "kolkata", "chennai", "hyderabad"]
NEAR_KM = 50

_geo = components.declare_component(
    "geolocation", path=str(Path(__file__).parent / "components" / "geolocation")
)

CSS = """
<style>
.aq-chip {display:inline-block; padding:2px 10px; border-radius:999px; font-weight:600;
  font-size:0.9rem; border:1px solid rgba(0,0,0,.15); white-space:nowrap;}
.aq-header {display:flex; flex-wrap:wrap; gap:.5rem 1rem; align-items:center;
  padding:.6rem .9rem; border-radius:12px; border:1px solid rgba(128,128,128,.25);
  margin-bottom:.75rem;}
.aq-header .city {font-size:1.25rem; font-weight:700;}
.aq-header .num {font-size:1.6rem; font-weight:800; line-height:1;}
.aq-header.stale {opacity:.55;}
.aq-muted {color: rgba(128,128,128,1); font-size:.9rem;}
.aq-badge {display:inline-block; padding:2px 8px; border-radius:6px; font-size:.85rem;}
.aq-badge.ok {background:rgba(0,176,80,.12);} .aq-badge.late {background:#FFE7B3; color:#5c3d00;}
.aq-card {padding:1rem 1.1rem; border-radius:12px; border:1px solid rgba(128,128,128,.25);}
.aq-big {font-size:2.6rem; font-weight:800; line-height:1.05;}
</style>
"""


# ---------- colours ----------


def _hex_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _lum(rgb) -> float:
    def ch(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (ch(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def text_on(colour: str) -> str:
    """Black or white text, whichever has more contrast on this colour."""
    lum = _lum(_hex_rgb(colour))
    return "#000000" if (lum + 0.05) / 0.05 >= 1.05 / (lum + 0.05) else "#FFFFFF"


def colour(cat: str | None) -> str:
    return M.CATEGORY_COLOUR.get(cat or "", "#BDBDBD")


def chip(cat: str, text: str | None = None) -> str:
    bg = colour(cat)
    return f'<span class="aq-chip" style="background:{bg};color:{text_on(bg)}">{text or cat}</span>'


# ---------- city state ----------


def city_frame() -> pd.DataFrame:
    return data.cities()


def city_name(slug: str) -> str:
    c = city_frame()
    row = c[c["slug"] == slug]
    return row["name"].iloc[0] if len(row) else slug


def set_city(slug: str) -> None:
    st.session_state["city"] = slug
    st.query_params["city"] = slug


def current_city() -> str | None:
    """Resolve the city from the URL or the session; flags an unknown URL city."""
    cities = city_frame()
    known = set(cities["slug"])
    url = st.query_params.get("city")
    if url:
        if url in known:
            st.session_state["city"] = url
            return url
        st.session_state["bad_city"] = url
        st.query_params.pop("city", None)
    slug = st.session_state.get("city")
    if slug in known:
        st.query_params["city"] = slug
        return slug
    return None


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def nearest(lat: float, lon: float, cities: pd.DataFrame) -> tuple[str, float]:
    d = cities.apply(lambda r: haversine_km(lat, lon, r["lat"], r["lon"]), axis=1)
    i = d.idxmin()
    return cities.loc[i, "slug"], float(d[i])


def location_button(key: str) -> None:
    """'Use my location': browser geolocation -> nearest city."""
    val = _geo(label=M.USE_LOCATION, key=key, default=None)
    if not val or st.session_state.get(f"{key}_seen") == val.get("t"):
        return
    st.session_state[f"{key}_seen"] = val.get("t")
    if "error" in val:
        st.session_state["geo_msg"] = ("info", M.LOCATION_DENIED)
        return
    slug, km = nearest(val["lat"], val["lon"], city_frame())
    set_city(slug)
    if km > NEAR_KM:
        st.session_state["geo_msg"] = ("info", M.no_station_near(city_name(slug), km))
    st.rerun()


def city_picker(key: str, label: str = M.SEARCH_CITIES) -> None:
    cities = city_frame()
    labels = {r.slug: f"{r.name}, {r.state}" for r in cities.itertuples()}
    cur = st.session_state.get("city")
    options = list(labels)
    choice = st.selectbox(
        label,
        options,
        index=options.index(cur) if cur in options else None,
        format_func=labels.get,
        placeholder=M.CITY_SEARCH_HELP,
        key=key,
    )
    if choice and choice != cur:
        set_city(choice)
        st.rerun()


def quick_picks(key: str) -> None:
    cities = city_frame()
    picks = [s for s in POPULAR if s in set(cities["slug"])]
    cols = st.columns(3)
    for i, slug in enumerate(picks):
        if cols[i % 3].button(city_name(slug), key=f"{key}_{slug}", width="stretch"):
            set_city(slug)
            st.rerun()


# ---------- shared chrome ----------


def freshness_badge() -> None:
    f = data.freshness()
    if f is None:
        return
    ts = pd.Timestamp(f["latest_ts"]).to_pydatetime()
    mins = (datetime.now(UTC) - ts).total_seconds() / 60
    if mins > PIPELINE_STALE_MIN:
        st.markdown(
            f'<span class="aq-badge late">{M.dataset_delayed(mins / 60)}</span>',
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            f'<span class="aq-badge ok">{M.updated_ago(ts, datetime.now(UTC))}</span>',
            unsafe_allow_html=True,
        )


def sidebar() -> None:
    with st.sidebar:
        city_picker("sidebar_city")
        location_button("sidebar_geo")
        freshness_badge()


def city_status(slug: str) -> dict:
    """Latest reading for the header: AQI (maybe stale) or raw readings when invalid."""
    lat = data.latest()
    row = lat[lat["slug"] == slug]
    if len(row):
        r = row.iloc[0]
        return {
            "aqi": int(r["aqi"]),
            "category": r["category"],
            "pollutant": r["main_pollutant"],
            "hours_old": float(r["hours_old"]),
            "ts": r["ts"],
        }
    return {"aqi": None}


def header(slug: str) -> dict:
    s = city_status(slug)
    name = city_name(slug)
    if s["aqi"] is None:
        st.markdown(
            f'<div class="aq-header"><span class="city">{name}</span>'
            f'<span class="aq-muted">AQI unavailable</span></div>',
            unsafe_allow_html=True,
        )
        return s
    stale = s["hours_old"] > STALE_HOURS
    pol = M.POLLUTANT_LABEL.get(s["pollutant"] or "", "")
    st.markdown(
        f'<div class="aq-header{" stale" if stale else ""}" role="status" '
        f'aria-label="{M.header_strip(name, s["aqi"], s["category"], s["pollutant"])}">'
        f'<span class="city">{name}</span>'
        f'<span class="num" style="color:inherit">AQI {s["aqi"]}</span>'
        f"{chip(s['category'])}"
        f'<span class="aq-muted">{pol}</span></div>',
        unsafe_allow_html=True,
    )
    if stale:
        st.caption(M.reading_old(name, s["hours_old"]))
    return s


def footer() -> None:
    st.divider()
    st.caption(f"{M.SOURCES_FOOTER} {M.DISCLAIMER_FOOTER}")
    st.page_link(st.session_state["pages"]["about"], label=M.PAGE["about"])


def go(page: str, **params) -> None:
    """Switch page, keeping the city (and any page params) in the URL."""
    qp = {"city": st.session_state.get("city")} | params
    st.switch_page(st.session_state["pages"][page], query_params={k: v for k, v in qp.items() if v})


def need_city() -> str:
    """The current city, or a picker and stop."""
    slug = current_city()
    if slug:
        return slug
    if bad := st.session_state.pop("bad_city", None):
        st.warning(M.unknown_city(bad))
    st.info(M.PICK_CITY_FIRST)
    city_picker("need_city")
    quick_picks("need_city_quick")
    st.stop()


def show_messages() -> None:
    if msg := st.session_state.pop("geo_msg", None):
        getattr(st, msg[0])(msg[1])
    if ts := st.session_state.get("snapshot_from"):
        c1, c2 = st.columns([4, 1])
        c1.warning(M.db_down(ts))
        if c2.button(M.TRY_AGAIN, key="retry_snapshot"):
            data.retry()
            st.rerun()
