"""The gimp-viewer page: two tabs, Live and Eval runs (gimp-viewer runs this file).

Streamlit's navigation shows each tab's file as its own page, like routes in a
Blazor app: live_view.py follows the activity log, results_view.py shows saved
gimp-agent --eval runs. The look (dark and light) comes from theme.py.
"""

from pathlib import Path

import streamlit as st

LOGO = Path(__file__).with_name("logo.svg")

st.set_page_config(page_title="Gimp_MCP viewer", page_icon=":material/monitoring:", layout="wide")
st.logo(str(LOGO), size="large")
tabs = [
    st.Page("live_view.py", title="Live", icon=":material/monitoring:", default=True),
    st.Page("results_view.py", title="Eval runs", icon=":material/fact_check:"),
]
st.navigation(tabs, position="top").run()
