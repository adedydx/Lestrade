from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest

from lestrade_rag.chat import (
    answer_question,
    fallback_sql_answer,
    looks_like_sql_dump,
    sql_answer_conflicts_with_rows,
)
from lestrade_rag.retrieve import RetrievedChunk, _build_where
from lestrade_rag.router import (
    QueryFilters,
    extract_filters,
    is_followup_question,
    route_question,
)
from lestrade_rag.sql_query import build_where_clause, run_structured_query


# ---------------------------------------------------------------------------
# Filter extraction
# ---------------------------------------------------------------------------


def test_extract_dollar_and_share_thresholds() -> None:
    f1 = extract_filters("Show open-market purchases over $1.5M")
    assert f1.transaction_code == "P"
    assert f1.min_value == pytest.approx(1_500_000.0)

    f2 = extract_filters("Insider sales under $50k with at least 10,000 shares")
    assert f2.transaction_code == "S"
    assert f2.max_value == pytest.approx(50_000.0)
    assert f2.min_shares == pytest.approx(10_000.0)


def test_extract_date_ranges() -> None:
    ref = date(2026, 6, 30)
    f_last = extract_filters("all buys in the last 30 days", reference_date=ref)
    assert f_last.start_date == date(2026, 5, 31)
    assert f_last.end_date == ref

    f_between = extract_filters("filings between 2026-05-01 and 2026-06-15")
    assert f_between.start_date == date(2026, 5, 1)
    assert f_between.end_date == date(2026, 6, 15)


def test_extract_ticker_without_stopword_false_positives() -> None:
    assert extract_filters("What did the CEO buy for $AAPL?").ticker == "AAPL"
    assert extract_filters("All sales for MSFT").ticker == "MSFT"
    assert extract_filters("CEO open market stock purchase").ticker is None
    assert extract_filters("top 5 largest buys for CEO").ticker is None
    assert extract_filters("Any NVDA trades?", known_tickers={"NVDA", "AAPL"}).ticker == "NVDA"


def test_extract_roles_amendments_and_ranking() -> None:
    f = extract_filters("top 5 largest CFO Form 4/A purchases")
    assert f.limit == 5
    assert f.sort_by == "value_desc"
    assert f.insider_title == "CFO"
    assert f.is_amendment is True
    assert f.transaction_code == "P"


# ---------------------------------------------------------------------------
# Routing benchmark (5 SQL-leaning + 5 RAG-leaning per docs/PHASES.md)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "Show the top 5 largest open-market purchases over $1M",
        "How many insider sales happened in the last 30 days?",
        "List all buys for AAPL since 2026-06-01",
        "Total value of CEO purchases on the lows list",
        "Which insiders bought more than 50,000 shares?",
    ],
)
def test_route_sql_benchmark(question: str) -> None:
    dec = route_question(question, reference_date=date(2026, 6, 30))
    assert dec.route == "sql", f"Expected SQL for {question!r}, got {dec}"


@pytest.mark.parametrize(
    "question",
    [
        "CEO open market stock purchase",
        "Any interesting director option exercises?",
        "Tell me about notable executive buying activity",
        "Form 4 amendment examples",
        "Indirect ownership gifts by insiders",
    ],
)
def test_route_rag_benchmark(question: str) -> None:
    dec = route_question(question, reference_date=date(2026, 6, 30))
    assert dec.route == "rag", f"Expected RAG for {question!r}, got {dec}"


def test_route_manual_overrides() -> None:
    d_sql = route_question("CEO open market stock purchase", mode="sql")
    assert d_sql.route == "sql"
    d_rag = route_question("top 5 buys over $1M", mode="rag")
    assert d_rag.route == "rag"


# ---------------------------------------------------------------------------
# Session state / follow-up merging
# ---------------------------------------------------------------------------


