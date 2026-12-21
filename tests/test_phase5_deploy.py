from __future__ import annotations

import io
import json
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest

from lestrade_rag.config import llm_base_url, llm_model, llm_provider
from lestrade_rag.llm_client import LLMError, chat, chat_openai_compat, llm_status
from lestrade_rag.pgvector_store import (
    build_pgvector_where,
    format_pgvector,
    query_pgvector,
)
from lestrade_rag.retrieve import resolve_vector_backend
from lestrade_rag.universe_ui import universe_overview_for_session


# ---------------------------------------------------------------------------
# LLM provider config & OpenAI-compatible client
# ---------------------------------------------------------------------------


def test_llm_provider_defaults_to_ollama(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "LESTRADE_LLM_PROVIDER",
        "LESTRADE_LLM_API_KEY",
        "GROQ_API_KEY",
        "OPENAI_API_KEY",
        "LESTRADE_LLM_MODEL",
    ):
        monkeypatch.delenv(var, raising=False)
    assert llm_provider() == "ollama"
    assert llm_model() == "llama3.2"


def test_llm_provider_auto_detects_groq_key(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("LESTRADE_LLM_PROVIDER", "LESTRADE_LLM_API_KEY", "OPENAI_API_KEY", "LESTRADE_LLM_BASE_URL", "LESTRADE_LLM_MODEL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_123")
    assert llm_provider() == "openai_compat"
    assert "groq.com" in llm_base_url()
    assert "llama" in llm_model()
    ok, msg = llm_status()
    assert ok is True
    assert "groq.com" in msg


def test_chat_openai_compat_parses_response(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {"choices": [{"message": {"content": "CEO bought 1,000 shares (0001-26-0001)."}}]}

    class _FakeResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    captured = {}

    def _fake_urlopen(req, timeout=90.0):
        captured["url"] = req.full_url
        captured["auth"] = req.headers.get("Authorization")
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _FakeResp(json.dumps(payload).encode("utf-8"))

    with patch("lestrade_rag.llm_client.urlopen", side_effect=_fake_urlopen):
        out = chat_openai_compat(
            [{"role": "user", "content": "hi"}],
            model="llama-3.3-70b-versatile",
            base_url="https://api.groq.com/openai/v1",
            api_key="gsk_secret",
        )

    assert out == "CEO bought 1,000 shares (0001-26-0001)."
    assert captured["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert captured["auth"] == "Bearer gsk_secret"
    assert captured["body"]["model"] == "llama-3.3-70b-versatile"


def test_chat_openai_compat_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("LESTRADE_LLM_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(LLMError, match="Missing LLM API key"):
        chat_openai_compat([{"role": "user", "content": "hi"}])


def test_chat_dispatches_to_ollama() -> None:
    with patch("lestrade_rag.llm_client.ollama_chat", return_value="local answer") as m:
        out = chat([{"role": "user", "content": "hi"}], provider="ollama", model="llama3.2")
    assert out == "local answer"
    m.assert_called_once()


# ---------------------------------------------------------------------------
# pgvector helpers & backend selection
# ---------------------------------------------------------------------------


def test_format_pgvector_and_where() -> None:
    assert format_pgvector([0.5, -0.25, 0.0]) == "[0.50000000,-0.25000000,0.00000000]"
    where_sql, params = build_pgvector_where(
        model_id="all-MiniLM-L6-v2",
        ticker="aapl",
        transaction_code="p",
        universe_group="high",
        is_amendment=False,
    )
    assert "model_id = %s" in where_sql
    assert "issuer_ticker = %s" in where_sql
    assert "transaction_code = %s" in where_sql
    assert "universe_group = %s" in where_sql
    assert "is_amendment = %s" in where_sql
    assert params == ["all-MiniLM-L6-v2", "AAPL", "P", "high", False]


def test_pgvector_where_session_person_and_dates() -> None:
    from datetime import date

    where_sql, params = build_pgvector_where(
        model_id="all-MiniLM-L6-v2",
        allowed_tickers=["msft", "AAPL"],
        trading_date=date(2026, 6, 30),
        insider_name="Doe",
        start_date=date(2026, 1, 1),
        end_date=date(2026, 6, 30),
    )
    assert "issuer_ticker = ANY(%s)" in where_sql
    assert "metadata->>'universe_trading_date'" not in where_sql
    assert "metadata->>'insider_name' ILIKE %s" in where_sql
    assert "COALESCE(NULLIF(metadata->>'transaction_date',''), NULLIF(metadata->>'filing_date',''))" in where_sql
    assert params[0] == "all-MiniLM-L6-v2"
    assert params[1] == ["AAPL", "MSFT"]
    assert "%Doe%" in params
    assert "2026-01-01" in params
    assert "2026-06-30" in params


class _FakeCur:
    def __init__(self, rows) -> None:
        self._rows = rows
        self.last_sql = ""
        self.last_params = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self.last_sql = sql
        self.last_params = list(params or [])

    def fetchall(self):
        return self._rows


class _FakeConn:
    def __init__(self, rows) -> None:
        self.cur = _FakeCur(rows)

    def cursor(self):
        return self.cur


def test_query_pgvector_maps_rows() -> None:
    meta = {
        "accession_number": "0001234567-26-000001",
        "transaction_index": 0,
        "issuer_cik": "0000320193",
        "issuer_ticker": "AAPL",
        "transaction_code": "P",
    }
    conn = _FakeConn(
        [("0001234567-26-000001:0", "Jane Doe bought 1000 shares", meta, 0.14)]
    )
    res = query_pgvector(conn, [0.1, 0.2], ticker="AAPL", n_results=3)
    assert len(res) == 1
    assert res[0]["chunk_id"] == "0001234567-26-000001:0"
    assert res[0]["distance"] == pytest.approx(0.14)
    assert res[0]["edgar_url"] and "320193" in res[0]["edgar_url"]
    assert "embedding <=> %s::vector" in conn.cur.last_sql


def test_resolve_vector_backend(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LESTRADE_VECTOR_BACKEND", raising=False)
    monkeypatch.delenv("LESTRADE_CHROMA_PERSIST_DIR", raising=False)
    assert resolve_vector_backend() == "pgvector"
    assert resolve_vector_backend(persist_directory=str(tmp_path)) == "chroma"
    assert resolve_vector_backend(backend="pgvector", persist_directory=str(tmp_path)) == "pgvector"


def test_universe_overview_for_session_formats_rows() -> None:
    conn = _FakeConn(
        [
            (
                "AAPL",
                "high",
                "Apple Inc",
                3,
                5,
                2,
                1,
                Decimal("500000"),
                Decimal("120000"),
                date(2026, 6, 28),
            )
        ]
    )
    rows = universe_overview_for_session(conn, date(2026, 6, 30), universe_group="high")
    assert len(rows) == 1
    assert rows[0]["ticker"] == "AAPL"
    assert rows[0]["list"] == "high"
    assert rows[0]["filings"] == 3
    assert rows[0]["buys (P)"] == 2
    assert rows[0]["buy_value"] == pytest.approx(500_000.0)
    assert rows[0]["latest_tx_date"] == "2026-06-28"
