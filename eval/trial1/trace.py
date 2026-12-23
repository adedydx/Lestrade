#!/usr/bin/env python3
"""Trial 1 tracer. Observes frozen answer_question(); does not change V1."""

from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

OUT_DIR = Path(__file__).resolve().parent
CASES_PATH = OUT_DIR / "cases.json"
TRACE_PATH = OUT_DIR / "traces.jsonl"


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def configure_runtime() -> None:
    """Load the same local settings the app uses. Do not rewrite V1 connection code."""
    load_dotenv(ROOT / ".env")
    host_chroma = ROOT / "data" / "chroma"
    chroma_env = (os.environ.get("LESTRADE_CHROMA_PERSIST_DIR") or "").strip()
    if chroma_env in ("", "/opt/airflow/chroma") and host_chroma.is_dir():
        os.environ["LESTRADE_CHROMA_PERSIST_DIR"] = str(host_chroma)
    os.environ.setdefault("LESTRADE_VECTOR_BACKEND", "chroma")
    os.environ.setdefault("LESTRADE_LLM_PROVIDER", "ollama")
    os.environ.setdefault("LESTRADE_OLLAMA_MODEL", "llama3.2")

    direct = (
        os.environ.get("LESTRADE_DATABASE_URL")
        or os.environ.get("AIRFLOW_CONN_LESTRADE_RDS")
        or os.environ.get("DATABASE_URL")
        or ""
    ).strip()
    if direct.startswith("postgresql+psycopg2://"):
        direct = "postgresql://" + direct[len("postgresql+psycopg2://") :]
        os.environ["LESTRADE_DATABASE_URL"] = direct


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "active_summary"):
        return value.active_summary()
    return str(value)


def serialize_answer(result: Any) -> dict[str, Any]:
    sql_summary = None
    sql_rows = []
    if result.sql_result is not None:
        summary = result.sql_result.summary
        sql_summary = {
            "total_matching_rows": summary.total_matching_rows,
            "distinct_filings": summary.distinct_filings,
            "distinct_tickers": summary.distinct_tickers,
            "distinct_insiders": summary.distinct_insiders,
            "total_shares": _jsonable(summary.total_shares),
            "total_value": _jsonable(summary.total_value),
            "min_tx_date": _jsonable(summary.min_tx_date),
            "max_tx_date": _jsonable(summary.max_tx_date),
        }
        for row in result.sql_result.rows:
            sql_rows.append(
                {
                    "accession_number": row.accession_number,
                    "ticker": row.issuer_ticker,
                    "insider_name": row.insider_name,
                    "insider_title": row.insider_title,
                    "transaction_code": row.transaction_code,
                    "transaction_date": _jsonable(row.transaction_date),
                    "shares": _jsonable(row.shares),
                    "total_value": _jsonable(row.total_value),
                }
            )
    chunks = []
    for chunk in result.chunks:
        meta = chunk.metadata or {}
        chunks.append(
            {
                "chunk_id": chunk.chunk_id,
                "accession_number": meta.get("accession_number"),
                "ticker": meta.get("issuer_ticker"),
                "insider_name": meta.get("insider_name"),
                "insider_title": meta.get("insider_title"),
                "transaction_code": meta.get("transaction_code"),
                "distance": chunk.distance,
                "text": chunk.text,
            }
        )
    return {
        "route": result.route,
        "route_reason": result.route_reason,
        "filters": result.filters.active_summary() if result.filters else {},
        "accessions": result.accessions,
        "sql_summary": sql_summary,
        "sql_rows": sql_rows,
        "chunks": chunks,
        "answer": result.answer,
        "latency_ms": result.latency_ms,
    }


def main() -> int:
    configure_runtime()
    from lestrade_rag.chat import answer_question

    cases = json.loads(CASES_PATH.read_text())
    prior_by_id: dict[str, Any] = {}
    TRACE_PATH.write_text("")
    print(f"writing {TRACE_PATH}")

    from lestrade_rag.universe_ui import connect, tickers_for_session

    known_by_date: dict[str, set[str]] = {}
    conn = connect()
    try:
        for case in cases:
            td = case.get("trading_date")
            if td and td not in known_by_date:
                rows = tickers_for_session(conn, date.fromisoformat(td))
                known_by_date[td] = {t for t, _ in rows if t}
    finally:
        conn.close()

    for case in cases:
        prior = prior_by_id.get(case.get("followup_of") or "")
        kwargs: dict[str, Any] = {
            "routing_mode": case.get("routing_mode") or "auto",
            "trading_date": date.fromisoformat(case["trading_date"]) if case.get("trading_date") else None,
            "ticker": case.get("ticker"),
            "insider_name": case.get("insider_name"),
            "known_tickers": known_by_date.get(case.get("trading_date") or "") or None,
        }
        if prior is not None:
            kwargs["prior_filters"] = prior.filters
            kwargs["prior_route"] = prior.route
            kwargs["history"] = [
                {"role": "user", "content": prior_by_id[case["followup_of"] + "::q"]},
                {"role": "assistant", "content": prior.answer},
            ]
        print(f"running {case['id']} …", flush=True)
        result = answer_question(case["question"], **kwargs)
        prior_by_id[case["id"]] = result
        prior_by_id[case["id"] + "::q"] = case["question"]
        record = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "case": case,
            "trace": serialize_answer(result),
        }
        with TRACE_PATH.open("a") as fh:
            fh.write(json.dumps(record, default=str) + "\n")
        print(
            f"  route={result.route} hits="
            f"{(result.sql_result.summary.total_matching_rows if result.sql_result else len(result.chunks))} "
            f"latency_ms={result.latency_ms}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