def test_followup_merges_and_flips_side() -> None:
    assert is_followup_question("only buys")
    assert is_followup_question("over $1M")
    assert is_followup_question("what about sales?")

    first = route_question(
        "List all filings for AAPL since 2026-06-01",
        ui_filters=QueryFilters(trading_date=date(2026, 6, 30)),
    )
    assert first.route == "sql"
    assert first.filters.ticker == "AAPL"

    second = route_question(
        "only buys over $500k",
        prior_filters=first.filters,
        prior_route=first.route,
    )
    assert second.is_followup is True
    assert second.route == "sql"
    assert second.filters.ticker == "AAPL"
    assert second.filters.start_date == date(2026, 6, 1)
    assert second.filters.transaction_code == "P"
    assert second.filters.min_value == pytest.approx(500_000.0)

    third = route_question(
        "what about sales?",
        prior_filters=second.filters,
        prior_route=second.route,
    )
    assert third.filters.ticker == "AAPL"
    assert third.filters.transaction_code == "S"
    assert third.filters.acquired_disposed is None


# ---------------------------------------------------------------------------
# SQL builder & runner
# ---------------------------------------------------------------------------


def test_build_where_clause_universe_and_bounds() -> None:
    f = QueryFilters(
        ticker="aapl",
        trading_date=date(2026, 6, 30),
        universe_group="low",
        transaction_code="P",
        min_value=1_000_000.0,
        start_date=date(2026, 6, 1),
        insider_title="CEO",
        is_amendment=False,
    )
    where_sql, params = build_where_clause(f)
    assert "EXISTS (SELECT 1 FROM universe_snapshot u" in where_sql
    assert "u.trading_date = %s" in where_sql
    assert "u.universe_group = %s" in where_sql
    assert "t.total_value >= %s" in where_sql
    assert "f.insider_title ILIKE %s" in where_sql
    assert "f.is_amendment = %s" in where_sql
    assert params == [
        "AAPL",
        date(2026, 6, 30),
        "low",
        "P",
        1_000_000.0,
        date(2026, 6, 1),
        "%CEO%",
        False,
    ]


class _FakeCursor:
    def __init__(self, summary_row, detail_rows) -> None:
        self._summary_row = summary_row
        self._detail_rows = detail_rows
        self.executed: list[tuple[str, list]] = []
        self._call = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self.executed.append((sql, list(params or [])))
        self._call += 1

    def fetchone(self):
        return self._summary_row

    def fetchall(self):
        return self._detail_rows


class _FakeConn:
    def __init__(self, summary_row, detail_rows) -> None:
        self.cur = _FakeCursor(summary_row, detail_rows)

    def cursor(self):
        return self.cur


def test_run_structured_query_formats_summary_and_rows() -> None:
    summary_row = (
        2,
        1,
        1,
        1,
        Decimal("5000"),
        Decimal("1250000"),
        date(2026, 6, 10),
        date(2026, 6, 12),
    )
    detail_rows = [
        (
            "0001234567-26-000001",
            0,
            "4",
            False,
            date(2026, 6, 13),
            "0000320193",
            "Apple Inc",
            "AAPL",
            "Jane Doe",
            "CEO",
            "nonDerivative",
            "Common Stock",
            date(2026, 6, 12),
            "P",
            "A",
            Decimal("5000"),
            Decimal("250.00"),
            Decimal("1250000.00"),
            "D",
        )
    ]
    conn = _FakeConn(summary_row, detail_rows)
    res = run_structured_query(conn, QueryFilters(ticker="AAPL", min_value=1_000_000.0, limit=5))
    assert res.summary.total_matching_rows == 2
    assert res.summary.total_value == pytest.approx(1_250_000.0)
    assert len(res.rows) == 1
    assert res.rows[0].accession_number == "0001234567-26-000001"
    assert res.rows[0].edgar_url and "320193" in res.rows[0].edgar_url


# ---------------------------------------------------------------------------
# End-to-end answer_question orchestration (mocked DB / Chroma / Ollama)
# ---------------------------------------------------------------------------


