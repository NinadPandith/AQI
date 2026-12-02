"""Streamlit entry point: page setup, navigation, shared sidebar, error handling.

APP_DATABASE_URL=... uv run streamlit run app/main.py
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "src")]  # app helpers + the aqi package

import messages as M  # noqa: E402
import streamlit as st  # noqa: E402
import ui  # noqa: E402

import data  # noqa: E402

st.set_page_config(page_title=M.APP_TITLE, page_icon=":material/air:", layout="wide")
st.markdown(ui.CSS, unsafe_allow_html=True)

pages = {
    "home": st.Page(
        "views/home.py", title=M.PAGE["home"], icon=":material/map:", url_path="map", default=True
    ),
    "city": st.Page(
        "views/city.py", title=M.PAGE["city"], icon=":material/location_city:", url_path="city"
    ),
    "forecast": st.Page(
        "views/forecast.py",
        title=M.PAGE["forecast"],
        icon=":material/query_stats:",
        url_path="forecast",
    ),
    "health": st.Page(
        "views/health.py", title=M.PAGE["health"], icon=":material/favorite:", url_path="health"
    ),
    "compare": st.Page(
        "views/compare.py",
        title=M.PAGE["compare"],
        icon=":material/compare_arrows:",
        url_path="compare",
    ),
    "about": st.Page(
        "views/about.py", title=M.PAGE["about"], icon=":material/info:", url_path="about"
    ),
}
st.session_state["pages"] = pages
page = st.navigation(list(pages.values()))

try:
    ui.current_city()
    ui.sidebar()
    ui.show_messages()
    page.run()
except data.DataUnavailable:
    st.error(M.DB_DOWN_NO_SNAPSHOT)
    if st.button(M.TRY_AGAIN):
        data.retry()
        st.rerun()
