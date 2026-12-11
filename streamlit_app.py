# ============================================================
# P11 Conversational Shopping Advisor
# ------------------------------------------------------------
# This application provides an interactive, AI-powered shopping
# assistant that helps users find suitable headphones,
# mechanical keyboards, and monitors based on their preferences.
#
# Key Features:
# - Conversational product search and recommendations
# - Budget and brand-based filtering
# - Product feature and requirement tracking
# - Persistent session-based shopping preferences
# - SQLite database integration
# - Interactive Streamlit chat interface
# - Optional debugging and execution trace details
#
# Built using Python, Streamlit, SQLite, and an LLM-based
# conversational recommendation engine.
# ============================================================
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

import streamlit as st

from src.shopadvisor.advisor import Advisor, WELCOME
from src.shopadvisor.models import Constraints, format_price
from src.shopadvisor.storage import DEFAULT_DB, Store

st.set_page_config(page_title="Shopping Advisor", page_icon="🛍️", layout="wide")

st.markdown(
    """
    <style>
      [data-testid="stMainBlockContainer"] {max-width: 970px; padding-top: 3.05rem;}
      [data-testid="stSidebar"] {border-right: 1px solid #cdded3;}
      [data-testid="stSidebarContent"] {padding-top: .95rem;}
      [data-testid="stChatMessage"] {
        background-color: #fff;
        border: 1px solid #dbe8df;
        border-radius: 16px;
        margin: 0.26rem 0;
        padding: 0.95rem 1.1rem;
      }
      [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {
        background-color: #eff4ef;
      }
      [data-testid="stChatMessageContent"] p {line-height: 1.55;}
      [data-testid="stChatMessageContent"] li {margin: .37rem 0;}
      [data-testid="stChatMessageContent"] code {color: #125e51; background: #edf5ee;}
      [data-testid="stChatInput"] {border: 1px solid #9cbbac; border-radius: 14px;}
      .ad-hero {background: #163d34; color: #fff; padding: 1.6rem 2rem 1.65rem;
        border-radius: 18px; border-left: .42rem solid #93cb9a; margin-bottom: .18rem;}
      .ad-tags {font-size: .75rem; letter-spacing: .14em; text-transform: uppercase;
        font-weight: 750; color: #bce0c3;}
      .ad-hero h1 {font: 500 clamp(2rem, 5vw, 3.65rem)/1.1 Georgia, serif;
        color: #fff; letter-spacing: -.04em; margin: .3rem 0 .44rem; padding: 0;}
      .ad-hero p {color: #e0eee4; margin: 0; max-width: 36rem;}
      .ad-memory {color: #376052; font-size: .8rem; text-transform: uppercase;
        font-weight: 700; letter-spacing: .07em; margin: 0 0 .19rem;}
      @media (max-width: 670px) {
        [data-testid="stMainBlockContainer"] {padding-top: 2.7rem;}
        .ad-hero {padding: 1.2rem 1rem; border-radius: 12px;}
        .ad-hero h1 {font-size: 2.1rem;}
        [data-testid="stChatMessage"] {padding: .65rem;}
      }
    </style>
    """,
    unsafe_allow_html=True,
)

@st.cache_resource
def get_advisor(path: Path) -> Advisor:
    return Advisor(Store(path))

try:
    advisor = get_advisor(Path(os.environ.get("SHOP_ADVISOR_DB", str(DEFAULT_DB))))
except (OSError, ValueError, sqlite3.Error):
    st.error("Check the catalogue, database path and model configuration before starting the advisor.")
    st.stop()

if "session_id" not in st.session_state:
    st.session_state.update(session_id=uuid4().hex, transcript=[], requirements=Constraints())

def submit(message: str) -> None:
    result = advisor.turn(st.session_state.session_id, message)
    st.session_state.transcript.append((message, result))
    if result.after is not None:
        st.session_state.requirements = result.after


st.markdown(
    """
    <div class="ad-hero">
      <div class="ad-tags">LLM-assisted search · Synthetic catalogue · Rupees</div>
      <h1>Shopping Advisor</h1>
      <p>Find headphones, keyboards and monitors that fit your requirements.</p>
    </div>
    """,
    unsafe_allow_html=True,
)
if not st.session_state.transcript:
    st.caption("Try an example")
    first, second, third = st.columns(3)
    for column, label, message in (
        (first, "Headphones under 5,000 rupees", "headphones under 5,000 rupees"),
        (second, "Mechanical keyboards", "mechanical keyboards"),
        (third, "Monitors with USB-C", "monitors with USB-C"),
    ):
        column.button(label, on_click=submit, args=(message,), width="stretch")

with st.sidebar:
    st.subheader("Saved requirements")
    state = st.session_state.requirements
    st.markdown('<p class="ad-memory">Category</p>', unsafe_allow_html=True)
    st.write(state.category.title() if state.category else "Choose a category")
    st.markdown('<p class="ad-memory">Maximum price</p>', unsafe_allow_html=True)
    if state.max_price is None:
        st.write("Any budget")
    else:
        relation = "Under" if state.strict_max else "Up to"
        st.write(f"{relation} {format_price(state.max_price)}")
    st.markdown('<p class="ad-memory">Brand</p>', unsafe_allow_html=True)
    st.write(state.brand or "Any brand")
    st.markdown('<p class="ad-memory">Features</p>', unsafe_allow_html=True)
    st.write(", ".join(state.required) if state.required else "Any features")
    if state.excluded:
        st.caption("Excluded: " + ", ".join(state.excluded))
    st.divider()
    st.toggle("Show run details", key="show_trace",
              help="Inspect the model plan, session state, and catalogue call.")
    st.button("Start over", on_click=submit, args=("start over",), width="stretch")

with st.chat_message("assistant"):
    st.markdown(WELCOME)
for index, (message, result) in enumerate(st.session_state.transcript, start=1):
    with st.chat_message("user"):
        st.text(message)
    with st.chat_message("assistant"):
        st.markdown(result.message)
        if st.session_state.show_trace:
            with st.expander(f"Run details for turn {index}"):
                trace = result.record(message)
                trace.pop("response")
                trace.pop("input")
                st.json(trace, expanded=4)

st.chat_input("Describe what you need or type help", max_chars=300, key="chat",
              on_submit=lambda: submit(st.session_state.chat))