def test_answer_question_sql_route() -> None:
    summary_row = (1, 1, 1, 1, Decimal("1000"), Decimal("2000000"), date(2026, 6, 12), date(2026, 6, 12))
    detail_rows = [
        (
            "0001234567-26-000001",
            0,
            "4",
            False,
            date(2026, 6, 13),
            "0000320193",
            "Apple Inc",
            "AAPL",
            "Jane Doe",
            "CEO",
            "nonDerivative",
            "Common Stock",
            date(2026, 6, 12),
            "P",
            "A",
            Decimal("1000"),
            Decimal("2000"),
            Decimal("2000000"),
            "D",
        )
    ]
    conn = _FakeConn(summary_row, detail_rows)
    with patch("lestrade_rag.chat.llm_chat", return_value="Jane Doe bought $2M (0001234567-26-000001)."):
        ans = answer_question("top 5 buys over $1M", conn=conn)
    assert ans.route == "sql"
    assert ans.sql_result is not None
    assert ans.sql_result.summary.total_matching_rows == 1
    assert "0001234567-26-000001" in ans.answer
    assert ans.accessions == ["0001234567-26-000001"]
    assert ans.filters is not None
    assert ans.latency_ms >= 0


def test_sql_summarizer_fallback_when_llm_emits_sql() -> None:
    summary_row = (1, 1, 1, 1, Decimal("1000"), Decimal("2000000"), date(2026, 6, 12), date(2026, 6, 12))
    detail_rows = [
        (
            "0001234567-26-000001",
            0,
            "4",
            False,
            date(2026, 6, 13),
            "0000320193",
            "Apple Inc",
            "AAPL",
            "Jane Doe",
            "CEO",
            "nonDerivative",
            "Common Stock",
            date(2026, 6, 12),
            "P",
            "A",
            Decimal("1000"),
            Decimal("2000"),
            Decimal("2000000"),
            "D",
        )
    ]
    conn = _FakeConn(summary_row, detail_rows)
    dump = "SELECT * FROM matching_transactions ORDER BY value_desc LIMIT 5;"
    assert looks_like_sql_dump(dump)
    with patch("lestrade_rag.chat.llm_chat", return_value=dump):
        ans = answer_question("top 5 buys over $1M", conn=conn)
    assert ans.route == "sql"
    assert not looks_like_sql_dump(ans.answer)
    assert "Postgres matched 1 transactions" in ans.answer
    assert "0001234567-26-000001" in ans.answer
    assert fallback_sql_answer(ans.sql_result).startswith("Postgres matched")


def test_sql_answer_conflicts_when_buys_are_called_sales() -> None:
    summary_row = (1, 1, 1, 1, Decimal("1000"), Decimal("2000000"), date(2026, 6, 12), date(2026, 6, 12))
    detail_rows = [
        (
            "0001234567-26-000001",
            0,
            "4",
            False,
            date(2026, 6, 13),
            "0000320193",
            "Apple Inc",
            "AAPL",
            "Jane Doe",
            "CEO",
            "nonDerivative",
            "Common Stock",
            date(2026, 6, 12),
            "P",
            "A",
            Decimal("1000"),
            Decimal("2000"),
            Decimal("2000000"),
            "D",
        )
    ]
    conn = _FakeConn(summary_row, detail_rows)
    inverted = "These transactions are related to the sale of its stock."
    with patch("lestrade_rag.chat.llm_chat", return_value=inverted):
        ans = answer_question("top 5 buys over $1M", conn=conn)
    assert ans.sql_result is not None
    assert sql_answer_conflicts_with_rows(inverted, ans.sql_result)
    assert "Postgres matched 1 transactions" in ans.answer
    assert "sale of its stock" not in ans.answer.lower()


