"""
Lestrade demo UI — Hybrid SQL (Postgres) + MiniLM retrieval + Ollama chat.

Run (from repo root, with [ui] extras and env set):

  export LESTRADE_CHROMA_PERSIST_DIR=./data/chroma
  # optional: same Supabase URI as Airflow
  export LESTRADE_DATABASE_URL="$AIRFLOW_CONN_LESTRADE_RDS"
  export LESTRADE_OLLAMA_MODEL=llama3.2
  uv run --extra ui streamlit run app/streamlit_app.py
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import streamlit as st

# Load .env from repo root if present (no dependency on python-dotenv).
_ROOT = Path(__file__).resolve().parents[1]
_env = _ROOT / ".env"
if _env.is_file():
    for line in _env.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

# Host Streamlit: remap container Chroma path to the Compose bind mount.
_host_chroma = _ROOT / "data" / "chroma"
_chroma_env = (os.environ.get("LESTRADE_CHROMA_PERSIST_DIR") or "").strip()
if _chroma_env in ("", "/opt/airflow/chroma") and _host_chroma.is_dir():
    os.environ["LESTRADE_CHROMA_PERSIST_DIR"] = str(_host_chroma)


st.set_page_config(
    page_title="Lestrade",
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
      .block-container { padding-top: 1.5rem; max-width: 1100px; }
      h1 { font-family: "Iowan Old Style", "Palatino Linotype", Palatino, serif; letter-spacing: -0.02em; }
      .disclaimer { color: #5c5c5c; font-size: 0.85rem; }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_resource
def _ollama_ok() -> bool:
    from lestrade_rag.ollama_client import ping

    return ping()


def _load_universe():
    from lestrade_rag.universe_ui import connect, list_trading_dates

    try:
        conn = connect()
    except Exception as e:
        return None, None, str(e)
    try:
        dates = list_trading_dates(conn)
        return conn, dates, None
    except Exception as e:
        try:
            conn.close()
        except Exception:
            pass
        return None, None, str(e)


def _tickers_for_session(conn, trading_date, universe_group=None):
    from lestrade_rag.universe_ui import tickers_for_session

    return tickers_for_session(conn, trading_date, universe_group=universe_group)


st.title("Lestrade")
st.caption("Form 4 insider filings · highs/lows universe · Hybrid SQL + MiniLM retrieval · Ollama chat")
st.markdown(
    '<p class="disclaimer">Research demo only — not investment advice. Answers are grounded in SEC Form 4 records.</p>',
    unsafe_allow_html=True,
)

if "messages" not in st.session_state:
    st.session_state.messages = []
if "history" not in st.session_state:
    st.session_state.history = []
if "prior_filters" not in st.session_state:
    st.session_state.prior_filters = None
if "prior_route" not in st.session_state:
    st.session_state.prior_route = None

with st.sidebar:
    st.header("Filters")
    chroma = (os.environ.get("LESTRADE_CHROMA_PERSIST_DIR") or "").strip()
    if not chroma:
        st.error("Set LESTRADE_CHROMA_PERSIST_DIR (e.g. ./data/chroma)")
        st.stop()
    st.caption(f"Chroma: `{chroma}`")

    ollama_model = st.text_input(
        "Ollama model",
        value=os.environ.get("LESTRADE_OLLAMA_MODEL") or "llama3.2",
    )
    if _ollama_ok():
        st.success("Ollama reachable")
    else:
        st.warning("Ollama not reachable at LESTRADE_OLLAMA_BASE_URL (default http://127.0.0.1:11434)")

    route_label = st.selectbox(
        "Query router",
        ["Auto (Hybrid)", "SQL (Postgres)", "RAG (Vector)"],
        index=0,
        help="Auto routes numeric thresholds, counts, rankings, and date/universe queries to Postgres SQL, and fuzzy questions to MiniLM vector search.",
    )
    routing_mode = {"Auto (Hybrid)": "auto", "SQL (Postgres)": "sql", "RAG (Vector)": "rag"}[route_label]

    conn, dates, uni_err = _load_universe()
    trading_date: date | None = None
    ticker_choice = "(any)"
    group_choice = "(any)"
    tickers: list[str] = []
    if uni_err:
        st.info(f"Universe / SQL unavailable (RAG still works): {uni_err[:180]}")
    elif dates:
        date_labels = ["(all sessions)"] + [d.isoformat() for d in dates]
        picked = st.selectbox("Universe session", date_labels, index=1)
        if picked != "(all sessions)":
            trading_date = date.fromisoformat(picked)
        group_choice = st.selectbox("List", ["(any)", "high", "low"], index=0)
        ug = None if group_choice == "(any)" else group_choice
        if trading_date is not None and conn is not None:
            rows = _tickers_for_session(conn, trading_date, universe_group=ug)
            tickers = sorted({t for t, _ in rows})
        ticker_choice = st.selectbox("Ticker", ["(any)"] + tickers, index=0)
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
    n_results = st.slider("Max rows / chunks", 3, 25, 10)

    if st.session_state.prior_filters is not None:
        active = st.session_state.prior_filters.active_summary()
        if active:
            st.caption(f"Follow-up state: `{active}`")

    if st.button("Clear chat"):
        st.session_state.messages = []
        st.session_state.history = []
        st.session_state.prior_filters = None
        st.session_state.prior_route = None

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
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

prompt = st.chat_input(
    "Ask about insider trades (e.g. 'largest open-market buys over $1M' or 'CEO purchases')"
)
if prompt:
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
        with st.spinner("Routing query and asking Ollama…"):
            try:
                from lestrade_rag.chat import answer_question

                result = answer_question(
                    prompt,
                    ticker=ticker,
                    acquired_disposed=ad,
                    transaction_code=tx_code,
                    universe_group=ug,
                    trading_date=trading_date,
                    n_results=n_results,
                    ollama_model=ollama_model.strip() or None,
                    history=st.session_state.history,
                    prior_filters=st.session_state.prior_filters,
                    prior_route=st.session_state.prior_route,
                    routing_mode=routing_mode,
                    known_tickers=set(tickers) if tickers else None,
                    conn=conn,
                )
                answer = result.answer
                st.session_state.prior_filters = result.filters
                st.session_state.prior_route = result.route

                route_label_out = "SQL (Postgres)" if result.route == "sql" else "RAG (MiniLM)"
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

if conn is not None:
    try:
        conn.close()
    except Exception:
        pass
