"""
Lestrade UI — Browseable Highs/Lows + Hybrid SQL (Postgres) + MiniLM RAG + Chat.

Runs locally (Ollama + Chroma or pgvector) or on Streamlit Community Cloud
(OpenAI-compatible LLM like Groq + Supabase pgvector via st.secrets).

Local run:
  uv run --extra ui streamlit run app/streamlit_app.py
"""

from __future__ import annotations

import os
import sys
from datetime import date
from pathlib import Path

import streamlit as st

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


def _load_env_and_secrets() -> None:
    """Populate os.environ from local .env and/or Streamlit Cloud st.secrets."""
    env_file = _ROOT / ".env"
    if env_file.is_file():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

    try:
        for k, v in st.secrets.items():
            if isinstance(v, (str, int, float, bool)):
                os.environ.setdefault(str(k), str(v))
    except Exception:
        # No secrets.toml locally — totally fine.
        pass

    # Host Streamlit: remap Docker Chroma path to the local Compose bind mount when present.
    host_chroma = _ROOT / "data" / "chroma"
    chroma_env = (os.environ.get("LESTRADE_CHROMA_PERSIST_DIR") or "").strip()
    if chroma_env in ("", "/opt/airflow/chroma") and host_chroma.is_dir():
        os.environ["LESTRADE_CHROMA_PERSIST_DIR"] = str(host_chroma)


_load_env_and_secrets()

