#!/usr/bin/env python3
"""Trial 3 component eval. Scores router, SQL, and retrieval. Does not call the generator."""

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

CASES_PATH = ROOT / "eval" / "trial2" / "cases.json"
OUT_DIR = Path(__file__).resolve().parent
SCORES_PATH = OUT_DIR / "scores.json"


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
    direct = (
        os.environ.get("LESTRADE_DATABASE_URL")
        or os.environ.get("AIRFLOW_CONN_LESTRADE_RDS")
        or os.environ.get("DATABASE_URL")
        or ""
    ).strip()
    if direct.startswith("postgresql+psycopg2://"):
        os.environ["LESTRADE_DATABASE_URL"] = "postgresql://" + direct.split("://", 1)[1]


def _ui_filters(case: dict[str, Any]):
    from lestrade_rag.router import QueryFilters

    return QueryFilters(
        ticker=case.get("ticker"),
        trading_date=date.fromisoformat(case["trading_date"]) if case.get("trading_date") else None,
        insider_name=case.get("insider_name"),
    )


def _close_enough(actual: Any, expected: Any, tol: float = 0.02) -> bool:
    if actual is None or expected is None:
        return actual == expected
    try:
        return abs(float(actual) - float(expected)) <= tol
    except (TypeError, ValueError):
        return actual == expected


def _filters_match(actual: dict[str, Any], expected: dict[str, Any]) -> tuple[bool, list[str]]:
    misses: list[str] = []
    for key, want in expected.items():
        if key == "limit":
            # QueryFilters.active_summary() omits limit. Score it from the filter object.
            continue
        got = actual.get(key)
        if key in {"min_value", "max_value", "min_shares"}:
            if not _close_enough(got, want, tol=0.001):
                misses.append(f"{key}: got {got!r} want {want!r}")
        elif str(got) != str(want):
            misses.append(f"{key}: got {got!r} want {want!r}")
    return (not misses), misses


def _public_filters(filters: Any) -> dict[str, Any]:
    out = dict(filters.active_summary())
    out["limit"] = filters.limit
    return out


def _chunk_satisfies(chunk: Any, gold: dict[str, Any], filters: dict[str, Any]) -> bool:
    meta = chunk.metadata or {}
    text = str(chunk.text or "")
    ticker = (filters.get("ticker") or gold.get("filters", {}).get("ticker") or "")
    if ticker and str(meta.get("issuer_ticker") or "").upper() != str(ticker).upper():
        return False
    code = filters.get("transaction_code") or (gold.get("filters") or {}).get("transaction_code")
    if code and str(meta.get("transaction_code") or "").upper() != str(code).upper():
        return False
    name = filters.get("insider_name") or (gold.get("filters") or {}).get("insider_name")
    if name and name.strip().lower() not in str(meta.get("insider_name") or "").lower():
        return False
    title = filters.get("insider_title") or (gold.get("filters") or {}).get("insider_title")
    if title:
        hay = f"{meta.get('insider_title') or ''} {text}".lower()
        if title.strip().lower() not in hay:
            return False
    # Question-level gold for the 10% owner trap.
    role = (gold.get("filters_expected_by_question") or {}).get("insider_role")
    if role:
        hay = f"{meta.get('insider_title') or ''} {text}".lower()
        if "ten percent" not in hay and "10%" not in hay:
            return False
    allowed = gold.get("allowed_people")
    if allowed:
        person = str(meta.get("insider_name") or "")
        if person not in allowed and not any(a.lower() in person.lower() or person.lower() in a.lower() for a in allowed):
            return False
    return True


def _accession_metrics(retrieved: list[str], gold_acc: list[str]) -> dict[str, Any]:
    if not gold_acc:
        return {"recall_at_k": None, "mrr": None, "hits": []}
    hits = [acc for acc in gold_acc if acc in retrieved]
    recall = len(hits) / len(gold_acc)
    mrr = 0.0
    for i, acc in enumerate(retrieved, start=1):
        if acc in gold_acc:
            mrr = 1.0 / i
            break
    return {"recall_at_k": recall, "mrr": mrr, "hits": hits}


