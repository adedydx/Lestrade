#!/usr/bin/env python3
"""Upload the Trial 2 gold set to LangSmith as one example per case.

Does not change frozen V1. Reads eval/trial2/cases.json and writes dataset
Lestrade-40-cases. The local gold file remains the source of truth.
"""

from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CASES_PATH = ROOT / "eval" / "trial2" / "cases.json"
DEFAULT_DATASET = "Lestrade-40-cases"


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


def langsmith_api_key() -> str:
    key = (os.environ.get("LANGSMITH_API_KEY") or "").strip()
    if not key:
        raise SystemExit("LANGSMITH_API_KEY is not set")
    return key


def load_gold() -> dict[str, Any]:
    dataset = json.loads(CASES_PATH.read_text())
    cases = dataset.get("cases") or []
    if len(cases) != 40:
        raise SystemExit(f"expected 40 cases in {CASES_PATH}, found {len(cases)}")
    ids = [case.get("id") for case in cases]
    if len(set(ids)) != 40:
        raise SystemExit("case ids are not unique")
    return dataset


def example_from_case(case: dict[str, Any], by_id: dict[str, dict[str, Any]], dataset: dict[str, Any]) -> dict[str, Any]:
    inputs: dict[str, Any] = {
        "case_id": case["id"],
        "question": case["question"],
        "trading_date": case["trading_date"],
        "routing_mode": case.get("routing_mode") or "auto",
    }
    if case.get("ticker"):
        inputs["ticker"] = case["ticker"]
    if case.get("insider_name"):
        inputs["insider_name"] = case["insider_name"]
    if case.get("followup_of"):
        prior = by_id.get(case["followup_of"])
        if prior is None:
            raise SystemExit(f"{case['id']} followup_of {case['followup_of']} is missing")
        inputs["followup_of"] = case["followup_of"]
        inputs["prior_question"] = prior["question"]
        if case.get("pair_id"):
            inputs["pair_id"] = case["pair_id"]
        if case.get("turn") is not None:
            inputs["turn"] = case["turn"]

    outputs: dict[str, Any] = {
        "expected_route": case["expected_route"],
        "gold": case.get("gold") or {},
    }
    if case.get("answer_requirements"):
        outputs["answer_requirements"] = case["answer_requirements"]

    metadata: dict[str, Any] = {
        "case_id": case["id"],
        "slice": case["slice"],
        "source_dataset": dataset.get("dataset_id"),
        "source_version": dataset.get("version"),
        "freeze_tag": (dataset.get("freeze") or {}).get("git_tag"),
        "freeze_commit": (dataset.get("freeze") or {}).get("commit"),
    }
    for key in ("seed_from", "pair_id", "turn", "expected_v1_risk", "notes"):
        if case.get(key) is not None:
            metadata[key] = case[key]

    return {
        "inputs": inputs,
        "outputs": outputs,
        "metadata": metadata,
        "split": case["slice"],
    }


def build_examples(dataset: dict[str, Any]) -> list[dict[str, Any]]:
    cases = dataset["cases"]
    by_id = {case["id"]: case for case in cases}
    return [example_from_case(case, by_id, dataset) for case in cases]


def summarize(examples: list[dict[str, Any]]) -> None:
    slices = Counter(example["metadata"]["slice"] for example in examples)
    print(f"examples {len(examples)}")
    print("slices " + ", ".join(f"{name}={count}" for name, count in sorted(slices.items())))
    missing_question = [ex["metadata"]["case_id"] for ex in examples if not ex["inputs"].get("question")]
    missing_gold = [ex["metadata"]["case_id"] for ex in examples if "gold" not in ex["outputs"]]
    if missing_question or missing_gold:
        raise SystemExit(f"mapping incomplete question={missing_question} gold={missing_gold}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Upload Trial 2 gold cases to LangSmith")
    parser.add_argument("--dataset-name", default=DEFAULT_DATASET)
    parser.add_argument("--dry-run", action="store_true", help="Map cases locally and do not upload")
    parser.add_argument(
        "--replace",
        action="store_true",
        help="Delete an existing dataset with the same name, then upload 40 examples",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    configure_env()
    dataset = load_gold()
    examples = build_examples(dataset)
    summarize(examples)
    if args.dry_run:
        print("dry-run only; nothing uploaded")
        return 0

    from langsmith import Client

    client = Client(api_key=langsmith_api_key())
    if client.has_dataset(dataset_name=args.dataset_name):
        existing = client.read_dataset(dataset_name=args.dataset_name)
        if not args.replace:
            raise SystemExit(
                f"dataset {args.dataset_name} already exists with {existing.example_count} examples. "
                "Rerun with --replace to delete it and upload the 40 mapped cases."
            )
        print(f"replacing {args.dataset_name} ({existing.example_count} existing examples)")
        client.delete_dataset(dataset_name=args.dataset_name)

    freeze = dataset.get("freeze") or {}
    created = client.create_dataset(
        dataset_name=args.dataset_name,
        description=(
            "Lestrade V1 Trial 2 gold set. 40 route-aware cases from eval/trial2/cases.json "
            f"version {dataset.get('version')}. Freeze {freeze.get('git_tag')} / {freeze.get('commit')}."
        ),
        metadata={
            "source_dataset": dataset.get("dataset_id"),
            "source_version": dataset.get("version"),
            "freeze_tag": freeze.get("git_tag"),
            "freeze_commit": freeze.get("commit"),
            "session": freeze.get("session"),
        },
    )
    client.create_examples(dataset_id=created.id, examples=examples)

    uploaded = list(client.list_examples(dataset_id=created.id))
    ids = sorted((ex.metadata or {}).get("case_id") for ex in uploaded)
    empty = [
        (ex.metadata or {}).get("case_id")
        for ex in uploaded
        if not (ex.inputs or {}).get("question") or "gold" not in (ex.outputs or {})
    ]
    print(f"uploaded {len(uploaded)} examples to {args.dataset_name}")
    print("case_ids " + ", ".join(str(case_id) for case_id in ids))
    if len(uploaded) != 40 or empty:
        raise SystemExit(f"upload verification failed count={len(uploaded)} empty={empty}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
