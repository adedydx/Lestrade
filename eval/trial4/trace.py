#!/usr/bin/env python3
"""Trial 4 tracer. Observes frozen answer_question(); does not change V1 or call a judge."""

from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

CASES_PATH = ROOT / "eval" / "trial2" / "cases.json"
OUT_DIR = Path(__file__).resolve().parent
TRACE_PATH = OUT_DIR / "traces.jsonl"

RAG_EMPTY_REFUSAL = (
    "I could not find matching Form 4 transactions for that question "
    "with the current filters. Try clearing the ticker, person, date, or side filter, or broadening the question."
)


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def configure_runtime() -> None:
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
        os.environ["LESTRADE_DATABASE_URL"] = "postgresql://" + direct.split("://", 1)[1]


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


def _public_filters(filters: Any) -> dict[str, Any]:
    if filters is None:
        return {}
    out = dict(filters.active_summary())
    out["limit"] = filters.limit
    return out


def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    return date.fromisoformat(str(value)[:10])


def filters_from_trace(raw: dict[str, Any]):
    from lestrade_rag.router import QueryFilters

    return QueryFilters(
        ticker=raw.get("ticker"),
        trading_date=_parse_date(raw.get("trading_date")),
        universe_group=raw.get("universe_group"),
        transaction_code=raw.get("transaction_code"),
        acquired_disposed=raw.get("acquired_disposed"),
        min_value=raw.get("min_value"),
        max_value=raw.get("max_value"),
        min_shares=raw.get("min_shares"),
        start_date=_parse_date(raw.get("start_date")),
        end_date=_parse_date(raw.get("end_date")),
        insider_name=raw.get("insider_name"),
        insider_title=raw.get("insider_title"),
        is_amendment=raw.get("is_amendment"),
        sort_by=raw.get("sort_by") or "date_desc",
        limit=int(raw.get("limit") or 20),
    )


def prior_from_record(record: dict[str, Any]) -> SimpleNamespace:
    trace = record["trace"]
    return SimpleNamespace(
        filters=filters_from_trace(trace.get("filters") or {}),
        route=trace.get("route"),
        answer=trace.get("answer") or "",
    )


def load_existing_traces() -> dict[str, dict[str, Any]]:
    existing: dict[str, dict[str, Any]] = {}
    if not TRACE_PATH.exists():
        return existing
    for line in TRACE_PATH.read_text().splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        existing[record["case"]["id"]] = record
    return existing


def answer_with_retry(answer_question, question: str, kwargs: dict[str, Any], attempts: int = 3):
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return answer_question(question, **kwargs)
        except Exception as exc:
            last_error = exc
            print(f"  attempt {attempt} failed: {type(exc).__name__}", flush=True)
    assert last_error is not None
    raise last_error


def serialize_answer(result: Any) -> dict[str, Any]:
    from lestrade_rag.chat import fallback_sql_answer

    sql_summary = None
    sql_rows: list[dict[str, Any]] = []
    sql_fallback = False
    sql_empty = False
    if result.sql_result is not None:
        summary = result.sql_result.summary
        sql_empty = summary.total_matching_rows == 0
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
                    "filing_date": _jsonable(row.filing_date),
                    "shares": _jsonable(row.shares),
                    "price_per_share": _jsonable(row.price_per_share),
                    "total_value": _jsonable(row.total_value),
                }
            )
        if not sql_empty:
            sql_fallback = (result.answer or "").strip() == fallback_sql_answer(result.sql_result).strip()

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
                "transaction_date": meta.get("transaction_date"),
                "filing_date": meta.get("filing_date"),
                "distance": chunk.distance,
                "text": chunk.text,
            }
        )

    rag_empty = result.route == "rag" and not chunks
    generator_called = not sql_empty and not rag_empty
    return {
        "route": result.route,
        "route_reason": result.route_reason,
        "filters": _public_filters(result.filters),
        "accessions": result.accessions,
        "sql_summary": sql_summary,
        "sql_rows": sql_rows,
        "chunks": chunks,
        "answer": result.answer,
        "latency_ms": result.latency_ms,
        "sql_fallback": sql_fallback,
        "sql_empty": sql_empty,
        "rag_empty_refusal": rag_empty and (result.answer or "").strip() == RAG_EMPTY_REFUSAL,
        "generator_called": generator_called,
    }


def main() -> int:
    configure_runtime()
    from lestrade_rag.chat import answer_question
    from lestrade_rag.universe_ui import connect, tickers_for_session

    dataset = json.loads(CASES_PATH.read_text())
    cases = dataset["cases"]
    prior_by_id: dict[str, Any] = {}
    existing = load_existing_traces()
    if existing:
        print(f"resuming {TRACE_PATH} with {len(existing)} saved traces", flush=True)
    else:
        TRACE_PATH.write_text("")
        print(f"writing {TRACE_PATH}", flush=True)

    known_by_date: dict[str, set[str]] = {}
    conn = connect()
    try:
        for case in cases:
            td = case.get("trading_date")
            if td and td not in known_by_date:
                rows = tickers_for_session(conn, date.fromisoformat(td))
                known_by_date[td] = {t for t, _ in rows if t}

        for case in cases:
            prior = prior_by_id.get(case.get("followup_of") or "")
            kwargs: dict[str, Any] = {
                "routing_mode": case.get("routing_mode") or "auto",
                "trading_date": date.fromisoformat(case["trading_date"]) if case.get("trading_date") else None,
                "ticker": case.get("ticker"),
                "insider_name": case.get("insider_name"),
                "known_tickers": known_by_date.get(case.get("trading_date") or "") or None,
                "conn": conn,
            }
            if prior is not None:
                kwargs["prior_filters"] = prior.filters
                kwargs["prior_route"] = prior.route
                kwargs["history"] = [
                    {"role": "user", "content": prior_by_id[case["followup_of"] + "::q"]},
                    {"role": "assistant", "content": prior.answer},
                ]
            saved = existing.get(case["id"])
            if saved is not None:
                prior_by_id[case["id"]] = prior_from_record(saved)
                prior_by_id[case["id"] + "::q"] = case["question"]
                print(f"skipping {case['id']} (already traced)", flush=True)
                continue
            print(f"running {case['id']} …", flush=True)
            result = answer_with_retry(answer_question, case["question"], kwargs)
            prior_by_id[case["id"]] = result
            prior_by_id[case["id"] + "::q"] = case["question"]
            trace = serialize_answer(result)
            record = {
                "ts": datetime.now(timezone.utc).isoformat(),
                "dataset_id": dataset["dataset_id"],
                "dataset_version": dataset.get("version"),
                "case": {
                    "id": case["id"],
                    "slice": case["slice"],
                    "routing_mode": case.get("routing_mode") or "auto",
                    "trading_date": case.get("trading_date"),
                    "ticker": case.get("ticker"),
                    "insider_name": case.get("insider_name"),
                    "question": case["question"],
                    "expected_route": case["expected_route"],
                    "followup_of": case.get("followup_of"),
                    "pair_id": case.get("pair_id"),
                    "turn": case.get("turn"),
                },
                "trace": trace,
            }
            with TRACE_PATH.open("a") as fh:
                fh.write(json.dumps(record, default=str) + "\n")
            hits = (
                result.sql_result.summary.total_matching_rows
                if result.sql_result is not None
                else len(result.chunks)
            )
            print(
                f"  route={result.route} hits={hits} fallback={trace['sql_fallback']} "
                f"generator={trace['generator_called']} latency_ms={result.latency_ms}",
                flush=True,
            )
    finally:
        conn.close()
    print(f"wrote {TRACE_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