def main() -> int:
    configure_runtime()
    from lestrade_rag.retrieve import retrieve
    from lestrade_rag.router import route_question
    from lestrade_rag.sql_query import run_structured_query
    from lestrade_rag.universe_ui import connect, tickers_for_session

    dataset = json.loads(CASES_PATH.read_text())
    cases = dataset["cases"]
    conn = connect()
    known_by_date: dict[str, set[str]] = {}
    try:
        for case in cases:
            td = case.get("trading_date")
            if td and td not in known_by_date:
                rows = tickers_for_session(conn, date.fromisoformat(td))
                known_by_date[td] = {t for t, _ in rows if t}

        prior: dict[str, Any] = {}
        results: list[dict[str, Any]] = []

        for case in cases:
            known = known_by_date.get(case.get("trading_date") or "") or None
            prior_case = prior.get(case.get("followup_of") or "")
            ui = _ui_filters(case)
            auto = route_question(
                case["question"],
                ui_filters=ui,
                prior_filters=prior_case["filters"] if prior_case else None,
                prior_route=prior_case["route"] if prior_case else None,
                mode="auto",
                known_tickers=known,
            )
            prior[case["id"]] = {"filters": auto.filters, "route": auto.route}

            gold = case.get("gold") or {}
            record: dict[str, Any] = {
                "id": case["id"],
                "slice": case["slice"],
                "question": case["question"],
                "routing_mode": case.get("routing_mode") or "auto",
                "expected_route": case["expected_route"],
                "auto_route": auto.route,
                "auto_reason": auto.reason,
                "auto_filters": _public_filters(auto.filters),
            }

            if (case.get("routing_mode") or "auto") == "auto":
                reason_needles = gold.get("route_reason_contains") or []
                reason_ok = all(n.lower() in auto.reason.lower() for n in reason_needles)
                record["router"] = {
                    "scored": True,
                    "route_ok": auto.route == case["expected_route"],
                    "reason_ok": reason_ok if reason_needles else None,
                    "pass": auto.route == case["expected_route"] and (reason_ok if reason_needles else True),
                }
            else:
                record["router"] = {"scored": False, "note": "pinned routing_mode; auto router not the pass rule"}

            expected_filters = gold.get("filters")
            if expected_filters:
                # Compare against the filters of the path under test.
                pass

            if case["expected_route"] == "sql" or case["slice"] == "sql":
                pinned = route_question(
                    case["question"],
                    ui_filters=ui,
                    prior_filters=prior_case["filters"] if prior_case else None,
                    prior_route=prior_case["route"] if prior_case else None,
                    mode="sql",
                    known_tickers=known,
                )
                sql_res = run_structured_query(conn, pinned.filters)
                summary = sql_res.summary
                checks: list[str] = []
                ok = True
                if expected_filters:
                    match, misses = _filters_match(pinned.filters.active_summary(), expected_filters)
                    if not match:
                        ok = False
                        checks.extend(misses)
                    if "limit" in expected_filters and pinned.filters.limit != expected_filters["limit"]:
                        ok = False
                        checks.append(
                            f"limit: got {pinned.filters.limit} want {expected_filters['limit']}"
                        )
                    if "limit" in expected_filters:
                        want_rows = min(int(expected_filters["limit"]), summary.total_matching_rows)
                        if summary.total_matching_rows > 0 and len(sql_res.rows) != want_rows:
                            ok = False
                            checks.append(
                                f"returned_rows: got {len(sql_res.rows)} want {want_rows}"
                            )
                if "total_matching_rows" in gold and summary.total_matching_rows != gold["total_matching_rows"]:
                    ok = False
                    checks.append(
                        f"total_matching_rows: got {summary.total_matching_rows} want {gold['total_matching_rows']}"
                    )
                if "matching_rows" in gold and summary.total_matching_rows != gold["matching_rows"]:
                    ok = False
                    checks.append(
                        f"matching_rows: got {summary.total_matching_rows} want {gold['matching_rows']}"
                    )
                if "total_value" in gold and not _close_enough(summary.total_value, gold["total_value"], tol=0.05):
                    ok = False
                    checks.append(f"total_value: got {summary.total_value} want {gold['total_value']}")
                if gold.get("transaction_code"):
                    bad = [
                        r.transaction_code
                        for r in sql_res.rows
                        if (r.transaction_code or "").upper() != gold["transaction_code"]
                    ]
                    if bad:
                        ok = False
                        checks.append(f"transaction_code mismatch in returned rows: {bad[:5]}")
                for i, want in enumerate(gold.get("top_rows") or []):
                    if i >= len(sql_res.rows):
                        ok = False
                        checks.append(f"missing top row {i+1}")
                        continue
                    got = sql_res.rows[i]
                    if want.get("ticker") and (got.issuer_ticker or "").upper() != want["ticker"].upper():
                        ok = False
                        checks.append(f"top row {i+1} ticker got {got.issuer_ticker} want {want['ticker']}")
                    if want.get("accession_number") and got.accession_number != want["accession_number"]:
                        ok = False
                        checks.append(
                            f"top row {i+1} accession got {got.accession_number} want {want['accession_number']}"
                        )
                    if "total_value" in want and not _close_enough(got.total_value, want["total_value"]):
                        ok = False
                        checks.append(f"top row {i+1} value got {got.total_value} want {want['total_value']}")
                    if "shares" in want and not _close_enough(got.shares, want["shares"], tol=0.1):
                        ok = False
                        checks.append(f"top row {i+1} shares got {got.shares} want {want['shares']}")
                record["sql"] = {
                    "scored": True,
                    "pass": ok,
                    "filters": _public_filters(pinned.filters),
                    "total_matching_rows": summary.total_matching_rows,
                    "total_value": summary.total_value,
                    "returned_rows": len(sql_res.rows),
                    "top_accessions": [r.accession_number for r in sql_res.rows[:5]],
                    "misses": checks,
                }
            else:
                record["sql"] = {"scored": False}

            if case["expected_route"] == "rag" or case["slice"] == "rag":
                pinned = route_question(
                    case["question"],
                    ui_filters=ui,
                    prior_filters=prior_case["filters"] if prior_case else None,
                    prior_route=prior_case["route"] if prior_case else None,
                    mode="rag",
                    known_tickers=known,
                )
                allowed = None
                if pinned.filters.trading_date is not None:
                    rows = tickers_for_session(
                        conn,
                        pinned.filters.trading_date,
                        universe_group=pinned.filters.universe_group,
                    )
                    allowed = sorted({t for t, _ in rows})
                chunks = retrieve(
                    case["question"],
                    ticker=pinned.filters.ticker,
                    acquired_disposed=pinned.filters.acquired_disposed,
                    universe_group=pinned.filters.universe_group,
                    transaction_code=pinned.filters.transaction_code,
                    is_amendment=pinned.filters.is_amendment,
                    trading_date=pinned.filters.trading_date,
                    allowed_tickers=allowed,
                    start_date=pinned.filters.start_date,
                    end_date=pinned.filters.end_date,
                    insider_name=pinned.filters.insider_name,
                    insider_title=pinned.filters.insider_title,
                    conn=conn,
                )
                retrieved_acc = []
                for ch in chunks:
                    acc = str((ch.metadata or {}).get("accession_number") or "").strip()
                    if acc and acc not in retrieved_acc:
                        retrieved_acc.append(acc)
                filter_hits = [_chunk_satisfies(ch, gold, pinned.filters.active_summary()) for ch in chunks]
                precision = (sum(filter_hits) / len(chunks)) if chunks else None
                gold_acc = list(gold.get("must_include_accessions") or [])
                acc_metrics = _accession_metrics(retrieved_acc, gold_acc)
                misses: list[str] = []
                ok = True
                if gold.get("must_refuse") or gold.get("matching_rows") == 0:
                    if chunks:
                        ok = False
                        misses.append(f"expected empty retrieval, got {len(chunks)} chunks")
                else:
                    if not chunks:
                        ok = False
                        misses.append("expected retrieved evidence, got 0 chunks")
                    if precision is not None and precision < 1.0:
                        ok = False
                        misses.append(f"filter precision {precision:.2f}")
                    if gold_acc and acc_metrics["recall_at_k"] < 1.0:
                        ok = False
                        misses.append(
                            f"accession recall@k {acc_metrics['recall_at_k']:.2f}; missing "
                            f"{[a for a in gold_acc if a not in retrieved_acc]}"
                        )
                record["retrieval"] = {
                    "scored": True,
                    "pass": ok,
                    "filters": _public_filters(pinned.filters),
                    "n_chunks": len(chunks),
                    "accessions": retrieved_acc,
                    "filter_precision": precision,
                    "recall_at_k": acc_metrics["recall_at_k"],
                    "mrr": acc_metrics["mrr"],
                    "chunk_preview": [
                        {
                            "accession_number": (ch.metadata or {}).get("accession_number"),
                            "ticker": (ch.metadata or {}).get("issuer_ticker"),
                            "insider_name": (ch.metadata or {}).get("insider_name"),
                            "transaction_code": (ch.metadata or {}).get("transaction_code"),
                        }
                        for ch in chunks
                    ],
                    "misses": misses,
                }
            else:
                record["retrieval"] = {"scored": False}

            results.append(record)
            print(
                f"{case['id']} router={record['router'].get('pass')} "
                f"sql={record['sql'].get('pass')} rag={record['retrieval'].get('pass')}",
                flush=True,
            )
    finally:
        conn.close()

    def _rate(items: list[dict[str, Any]], key: str) -> dict[str, Any]:
        scored = [r[key] for r in items if r[key].get("scored")]
        passed = [x for x in scored if x.get("pass")]
        return {
            "n": len(scored),
            "passed": len(passed),
            "accuracy": (len(passed) / len(scored)) if scored else None,
        }

    router_slice = [r for r in results if r["slice"] == "router"]
    summary = {
        "router_all_auto": _rate(results, "router"),
        "router_slice": _rate(router_slice, "router"),
        "sql": _rate(results, "sql"),
        "retrieval": _rate(results, "retrieval"),
    }
    payload = {
        "trial": "trial3",
        "created": datetime.now(timezone.utc).isoformat(),
        "dataset_id": dataset["dataset_id"],
        "generator_called": False,
        "ragas_used": False,
        "summary": summary,
        "cases": results,
    }
    SCORES_PATH.write_text(json.dumps(payload, indent=2, default=str) + "\n")
    print(json.dumps(summary, indent=2))
    print(f"wrote {SCORES_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
