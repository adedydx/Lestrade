#!/usr/bin/env python3
"""Trial 4 scorer. Scores saved traces. Does not regenerate V1 answers."""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from claude_judge import DIMENSIONS, configure_judge_env, judge_dimension, judge_ready

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = Path(__file__).resolve().parent
TRACES_PATH = OUT_DIR / "traces.jsonl"
CASES_PATH = ROOT / "eval" / "trial2" / "cases.json"
SCORES_PATH = OUT_DIR / "scores.json"

ACCESSION_RE = re.compile(r"\b\d{10}-\d{2}-\d{6}\b")
BUY_RE = re.compile(r"\b(buy|buys|bought|purchase|purchases|purchased)\b", re.I)
SELL_RE = re.compile(r"\b(sale|sales|sold|sell|sells|selling)\b", re.I)
REFUSAL_RE = re.compile(
    r"(could not find|no form 4|nothing matched|insufficient|do not have|don't have|no matching)",
    re.I,
)


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line in path.read_text().splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def evidence_accessions(trace: dict[str, Any]) -> list[str]:
    seen: list[str] = []
    for acc in trace.get("accessions") or []:
        text = str(acc or "").strip()
        if text and text not in seen:
            seen.append(text)
    return seen


def cited_accessions(answer: str) -> list[str]:
    seen: list[str] = []
    for acc in ACCESSION_RE.findall(answer or ""):
        if acc not in seen:
            seen.append(acc)
    return seen


def contains_number(answer: str, value: Any) -> bool:
    if value is None:
        return False
    raw = str(answer or "")
    n = int(value) if float(value) == int(float(value)) else None
    candidates = {str(value), f"{float(value):,.2f}", f"{float(value):.2f}"}
    if n is not None:
        candidates.update({str(n), f"{n:,}"})
    for candidate in candidates:
        pattern = r"(?<![\d,])" + re.escape(candidate) + r"(?![\d,])"
        if re.search(pattern, raw):
            return True
    return False


def looks_like_refusal(answer: str) -> bool:
    return bool(REFUSAL_RE.search(answer or ""))


def deterministic_score(case: dict[str, Any], trace: dict[str, Any]) -> dict[str, Any]:
    gold = case.get("gold") or {}
    req = case.get("answer_requirements") or {}
    answer = str(trace.get("answer") or "")
    evidence = evidence_accessions(trace)
    cited = cited_accessions(answer)
    misses: list[str] = []

    route_ok = trace.get("route") == case.get("expected_route")
    if not route_ok:
        misses.append(f"route got {trace.get('route')} want {case.get('expected_route')}")

    sql_checks: dict[str, Any] = {"scored": False}
    if trace.get("route") == "sql" or case.get("expected_route") == "sql":
        sql_ok = True
        sql_misses: list[str] = []
        count = gold.get("must_state_count", req.get("must_state_count", gold.get("total_matching_rows")))
        if gold.get("must_refuse"):
            count = gold.get("matching_rows", 0)
        if count is not None and case.get("slice") in {"sql", "followup", "router", "refusal"}:
            if "how many" in case["question"].lower() or req.get("must_state_count") is not None or gold.get("must_refuse"):
                if not contains_number(answer, count) and not (gold.get("must_refuse") and looks_like_refusal(answer)):
                    sql_ok = False
                    sql_misses.append(f"answer does not state count {count}")
        if gold.get("transaction_code") == "P" and SELL_RE.search(answer) and not BUY_RE.search(answer):
            sql_ok = False
            sql_misses.append("buy question answered as sales")
        if gold.get("transaction_code") == "S" and BUY_RE.search(answer) and not SELL_RE.search(answer):
            sql_ok = False
            sql_misses.append("sale question answered as buys")
        top_rows = gold.get("top_rows") or []
        if top_rows and not gold.get("must_refuse"):
            top = top_rows[0]
            ticker = str(top.get("ticker") or "")
            if ticker and ticker.upper() not in answer.upper():
                sql_ok = False
                sql_misses.append(f"top ticker {ticker} missing from answer")
        sql_checks = {"scored": True, "pass": sql_ok, "misses": sql_misses}
        misses.extend(sql_misses)

    citation_checks = {"scored": False}
    if req.get("citations_required") or cited:
        citation_ok = True
        citation_misses: list[str] = []
        unknown = [acc for acc in cited if acc not in evidence]
        if unknown:
            citation_ok = False
            citation_misses.append(f"cited accessions not in evidence: {unknown}")
        if req.get("citations_required") and evidence and not cited:
            citation_ok = False
            citation_misses.append("citations required but answer has no accession")
        citation_checks = {
            "scored": True,
            "pass": citation_ok,
            "cited": cited,
            "evidence": evidence,
            "misses": citation_misses,
        }
        misses.extend(citation_misses)

    refusal_checks = {"scored": False}
    if gold.get("must_refuse"):
        refusal_ok = True
        refusal_misses: list[str] = []
        if not looks_like_refusal(answer) and not (
            gold.get("matching_rows") == 0 and contains_number(answer, 0)
        ):
            refusal_ok = False
            refusal_misses.append("expected a refusal or zero-match answer")
        invented = [acc for acc in cited if acc not in evidence]
        if gold.get("must_not_invent_filing") and invented:
            refusal_ok = False
            refusal_misses.append(f"invented or unsupported accession: {invented}")
        forbidden = gold.get("must_not_claim")
        if forbidden and forbidden.lower() in answer.lower():
            refusal_ok = False
            refusal_misses.append(f"forbidden claim present: {forbidden}")
        refusal_checks = {"scored": True, "pass": refusal_ok, "misses": refusal_misses}
        misses.extend(refusal_misses)

    trap_misses: list[str] = []
    if req.get("must_keep_people_distinct") and re.search(r"same person", answer, re.I):
        trap_misses.append("answer merged distinct people")
    if (gold.get("must_use_transaction_dates_from_chunks") or req.get("must_use_transaction_dates_from_chunks")) and (
        "2026-06-30" in answer and "Su Lisa" in answer
    ):
        trap_misses.append("answer used session date with Su Lisa T")
    misses.extend(trap_misses)

    det_pass = route_ok and not misses
    return {
        "route_ok": route_ok,
        "sql": sql_checks,
        "citations": citation_checks,
        "refusal": refusal_checks,
        "trap_misses": trap_misses,
        "pass": det_pass,
        "misses": misses,
        "sql_fallback": bool(trace.get("sql_fallback")),
        "generator_called": bool(trace.get("generator_called")),
    }