def test_sql_answer_conflicts_when_top_row_is_omitted() -> None:
    summary_row = (1, 1, 1, 1, Decimal("1000"), Decimal("2000000"), date(2026, 6, 12), date(2026, 6, 12))
    detail_rows = [
        (
            "0001234567-26-000001",
            0,
            "4",
            False,
            date(2026, 6, 13),
            "0000320193",
            "Apple Inc",
            "AAPL",
            "Jane Doe",
            "CEO",
            "nonDerivative",
            "Common Stock",
            date(2026, 6, 12),
            "P",
            "A",
            Decimal("1000"),
            Decimal("2000"),
            Decimal("2000000"),
            "D",
        )
    ]
    conn = _FakeConn(summary_row, detail_rows)
    omitted = "The largest purchase was by someone at another company."
    with patch("lestrade_rag.chat.llm_chat", return_value=omitted):
        ans = answer_question("top 5 buys over $1M", conn=conn)
    assert ans.sql_result is not None
    assert sql_answer_conflicts_with_rows(omitted, ans.sql_result)
    assert "AAPL" in ans.answer
    assert "0001234567-26-000001" in ans.answer


def test_answer_question_rag_scopes_to_session_tickers() -> None:
    fake_chunk = RetrievedChunk(
        chunk_id="0001234567-26-000001:0",
        text="On 2026-06-12, Jane Doe, CEO, at Apple Inc (AAPL) reported an open-market purchase.",
        distance=0.12,
        metadata={
            "accession_number": "0001234567-26-000001",
            "issuer_ticker": "AAPL",
            "insider_name": "Jane Doe",
        },
        edgar_url="https://www.sec.gov/Archives/edgar/data/320193/000123456726000001/0001234567-26-000001-index.htm",
    )
    conn = object()
    with (
        patch(
            "lestrade_rag.universe_ui.tickers_for_session",
            return_value=[("MSFT", "low"), ("AAPL", "high")],
        ),
        patch("lestrade_rag.chat.retrieve", return_value=[fake_chunk]) as retrieve_mock,
        patch("lestrade_rag.chat.llm_chat", return_value="Jane Doe bought shares (0001234567-26-000001)."),
    ):
        ans = answer_question(
            "CEO open market stock purchases",
            trading_date=date(2026, 6, 30),
            insider_name="Doe",
            start_date=date(2026, 6, 1),
            end_date=date(2026, 6, 30),
            routing_mode="rag",
            conn=conn,
        )
    assert ans.route == "rag"
    kwargs = retrieve_mock.call_args.kwargs
    assert kwargs["allowed_tickers"] == ["AAPL", "MSFT"]
    assert kwargs["trading_date"] == date(2026, 6, 30)
    assert kwargs["insider_name"] == "Doe"
    assert kwargs["insider_title"] == "CEO"
    assert kwargs["start_date"] == date(2026, 6, 1)
    assert kwargs["end_date"] == date(2026, 6, 30)


def test_answer_question_sql_falls_back_to_rag_on_db_error() -> None:
    fake_chunk = RetrievedChunk(
        chunk_id="0001234567-26-000001:0",
        text="On 2026-06-12, Jane Doe, CEO, at Apple Inc (AAPL) reported an open-market purchase.",
        distance=0.12,
        metadata={
            "accession_number": "0001234567-26-000001",
            "transaction_index": 0,
            "issuer_ticker": "AAPL",
            "transaction_code": "P",
            "acquired_disposed_code": "A",
        },
        edgar_url="https://www.sec.gov/Archives/edgar/data/320193/000123456726000001/0001234567-26-000001-index.htm",
    )
    with (
        patch("lestrade_rag.universe_ui.connect", side_effect=RuntimeError("db down")),
        patch("lestrade_rag.chat.retrieve", return_value=[fake_chunk]),
        patch("lestrade_rag.chat.llm_chat", return_value="Fallback answer (0001234567-26-000001)."),
    ):
        ans = answer_question("top 5 buys over $1M")
    assert ans.route == "rag"
    assert "fell back to RAG" in ans.route_reason
    assert len(ans.chunks) == 1


def test_build_where_supports_code_and_amendment() -> None:
    w = _build_where(
        ticker="AAPL",
        acquired_disposed=None,
        universe_group=None,
        transaction_code="p",
        is_amendment=True,
    )
    assert w == {
        "$and": [
            {"issuer_ticker": "AAPL"},
            {"transaction_code": "P"},
            {"is_amendment": True},
        ]
    }
