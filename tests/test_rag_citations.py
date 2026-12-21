from __future__ import annotations

from datetime import date

from lestrade_rag.citations import accession_to_edgar_index_url
from lestrade_rag.retrieve import _build_where, chunk_matches_filters, rank_filtered_records


def test_edgar_url_with_cik() -> None:
    url = accession_to_edgar_index_url("0001234567-26-000001", "0000320193")
    assert url is not None
    assert "320193" in url
    assert "000123456726000001" in url
    assert url.endswith("-index.htm")


def test_build_where_ticker_and_side() -> None:
    w = _build_where(ticker="aapl", acquired_disposed="P", universe_group="high")
    assert w is not None
    assert "$and" in w
    assert {"issuer_ticker": "AAPL"} in w["$and"]
    assert {"acquired_disposed_code": "A"} in w["$and"]
    assert {"universe_group": "high"} in w["$and"]


def test_build_where_session_tickers() -> None:
    w = _build_where(
        ticker=None,
        acquired_disposed=None,
        universe_group="high",
        trading_date=date(2026, 6, 30),
        allowed_tickers=["msft", "AAPL", "aapl"],
    )
    assert w is not None
    assert {"issuer_ticker": {"$in": ["AAPL", "MSFT"]}} in w["$and"]
    assert {"universe_group": "high"} in w["$and"]
    assert {"universe_trading_date": "2026-06-30"} not in w["$and"]


def test_build_where_session_date_fallback_without_tickers() -> None:
    w = _build_where(
        ticker=None,
        acquired_disposed=None,
        universe_group=None,
        trading_date=date(2026, 5, 6),
        allowed_tickers=None,
    )
    assert w == {"universe_trading_date": "2026-05-06"}


def test_chunk_matches_person_and_date_window() -> None:
    meta = {
        "insider_name": "Jane Q. Doe",
        "filing_date": "2026-06-13",
    }
    assert chunk_matches_filters(
        meta,
        insider_name="doe",
        start_date=date(2026, 6, 1),
        end_date=date(2026, 6, 30),
    )
    assert not chunk_matches_filters(meta, insider_name="smith")
    assert not chunk_matches_filters(
        meta,
        start_date=date(2026, 7, 1),
        end_date=date(2026, 7, 31),
    )
    assert chunk_matches_filters(
        meta,
        insider_title="CEO",
        text="On 2026-06-12, Jane Q. Doe, CEO, at Apple Inc reported a purchase.",
    )
    assert not chunk_matches_filters(
        meta,
        insider_title="CEO",
        text="On 2026-06-12, Jane Q. Doe, director, at Apple Inc reported a purchase.",
    )


def test_rank_filtered_records_keeps_person_matches() -> None:
    ranked = rank_filtered_records(
        [1.0, 0.0],
        ids=["a", "b", "c"],
        documents=["alpha", "beta", "gamma"],
        metadatas=[
            {"insider_name": "Other Person", "filing_date": "2026-06-01"},
            {"insider_name": "Denzel Nora", "filing_date": "2026-06-02"},
            {"insider_name": "Nora Denzel", "filing_date": "2026-05-01"},
        ],
        embeddings=[[1.0, 0.0], [0.8, 0.2], [0.0, 1.0]],
        insider_name="Nora",
        start_date=date(2026, 6, 1),
        end_date=date(2026, 6, 30),
        n_results=5,
    )
    assert ranked["ids"][0] == ["b"]
    assert ranked["documents"][0] == ["beta"]