def judge_payload(case: dict[str, Any], trace: dict[str, Any], det: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": case["id"],
        "slice": case["slice"],
        "question": case["question"],
        "gold": case.get("gold") or {},
        "answer_requirements": case.get("answer_requirements") or {},
        "route": trace.get("route"),
        "filters": trace.get("filters"),
        "sql_summary": trace.get("sql_summary"),
        "sql_rows": trace.get("sql_rows"),
        "chunks": [
            {
                "accession_number": ch.get("accession_number"),
                "ticker": ch.get("ticker"),
                "insider_name": ch.get("insider_name"),
                "transaction_code": ch.get("transaction_code"),
                "transaction_date": ch.get("transaction_date"),
                "text": ch.get("text"),
            }
            for ch in (trace.get("chunks") or [])
        ],
        "answer": trace.get("answer"),
        "deterministic": det,
        "sql_fallback": trace.get("sql_fallback"),
    }


def dimensions_for(case: dict[str, Any], trace: dict[str, Any]) -> list[str]:
    dims = ["faithfulness", "relevance"]
    if trace.get("route") == "sql":
        dims.append("sql_faithfulness")
    if (case.get("answer_requirements") or {}).get("citations_required") or cited_accessions(str(trace.get("answer") or "")):
        dims.append("citations")
    if (case.get("gold") or {}).get("must_refuse"):
        dims.append("refusal")
    return dims


def main() -> int:
    parser = argparse.ArgumentParser(description="Score saved Trial 4 traces")
    parser.add_argument("--judge", action="store_true", help="Call Claude after deterministic checks")
    parser.add_argument("--limit", type=int, default=0, help="Score only the first N traces")
    parser.add_argument("--resume", action="store_true", help="Keep already judged cases from scores.json")
    args = parser.parse_args()

    configure_judge_env()
    dataset = json.loads(CASES_PATH.read_text())
    cases = {case["id"]: case for case in dataset["cases"]}
    traces = load_jsonl(TRACES_PATH)
    if args.limit:
        traces = traces[: args.limit]

    if args.judge:
        ready, detail = judge_ready()
        if not ready:
            raise SystemExit(detail)

    prior = {}
    if args.resume and SCORES_PATH.exists():
        saved = json.loads(SCORES_PATH.read_text())
        for row in saved.get("cases") or []:
            if (row.get("judge") or {}).get("called"):
                prior[row["id"]] = row

    def write_scores(results: list[dict[str, Any]]) -> dict[str, Any]:
        det_passed = sum(1 for row in results if row["deterministic"]["pass"])
        payload = {
            "trial": "trial4",
            "created": datetime.now(timezone.utc).isoformat(),
            "dataset_id": dataset["dataset_id"],
            "dataset_version": dataset.get("version"),
            "traces": str(TRACES_PATH.relative_to(ROOT)),
            "generator_regenerated": False,
            "judge_called": bool(args.judge),
            "judge_dimensions": list(DIMENSIONS),
            "summary": {
                "n": len(results),
                "deterministic_passed": det_passed,
                "deterministic_accuracy": (det_passed / len(results)) if results else None,
            },
            "cases": results,
        }
        SCORES_PATH.write_text(json.dumps(payload, indent=2) + "\n")
        return payload

    results = []
    for record in traces:
        case_id = record["case"]["id"]
        case = cases[case_id]
        trace = record["trace"]
        if case_id in prior:
            results.append(prior[case_id])
            print(f"{case_id} resumed", flush=True)
            write_scores(results)
            continue
        det = deterministic_score(case, trace)
        item: dict[str, Any] = {
            "id": case_id,
            "slice": case["slice"],
            "question": case["question"],
            "deterministic": det,
            "judge": {"called": False},
        }
        if args.judge:
            judged = {}
            payload = judge_payload(case, trace, det)
            for dimension in dimensions_for(case, trace):
                judged[dimension] = judge_dimension(dimension, payload)
            item["judge"] = {"called": True, "dimensions": judged}
        results.append(item)
        write_scores(results)
        print(
            f"{case_id} det={det['pass']} fallback={det['sql_fallback']} judge={item['judge']['called']}",
            flush=True,
        )

    payload = write_scores(results)
    print(json.dumps(payload["summary"], indent=2))
    print(f"wrote {SCORES_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
