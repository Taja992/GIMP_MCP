"""The gimp-viewer page: two tabs, Live and Eval runs (gimp-viewer runs this file).

Streamlit's navigation shows each tab's file as its own page, like routes in a
Blazor app: live_view.py follows the activity log, results_view.py shows saved
gimp-agent --eval runs.
"""

import streamlit as st

st.set_page_config(page_title="GIMP MCP viewer", page_icon=":material/monitoring:", layout="wide")
tabs = [
    st.Page("live_view.py", title="Live", icon=":material/monitoring:", default=True),
    st.Page("results_view.py", title="Eval runs", icon=":material/fact_check:"),
]
st.navigation(tabs, position="top").run()