st.set_page_config(
    page_title="Lestrade · Form 4 Insider Research",
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
      .block-container { padding-top: 1.5rem; max-width: 1160px; }
      h1 { font-family: "Iowan Old Style", "Palatino Linotype", Palatino, serif; letter-spacing: -0.02em; }
      .disclaimer { color: #5c5c5c; font-size: 0.85rem; margin-bottom: 0.75rem; }
    </style>
    """,
    unsafe_allow_html=True,
)


def _enforce_password_gate() -> None:
    """Optional shared-password gate when LESTRADE_APP_PASSWORD is set (public demo hardening)."""
    from lestrade_rag.config import app_password

    expected = app_password()
    if not expected:
        return
    if st.session_state.get("authenticated"):
        return

    st.title("Lestrade")
    st.caption("SEC Form 4 insider filings · highs/lows universe · Hybrid SQL + RAG")
    with st.form("login_form"):
        entered = st.text_input("Access password", type="password")
        submitted = st.form_submit_button("Sign in")
    if submitted:
        if entered == expected:
            st.session_state.authenticated = True
            st.rerun()
        else:
            st.error("Incorrect password.")
    st.stop()


_enforce_password_gate()


@st.cache_resource
def _cached_llm_status() -> tuple[bool, str]:
    from lestrade_rag.llm_client import llm_status

    return llm_status()


@st.cache_data(ttl=300, show_spinner=False)
def _cached_trading_dates() -> tuple[list[date], str | None]:
    from lestrade_rag.universe_ui import connect, list_trading_dates

    try:
        conn = connect()
    except Exception as e:
        return [], str(e)
    try:
        return list_trading_dates(conn), None
    except Exception as e:
        return [], str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


@st.cache_data(ttl=300, show_spinner=False)
def _cached_universe_overview(
    trading_date: date,
    universe_group: str | None = None,
) -> tuple[list[dict], str | None]:
    from lestrade_rag.universe_ui import connect, universe_overview_for_session

    try:
        conn = connect()
    except Exception as e:
        return [], str(e)
    try:
        return universe_overview_for_session(conn, trading_date, universe_group=universe_group), None
    except Exception as e:
        return [], str(e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


@st.cache_data(ttl=300, show_spinner=False)
def _cached_tickers_for_session(
    trading_date: date,
    universe_group: str | None = None,
) -> list[str]:
    from lestrade_rag.universe_ui import connect, tickers_for_session

    try:
        conn = connect()
    except Exception:
        return []
    try:
        rows = tickers_for_session(conn, trading_date, universe_group=universe_group)
        return sorted({t for t, _ in rows})
    except Exception:
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


for key, default in (
    ("messages", []),
    ("history", []),
    ("prior_filters", None),
    ("prior_route", None),
    ("query_count", 0),
    ("pinned_ticker", None),
    ("queued_prompt", None),
):
    if key not in st.session_state:
        st.session_state[key] = default


from lestrade_rag.config import llm_model as default_llm_model
from lestrade_rag.config import llm_provider, max_queries_per_session
from lestrade_rag.retrieve import resolve_vector_backend

st.title("Lestrade")
st.caption("SEC Form 4 insider filings · highs/lows universe · Hybrid SQL + MiniLM RAG")
st.markdown(
    '<p class="disclaimer">Research and engineering demo only — not investment advice. '
    "Answers are grounded in SEC EDGAR Form 4 filings.</p>",
    unsafe_allow_html=True,
)

with st.sidebar:
    st.header("Filters & Runtime")

    active_provider = llm_provider()
    active_vec = resolve_vector_backend()
    st.caption(f"LLM: `{active_provider}` · Vectors: `{active_vec}`")

    model_name = st.text_input("Chat model", value=default_llm_model())
    llm_ok, llm_msg = _cached_llm_status()
    if llm_ok:
        st.success(llm_msg)
    else:
        st.warning(llm_msg)

    route_label = st.selectbox(
        "Query router",
        ["Auto (Hybrid)", "SQL (Postgres)", "RAG (Vector)"],
        index=0,
        help=(
            "Auto routes numeric thresholds, counts, rankings, and date/universe queries "
            "to Postgres SQL, and fuzzy/narrative questions to MiniLM vector search."
        ),
    )
    routing_mode = {"Auto (Hybrid)": "auto", "SQL (Postgres)": "sql", "RAG (Vector)": "rag"}[route_label]

    dates, uni_err = _cached_trading_dates()
    trading_date: date | None = None
    ticker_choice = "(any)"
    group_choice = "(any)"
    tickers: list[str] = []
    insider_name = ""
    start_date: date | None = None
    end_date: date | None = None

    if uni_err:
        st.info(f"Postgres unavailable (local RAG fallback still works): {uni_err[:160]}")
    elif dates:
        date_labels = ["(all sessions)"] + [d.isoformat() for d in dates]
        picked = st.selectbox("Universe session", date_labels, index=1)
        if picked != "(all sessions)":
            trading_date = date.fromisoformat(picked)
        group_choice = st.selectbox("Universe list", ["(any)", "high", "low"], index=0)
        ug = None if group_choice == "(any)" else group_choice
        if trading_date is not None:
            tickers = _cached_tickers_for_session(trading_date, universe_group=ug)
        ticker_options = ["(any)"] + tickers
        pinned = st.session_state.get("pinned_ticker")
        default_idx = ticker_options.index(pinned) if pinned in ticker_options else 0
        ticker_choice = st.selectbox("Ticker", ticker_options, index=default_idx)
        if ticker_choice == "(any)" and pinned is not None:
            st.session_state.pinned_ticker = None
    else:
        st.caption("No universe_snapshot rows yet.")

    side = st.selectbox(
        "Transaction side / code",
        [
            "(any)",
            "P (open-market buy)",
            "S (open-market sell)",
            "A (all acquisitions)",
            "D (all dispositions)",
        ],
        index=0,
    )
    insider_name = st.text_input(
        "Person / insider",
        value="",
        help="Substring match on the Form 4 reporting owner name. Applies to SQL and RAG.",
    )
    use_date_window = st.checkbox(
        "Filter by transaction / filing date",
        value=False,
        help="Inclusive window on transaction date, falling back to filing date.",
    )
    if use_date_window:
        d1, d2 = st.columns(2)
        with d1:
            start_date = st.date_input("Start date", value=date(2026, 1, 1))
        with d2:
            end_date = st.date_input("End date", value=date.today())
        if start_date and end_date and start_date > end_date:
            st.warning("Start date is after end date; swap the window or clear it.")
    n_results = st.slider("Max rows / chunks", 3, 25, 10)

    if st.session_state.prior_filters is not None:
        active = st.session_state.prior_filters.active_summary()
        if active:
            st.caption(f"Follow-up state: `{active}`")

    col_a, col_b = st.columns(2)
    with col_a:
        if st.button("Clear chat", use_container_width=True):
            st.session_state.messages = []
            st.session_state.history = []
            st.session_state.prior_filters = None
            st.session_state.prior_route = None
            st.rerun()
    with col_b:
        if st.button("Refresh data", use_container_width=True):
            st.cache_data.clear()
            st.rerun()


STARTER_PROMPTS = [
    ("Top 5 buys > $100k (SQL)", "Show the top 5 largest open-market purchases over $100k"),
    ("Sales count (SQL)", "How many insider sales happened in the last 30 days?"),
    ("CEO buys (RAG)", "CEO open market stock purchases"),
    ("Director options (RAG)", "Notable director option exercises"),
]


def _render_message_extras(msg: dict) -> None:
    if msg.get("route_caption"):
        st.caption(msg["route_caption"])
    st.markdown(msg["content"])
    if msg.get("sql_summary"):
        s = msg["sql_summary"]
        c1, c2, c3 = st.columns(3)
        c1.metric("Matching txns", f"{s['total_matching_rows']:,}")
        c2.metric("Filings", f"{s['distinct_filings']:,}")
        val = s.get("total_value")
        c3.metric("Total value", f"${val:,.0f}" if val is not None else "N/A")
    if msg.get("sql_rows"):
        with st.expander(f"SQL rows ({len(msg['sql_rows'])})"):
            st.dataframe(msg["sql_rows"], use_container_width=True, hide_index=True)
    if msg.get("sources"):
        with st.expander("Sources"):
            for s in msg["sources"]:
                st.markdown(s)


tab_chat, tab_browse = st.tabs(["Chat & Research", "Browse Highs & Lows"])

with tab_browse:
    if trading_date is None:
        st.info("Select a specific Universe session in the sidebar (and ensure Postgres is reachable) to browse highs and lows.")
    else:
        ug_browse = None if group_choice == "(any)" else group_choice
        overview, ov_err = _cached_universe_overview(trading_date, universe_group=ug_browse)
        if ov_err:
            st.warning(f"Could not load universe overview: {ov_err}")
        elif not overview:
            st.info(f"No universe rows found for {trading_date.isoformat()}.")
        else:
            only_with_filings = st.checkbox("Only show tickers with Form 4 filings", value=True)
            filtered = [r for r in overview if (r["filings"] > 0 if only_with_filings else True)]

            highs_n = sum(1 for r in overview if r["list"] == "high")
            lows_n = sum(1 for r in overview if r["list"] == "low")
            active_n = sum(1 for r in overview if r["filings"] > 0)
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Session", trading_date.isoformat())
            m2.metric("3M Highs", f"{highs_n:,}")
            m3.metric("3M Lows", f"{lows_n:,}")
            m4.metric("With Form 4s", f"{active_n:,}")

            st.dataframe(filtered, use_container_width=True, hide_index=True)

            pick_options = [r["ticker"] for r in filtered]
            if pick_options:
                c_sel, c_btn = st.columns([3, 1])
                with c_sel:
                    chosen = st.selectbox(
                        "Pick a ticker to research in Chat",
                        pick_options,
                        index=0,
                        key="browse_ticker_pick",
                    )
                with c_btn:
                    st.write("")
                    st.write("")
                    if st.button("Ask about ticker", use_container_width=True):
                        st.session_state.pinned_ticker = chosen
                        st.session_state.queued_prompt = (
                            f"Summarize recent Form 4 insider buying and selling for {chosen}"
                        )
                        st.rerun()

with tab_chat:
    if not st.session_state.messages:
        st.caption("Try a starter question:")
        cols = st.columns(len(STARTER_PROMPTS))
        for col, (label, q_text) in zip(cols, STARTER_PROMPTS):
            with col:
                if st.button(label, use_container_width=True):
                    st.session_state.queued_prompt = q_text
                    st.rerun()

    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            _render_message_extras(msg)

    chat_prompt = st.chat_input(
        "Ask about insider trades (e.g. 'largest open-market buys over $1M' or 'CEO purchases')"
    )
    prompt = chat_prompt or st.session_state.pop("queued_prompt", None)

    if prompt:
        cap = max_queries_per_session()
        if st.session_state.query_count >= cap:
            st.warning(
                f"Session query limit reached ({cap}). Clear chat or refresh to start a new session."
            )
            st.stop()
        st.session_state.query_count += 1

        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        ticker = None if ticker_choice == "(any)" else ticker_choice
        ug = None if group_choice == "(any)" else group_choice
        tx_code = None
        ad = None
        if side.startswith("P "):
            tx_code = "P"
        elif side.startswith("S "):
            tx_code = "S"
        elif side.startswith("A "):
            ad = "A"
        elif side.startswith("D "):
            ad = "D"

        route_caption = ""
        sql_summary_dict = None
        sql_rows_display: list[dict] = []
        sources: list[str] = []

        with st.chat_message("assistant"):
            with st.spinner("Routing query and generating grounded answer…"):
                try:
                    from lestrade_rag.chat import answer_question

                    result = answer_question(
                        prompt,
                        ticker=ticker,
                        acquired_disposed=ad,
                        transaction_code=tx_code,
                        universe_group=ug,
                        trading_date=trading_date,
                        insider_name=insider_name.strip() or None,
                        start_date=start_date,
                        end_date=end_date,
                        n_results=n_results,
                        ollama_model=model_name.strip() or None,
                        history=st.session_state.history,
                        prior_filters=st.session_state.prior_filters,
                        prior_route=st.session_state.prior_route,
                        routing_mode=routing_mode,
                        known_tickers=set(tickers) if tickers else None,
                    )
                    answer = result.answer
                    st.session_state.prior_filters = result.filters
                    st.session_state.prior_route = result.route

                    route_label_out = (
                        "SQL (Postgres)"
                        if result.route == "sql"
                        else f"RAG (MiniLM · {active_vec})"
                    )
                    route_caption = (
                        f"Route: **{route_label_out}** · {result.route_reason} · {result.latency_ms} ms"
                    )

                    if result.sql_result is not None:
                        s = result.sql_result.summary
                        sql_summary_dict = {
                            "total_matching_rows": s.total_matching_rows,
                            "distinct_filings": s.distinct_filings,
                            "total_value": s.total_value,
                        }
                        sql_rows_display = [r.to_display_dict() for r in result.sql_result.rows]
                        for r in result.sql_result.rows:
                            val_s = f"${r.total_value:,.0f}" if r.total_value is not None else "N/A"
                            line = (
                                f"- `{r.accession_number}` · "
                                f"{r.issuer_ticker or '?'} · "
                                f"{r.insider_name or 'insider'} · "
                                f"code {r.transaction_code or '?'} · {val_s}"
                            )
                            if r.edgar_url:
                                line += f" · [EDGAR]({r.edgar_url})"
                            sources.append(line)
                    else:
                        for ch in result.chunks:
                            meta = ch.metadata
                            line = (
                                f"- `{meta.get('accession_number')}` · "
                                f"{meta.get('issuer_ticker')} · "
                                f"{meta.get('insider_name') or 'insider'} · "
                                f"code {meta.get('transaction_code')}"
                            )
                            if ch.edgar_url:
                                line += f" · [EDGAR]({ch.edgar_url})"
                            line += f"\n  _{ch.text[:220]}{'…' if len(ch.text) > 220 else ''}_"
                            sources.append(line)
                except Exception as e:
                    answer = f"Error: {e}"

            if route_caption:
                st.caption(route_caption)
            st.markdown(answer)
            if sql_summary_dict:
                c1, c2, c3 = st.columns(3)
                c1.metric("Matching txns", f"{sql_summary_dict['total_matching_rows']:,}")
                c2.metric("Filings", f"{sql_summary_dict['distinct_filings']:,}")
                val = sql_summary_dict.get("total_value")
                c3.metric("Total value", f"${val:,.0f}" if val is not None else "N/A")
            if sql_rows_display:
                with st.expander(f"SQL rows ({len(sql_rows_display)})", expanded=True):
                    st.dataframe(sql_rows_display, use_container_width=True, hide_index=True)
            if sources:
                with st.expander("Sources", expanded=not bool(sql_rows_display)):
                    for s in sources:
                        st.markdown(s)

        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": answer,
                "route_caption": route_caption,
                "sql_summary": sql_summary_dict,
                "sql_rows": sql_rows_display,
                "sources": sources,
            }
        )
        st.session_state.history.append({"role": "user", "content": prompt})
        st.session_state.history.append({"role": "assistant", "content": answer})
