from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import date
from typing import Any

from lestrade_rag.llm_client import chat as llm_chat
from lestrade_rag.retrieve import RetrievedChunk, retrieve
from lestrade_rag.router import (
    QueryFilters,
    RouteType,
    RoutingMode,
    route_question,
)
from lestrade_rag.sql_query import SqlQueryResult, run_structured_query

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are Lestrade, a research assistant for SEC Form 4 insider trading filings.
Answer ONLY using the retrieved filing excerpts below. Do not invent filings, amounts, or people.
When you cite a fact, include the accession number in parentheses.
If the excerpts are insufficient, say so and suggest broadening filters (ticker, buy/sell, date).
This is not investment advice. Be concise and factual.
Distinguish filing date vs transaction date when both appear.
"""

SQL_SYSTEM_PROMPT = """You are Lestrade, a research assistant for SEC Form 4 insider trading filings.
Answer ONLY using the exact Postgres query summary and transaction table provided below.
Write a short prose summary for a research user. Do not write SQL, code, or a markdown table.
Never fabricate filings, insiders, dates, or dollar amounts, and do not contradict the summary totals.
When citing a transaction, include its accession number in parentheses.
Clearly distinguish transaction date vs filing date when both appear.
Note when the table shows only the top N rows out of a larger total match count.
This is not investment advice. Be concise and factual.
"""


@dataclass(frozen=True)
class RagAnswer:
    answer: str
    chunks: list[RetrievedChunk]
    route: RouteType = "rag"
    route_reason: str = ""
    filters: QueryFilters | None = None
    sql_result: SqlQueryResult | None = None
    latency_ms: int = 0

    @property
    def accessions(self) -> list[str]:
        """Stable citation ids for tracing, eval, and later agent tools."""
        seen: list[str] = []
        if self.sql_result is not None:
            for row in self.sql_result.rows:
                acc = (row.accession_number or "").strip()
                if acc and acc not in seen:
                    seen.append(acc)
            return seen
        for chunk in self.chunks:
            acc = str((chunk.metadata or {}).get("accession_number") or "").strip()
            if acc and acc not in seen:
                seen.append(acc)
        return seen


def _format_context(chunks: list[RetrievedChunk]) -> str:
    if not chunks:
        return "(no excerpts retrieved)"
    parts: list[str] = []
    for i, ch in enumerate(chunks, start=1):
        meta = ch.metadata
        header = (
            f"[{i}] accession={meta.get('accession_number')} "
            f"txn_index={meta.get('transaction_index')} "
            f"ticker={meta.get('issuer_ticker')} "
            f"code={meta.get('transaction_code')} "
            f"A/D={meta.get('acquired_disposed_code')}"
        )
        if ch.edgar_url:
            header += f"\nURL: {ch.edgar_url}"
        parts.append(f"{header}\n{ch.text}")
    return "\n\n".join(parts)


def _fmt_money(v: float | None) -> str:
    if v is None:
        return "N/A"
    return f"${v:,.2f}"


def _fmt_num(v: float | None) -> str:
    if v is None:
        return "N/A"
    return f"{v:,.2f}"


def looks_like_sql_dump(text: str) -> bool:
    """True when a small LLM echoes SQL instead of summarizing the result table."""
    t = (text or "").strip().lower()
    if not t:
        return True
    if t.startswith("```"):
        t = t.strip("`").strip()
        if t.startswith("sql"):
            t = t[3:].strip()
    head = t[:240]
    return head.startswith("select ") or " from matching_transactions" in head or " from summary" in head


def sql_answer_conflicts_with_rows(text: str, res: SqlQueryResult) -> bool:
    """Catch small-LLM summaries that invert buy/sell relative to the result table."""
    codes = {(r.transaction_code or "").upper() for r in res.rows if r.transaction_code}
    if not codes:
        return False
    t = (text or "").lower()
    buy_words = bool(re.search(r"\b(buy|buys|bought|purchase|purchases|purchased)\b", t))
    sell_words = bool(re.search(r"\b(sale|sales|sold|sell|sells|selling)\b", t))
    if codes <= {"P"} and sell_words and not buy_words:
        return True
    if codes <= {"S"} and buy_words and not sell_words:
        return True
    if res.rows:
        top = res.rows[0]
        raw = text or ""
        acc_ok = bool(top.accession_number) and top.accession_number in raw
        ticker = (top.issuer_ticker or "").strip()
        ticker_ok = bool(ticker) and ticker.upper() not in {"NONE", "N/A"} and ticker.upper() in raw.upper()
        if not acc_ok and not ticker_ok:
            return True
    return False


def fallback_sql_answer(res: SqlQueryResult) -> str:
    """Deterministic grounded summary used when the LLM fails to narrate SQL results."""
    s = res.summary
    lines = [
        (
            f"Postgres matched {s.total_matching_rows:,} transactions across "
            f"{s.distinct_filings:,} filings and {s.distinct_tickers:,} tickers."
        )
    ]
    if s.total_value is not None:
        lines.append(f"Total value across matching rows is {_fmt_money(s.total_value)}.")
    if s.min_tx_date or s.max_tx_date:
        lines.append(
            f"Transaction dates run from {s.min_tx_date or 'N/A'} to {s.max_tx_date or 'N/A'}."
        )
    if res.rows:
        lines.append("Top rows:")
        for r in res.rows[:5]:
            lines.append(
                f"- {r.issuer_ticker or '?'} · {r.insider_name or 'insider'} · "
                f"code {r.transaction_code or '?'} · {_fmt_money(r.total_value)} "
                f"({r.accession_number})"
            )
        if s.total_matching_rows > len(res.rows):
            lines.append(
                f"The table shows {len(res.rows)} of {s.total_matching_rows:,} matching rows."
            )
    lines.append("This is not investment advice.")
    return " ".join(lines) if len(lines) <= 3 else "\n".join(lines)


def _format_sql_context(res: SqlQueryResult) -> str:
    s = res.summary
    lines = [
        "Summary (all matching rows in Postgres):",
        f"- matching_transactions: {s.total_matching_rows}",
        f"- distinct_filings: {s.distinct_filings}",
        f"- distinct_tickers: {s.distinct_tickers}",
        f"- distinct_insiders: {s.distinct_insiders}",
        f"- sum_shares: {_fmt_num(s.total_shares)}",
        f"- sum_total_value: {_fmt_money(s.total_value)}",
        f"- transaction_date_range: {s.min_tx_date or 'N/A'} to {s.max_tx_date or 'N/A'}",
        "",
        f"Top {len(res.rows)} rows (sorted by {res.filters.sort_by}):",
        "| # | ticker | tx_date | filing_date | insider | title | code | A/D | shares | price | total_value | doc | accession |",
        "|---:|---|---|---|---|---|---|---|---:|---:|---:|---|---|",
    ]
    for idx, r in enumerate(res.rows, start=1):
        lines.append(
            f"| {idx} | {r.issuer_ticker or ''} | "
            f"{r.transaction_date.isoformat() if r.transaction_date else 'N/A'} | "
            f"{r.filing_date.isoformat() if r.filing_date else 'N/A'} | "
            f"{r.insider_name or 'N/A'} | {r.insider_title or ''} | "
            f"{r.transaction_code or ''} | {r.acquired_disposed_code or ''} | "
            f"{_fmt_num(r.shares)} | {_fmt_money(r.price_per_share)} | "
            f"{_fmt_money(r.total_value)} | {r.document_type} | {r.accession_number} |"
        )
    return "\n".join(lines)


def _session_tickers(filters: QueryFilters, *, conn: Any | None) -> list[str] | None:
    """Ticker membership for the selected universe session; None means no session constraint."""
    if filters.trading_date is None:
        return None
    owned_conn = None
    active = conn
    try:
        if active is None:
            from lestrade_rag.universe_ui import connect

            owned_conn = connect()
            active = owned_conn
        from lestrade_rag.universe_ui import tickers_for_session

        rows = tickers_for_session(
            active,
            filters.trading_date,
            universe_group=filters.universe_group,
        )
        return sorted({t for t, _ in rows})
    except Exception as e:
        log.warning("Universe session ticker lookup failed (%s); using chunk session metadata", e)
        return None
    finally:
        if owned_conn is not None:
            try:
                owned_conn.close()
            except Exception:
                pass


def _answer_via_rag(
    question: str,
    *,
    filters: QueryFilters,
    route_reason: str,
    n_results: int | None,
    ollama_model: str | None,
    history: list[dict[str, str]] | None,
    t0: float,
    conn: Any | None = None,
) -> RagAnswer:
    allowed_tickers = _session_tickers(filters, conn=conn)
    chunks = retrieve(
        question,
        ticker=filters.ticker,
        acquired_disposed=filters.acquired_disposed,
        universe_group=filters.universe_group,
        transaction_code=filters.transaction_code,
        is_amendment=filters.is_amendment,
        trading_date=filters.trading_date,
        allowed_tickers=allowed_tickers,
        start_date=filters.start_date,
        end_date=filters.end_date,
        insider_name=filters.insider_name,
        insider_title=filters.insider_title,
        n_results=n_results,
        conn=conn,
    )
    context = _format_context(chunks)
    user_block = (
        f"Active filters: {filters.active_summary() or 'none'}\n\n"
        f"Retrieved excerpts:\n{context}\n\n"
        f"Question: {question}"
    )
    messages: list[dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    if history:
        messages.extend(history[-6:])
    messages.append({"role": "user", "content": user_block})

    if not chunks:
        elapsed = int((time.monotonic() - t0) * 1000)
        log.info(
            "rag_query route=rag reason=%r filters=%s hits=0 latency_ms=%s",
            route_reason,
            filters.active_summary(),
            elapsed,
        )
        return RagAnswer(
            answer=(
                "I could not find matching Form 4 transactions for that question "
                "with the current filters. Try clearing the ticker, person, date, or side filter, or broadening the question."
            ),
            chunks=[],
            route="rag",
            route_reason=route_reason,
            filters=filters,
            latency_ms=elapsed,
        )

    text = llm_chat(messages, model=ollama_model)
    elapsed = int((time.monotonic() - t0) * 1000)
    log.info(
        "rag_query route=rag reason=%r filters=%s hits=%s model=%s latency_ms=%s",
        route_reason,
        filters.active_summary(),
        len(chunks),
        ollama_model or "default",
        elapsed,
    )
    return RagAnswer(
        answer=text,
        chunks=chunks,
        route="rag",
        route_reason=route_reason,
        filters=filters,
        latency_ms=elapsed,
    )


def answer_question(
    question: str,
    *,
    ticker: str | None = None,
    acquired_disposed: str | None = None,
    transaction_code: str | None = None,
    universe_group: str | None = None,
    trading_date: date | None = None,
    insider_name: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    n_results: int | None = None,
    ollama_model: str | None = None,
    history: list[dict[str, str]] | None = None,
    prior_filters: QueryFilters | None = None,
    prior_route: RouteType | None = None,
    routing_mode: RoutingMode = "auto",
    known_tickers: set[str] | None = None,
    conn: Any | None = None,
) -> RagAnswer:
    """
    Hybrid Phase 4 entry point: route between structured SQL (Postgres) and
    semantic RAG (MiniLM + Chroma), then summarize with Ollama.
    """
    t0 = time.monotonic()

    ui_filters = QueryFilters(
        ticker=ticker.strip().upper() if ticker else None,
        trading_date=trading_date,
        universe_group=universe_group if universe_group in ("high", "low") else None,
        transaction_code=transaction_code.strip().upper() if transaction_code else None,
        acquired_disposed=acquired_disposed.strip().upper() if acquired_disposed else None,
        insider_name=insider_name.strip() if insider_name and insider_name.strip() else None,
        start_date=start_date,
        end_date=end_date,
        limit=max(1, min(int(n_results), 50)) if n_results is not None else 20,
    )
    decision = route_question(
        question,
        ui_filters=ui_filters,
        prior_filters=prior_filters,
        prior_route=prior_route,
        mode=routing_mode,
        known_tickers=known_tickers,
    )

    if decision.route == "sql":
        owned_conn = None
        active_conn = conn
        try:
            if active_conn is None:
                from lestrade_rag.universe_ui import connect

                owned_conn = connect()
                active_conn = owned_conn
            sql_res = run_structured_query(active_conn, decision.filters)
        except Exception as e:
            if routing_mode == "sql":
                raise
            log.warning("SQL route failed (%s); falling back to RAG", e)
            return _answer_via_rag(
                question,
                filters=decision.filters,
                route_reason=f"SQL unavailable ({type(e).__name__}); fell back to RAG",
                n_results=n_results,
                ollama_model=ollama_model,
                history=history,
                t0=t0,
            )
        finally:
            if owned_conn is not None:
                try:
                    owned_conn.close()
                except Exception:
                    pass

        if sql_res.summary.total_matching_rows == 0:
            elapsed = int((time.monotonic() - t0) * 1000)
            log.info(
                "rag_query route=sql reason=%r filters=%s hits=0 latency_ms=%s",
                decision.reason,
                decision.filters.active_summary(),
                elapsed,
            )
            return RagAnswer(
                answer=(
                    "No Form 4 transactions in Postgres matched those filters "
                    f"(`{decision.filters.active_summary() or 'none'}`). "
                    "Try relaxing the dollar threshold, date range, ticker, or buy/sell filter."
                ),
                chunks=[],
                route="sql",
                route_reason=decision.reason,
                filters=decision.filters,
                sql_result=sql_res,
                latency_ms=elapsed,
            )

        sql_context = _format_sql_context(sql_res)
        user_block = (
            f"Active filters: {decision.filters.active_summary() or 'none'}\n\n"
            f"{sql_context}\n\n"
            f"Question: {question}"
        )
        messages: list[dict[str, str]] = [{"role": "system", "content": SQL_SYSTEM_PROMPT}]
        if history:
            messages.extend(history[-6:])
        messages.append({"role": "user", "content": user_block})

        text = llm_chat(messages, model=ollama_model)
        if looks_like_sql_dump(text) or sql_answer_conflicts_with_rows(text, sql_res):
            log.warning("SQL summarizer was ungrounded; using deterministic fallback")
            text = fallback_sql_answer(sql_res)
        elapsed = int((time.monotonic() - t0) * 1000)
        log.info(
            "rag_query route=sql reason=%r filters=%s total_rows=%s returned=%s model=%s latency_ms=%s",
            decision.reason,
            decision.filters.active_summary(),
            sql_res.summary.total_matching_rows,
            len(sql_res.rows),
            ollama_model or "default",
            elapsed,
        )
        return RagAnswer(
            answer=text,
            chunks=[],
            route="sql",
            route_reason=decision.reason,
            filters=decision.filters,
            sql_result=sql_res,
            latency_ms=elapsed,
        )

    return _answer_via_rag(
        question,
        filters=decision.filters,
        route_reason=decision.reason,
        n_results=n_results,
        ollama_model=ollama_model,
        history=history,
        t0=t0,
        conn=conn,
    )
