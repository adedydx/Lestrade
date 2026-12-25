#!/usr/bin/env python3
"""Re-score frozen V1 in LangSmith from the locked Trial 4 traces.

Does not regenerate llama3.2 answers and does not change retrieve, SQL,
parser, prompts, or the index. Exact SQL checks still overrule the judge.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
TRIAL4 = ROOT / "eval" / "trial4"
if str(TRIAL4) not in sys.path:
    sys.path.insert(0, str(TRIAL4))

from claude_judge import DIMENSIONS, configure_judge_env, judge_dimension, judge_ready
from score import deterministic_score, dimensions_for, judge_payload

TRACES_PATH = TRIAL4 / "traces.jsonl"
CASES_PATH = ROOT / "eval" / "trial2" / "cases.json"
OUT_DIR = Path(__file__).resolve().parent
SCORES_PATH = OUT_DIR / "v1_scores.json"
DEFAULT_DATASET = "Lestrade-40-cases"
EXPERIMENT_PREFIX = "v1.0.0"


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def configure_env() -> None:
    load_dotenv(ROOT / ".env")
    configure_judge_env()
    os.environ.setdefault("LANGSMITH_TRACING", "true")
    os.environ.setdefault("LANGSMITH_PROJECT", "lestrade-v1-eval")


def langsmith_api_key() -> str:
    key = (os.environ.get("LANGSMITH_API_KEY") or "").strip()
    if not key:
        raise SystemExit("LANGSMITH_API_KEY is not set")
    return key


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line in path.read_text().splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def load_traces() -> dict[str, dict[str, Any]]:
    traces = {}
    for record in load_jsonl(TRACES_PATH):
        traces[record["case"]["id"]] = record["trace"]
    if len(traces) != 40:
        raise SystemExit(f"expected 40 locked traces, found {len(traces)}")
    return traces


def load_cases() -> dict[str, dict[str, Any]]:
    dataset = json.loads(CASES_PATH.read_text())
    return {case["id"]: case for case in dataset["cases"]}


def case_from_example(example: Any, cases: dict[str, dict[str, Any]]) -> dict[str, Any]:
    metadata = example.metadata or {}
    inputs = example.inputs or {}
    case_id = metadata.get("case_id") or inputs.get("case_id")
    if case_id not in cases:
        raise SystemExit(f"LangSmith example is missing a known case_id: {case_id}")
    return cases[case_id]


def make_target(traces: dict[str, dict[str, Any]]):
    def frozen_v1(inputs: dict[str, Any]) -> dict[str, Any]:
        case_id = inputs.get("case_id")
        trace = traces.get(case_id)
        if trace is None:
            raise SystemExit(f"no locked Trial 4 trace for {case_id}")
        return {
            "case_id": case_id,
            "answer": trace.get("answer"),
            "route": trace.get("route"),
            "route_reason": trace.get("route_reason"),
            "filters": trace.get("filters"),
            "accessions": trace.get("accessions"),
            "sql_summary": trace.get("sql_summary"),
            "sql_rows": trace.get("sql_rows"),
            "chunks": trace.get("chunks"),
            "sql_fallback": trace.get("sql_fallback"),
            "sql_empty": trace.get("sql_empty"),
            "rag_empty_refusal": trace.get("rag_empty_refusal"),
            "generator_called": trace.get("generator_called"),
            "latency_ms": trace.get("latency_ms"),
            "source": "eval/trial4/traces.jsonl",
            "generator_regenerated": False,
        }

    return frozen_v1


def make_deterministic_evaluator(cases: dict[str, dict[str, Any]]):
    def deterministic(run: Any, example: Any) -> dict[str, Any]:
        case = case_from_example(example, cases)
        det = deterministic_score(case, run.outputs or {})
        comment = "; ".join(det.get("misses") or []) or "passed exact checks"
        return {
            "key": "deterministic",
            "score": 1 if det.get("pass") else 0,
            "comment": comment,
            "metadata": det,
        }

    return deterministic


def make_judge_evaluator(dimension: str, cases: dict[str, dict[str, Any]]):
    def judge(run: Any, example: Any) -> dict[str, Any]:
        case = case_from_example(example, cases)
        trace = run.outputs or {}
        applicable = dimensions_for(case, trace)
        if dimension not in applicable:
            return {
                "key": dimension,
                "score": None,
                "comment": "not scored for this case",
            }
        det = deterministic_score(case, trace)
        result = judge_dimension(dimension, judge_payload(case, trace, det))
        return {
            "key": dimension,
            "score": 1 if result.get("pass") else 0,
            "comment": result.get("reason") or "",
            "metadata": result,
        }

    judge.__name__ = dimension
    return judge


def summarize_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    det_passed = sum(1 for row in rows if row["deterministic"]["pass"])
    judge_summary: dict[str, dict[str, int]] = {}
    for dimension in DIMENSIONS:
        scored = 0
        passed = 0
        for row in rows:
            item = ((row.get("judge") or {}).get("dimensions") or {}).get(dimension)
            if not item:
                continue
            scored += 1
            if item.get("pass"):
                passed += 1
        if scored:
            judge_summary[dimension] = {"passed": passed, "scored": scored}
    return {
        "n": n,
        "deterministic_passed": det_passed,
        "deterministic_accuracy": (det_passed / n) if n else None,
        "judge": judge_summary,
    }


def write_scores(payload: dict[str, Any]) -> None:
    SCORES_PATH.write_text(json.dumps(payload, indent=2) + "\n")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Re-score frozen V1 in LangSmith")
    parser.add_argument("--dataset-name", default=DEFAULT_DATASET)
    parser.add_argument("--judge", action="store_true", help="Call Claude after deterministic checks")
    parser.add_argument("--limit", type=int, default=0, help="Score only the first N examples")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    configure_env()
    if args.judge:
        ready, detail = judge_ready()
        if not ready:
            raise SystemExit(detail)

    from langsmith import Client, evaluate

    client = Client(api_key=langsmith_api_key())
    traces = load_traces()
    cases = load_cases()
    examples = list(client.list_examples(dataset_name=args.dataset_name))
    examples.sort(key=lambda ex: str((ex.metadata or {}).get("case_id") or (ex.inputs or {}).get("case_id") or ""))
    if any(not ((ex.inputs or {}).get("case_id") or (ex.metadata or {}).get("case_id")) for ex in examples):
        raise SystemExit("dataset examples are missing case_id; re-upload with eval/langsmith/upload_dataset.py --replace")
    if args.limit:
        examples = examples[: args.limit]
    if not examples:
        raise SystemExit(f"dataset {args.dataset_name} has no examples")

    evaluators = [make_deterministic_evaluator(cases)]
    if args.judge:
        evaluators.extend(make_judge_evaluator(dimension, cases) for dimension in DIMENSIONS)

    print(f"scoring {len(examples)} frozen V1 traces in LangSmith", flush=True)
    results = evaluate(
        make_target(traces),
        data=examples,
        evaluators=evaluators,
        client=client,
        experiment_prefix=EXPERIMENT_PREFIX,
        description=(
            "Frozen Lestrade V1 re-score on Lestrade-40-cases. "
            "Answers come from eval/trial4/traces.jsonl. Generator was not regenerated."
        ),
        metadata={
            "baseline": "v1.0.0",
            "commit": "68c2161",
            "generator_regenerated": False,
            "judge": "claude-sonnet-5-6" if args.judge else None,
            "source_traces": "eval/trial4/traces.jsonl",
        },
        max_concurrency=1,
    )

    rows: list[dict[str, Any]] = []
    payload = {
        "trial": "langsmith-v1",
        "created": datetime.now(timezone.utc).isoformat(),
        "dataset_name": args.dataset_name,
        "experiment_name": results.experiment_name,
        "experiment_id": str(results.experiment_id),
        "experiment_url": results.url,
        "traces": "eval/trial4/traces.jsonl",
        "generator_regenerated": False,
        "judge_called": bool(args.judge),
        "judge_dimensions": list(DIMENSIONS),
        "summary": {},
        "cases": rows,
    }

    for row in results:
        example = row["example"]
        run = row["run"]
        case = case_from_example(example, cases)
        evals = {
            item.key: item
            for item in (row["evaluation_results"].get("results") or [])
        }
        det_eval = evals.get("deterministic")
        det_meta = (det_eval.metadata if det_eval is not None else None) or deterministic_score(case, run.outputs or {})
        item: dict[str, Any] = {
            "id": case["id"],
            "slice": case["slice"],
            "question": case["question"],
            "deterministic": det_meta,
            "judge": {"called": False},
        }
        if args.judge:
            judged = {}
            for dimension in DIMENSIONS:
                ev = evals.get(dimension)
                if ev is None or ev.score is None:
                    continue
                meta = ev.metadata or {}
                judged[dimension] = {
                    "pass": bool(ev.score),
                    "reason": ev.comment or meta.get("reason") or "",
                    "dimension": dimension,
                    "model": meta.get("model"),
                    "prompt_version": meta.get("prompt_version"),
                }
            item["judge"] = {"called": True, "dimensions": judged}
        rows.append(item)
        payload["summary"] = summarize_rows(rows)
        write_scores(payload)
        print(
            f"{case['id']} det={item['deterministic']['pass']} judge={item['judge']['called']}",
            flush=True,
        )

    payload["summary"] = summarize_rows(rows)
    write_scores(payload)
    print(json.dumps(payload["summary"], indent=2))
    if payload.get("experiment_url"):
        print(payload["experiment_url"])
    print(f"wrote {SCORES_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
