"""Web UI.  Run with:  streamlit run app.py"""
import os

import streamlit as st

from agent import DB_PATH, ask, get_schema

st.set_page_config(page_title="Text-to-SQL Agent", page_icon="🗃️", layout="wide")
st.title("🗃️ Text-to-SQL Agent")
st.caption("Ask questions about your database in plain English. The agent writes and runs the SQL.")

if not os.path.exists(DB_PATH):
    st.error(f"Database '{DB_PATH}' not found. Run `python setup_db.py` first.")
    st.stop()

if not os.getenv("ANTHROPIC_API_KEY"):
    st.warning("ANTHROPIC_API_KEY is not set. Create a `.env` file (see `.env.example`).")

EXAMPLES = [
    "How many customers do we have in each city?",
    "Top 5 products by total revenue",
    "Monthly revenue for 2025",
    "Which customers have never placed an order?",
    "What percentage of orders were cancelled?",
    "Average order value per category",
]

with st.sidebar:
    st.header("Try an example")
    for ex in EXAMPLES:
        if st.button(ex, use_container_width=True):
            st.session_state["pending"] = ex
    with st.expander("Database schema"):
        st.code(get_schema(), language="text")

if "history" not in st.session_state:
    st.session_state["history"] = []

question = st.chat_input("e.g. Which city has the most customers?") or st.session_state.pop("pending", None)

if question:
    with st.spinner("Thinking..."):
        st.session_state["history"].append(ask(question))

for r in reversed(st.session_state["history"]):
    with st.container(border=True):
        st.markdown(f"**🧑 {r.question}**")
        if r.error:
            st.error(r.answer)
            st.caption(f"Last error: {r.error}")
        else:
            st.success(r.answer)
        st.code(r.sql, language="sql")
        if r.attempts > 1:
            st.caption(f"Self-corrected after {r.attempts - 1} failed attempt(s).")
        if not r.data.empty:
            st.dataframe(r.data, use_container_width=True)
