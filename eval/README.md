# Lestrade eval

Public eval artifacts for frozen Lestrade V1. The learning syllabus stays local and is not part of this tree.

Score the frozen snapshot unless a new baseline is created on purpose:

- Git tag `v1.0.0`
- Commit `68c2161`
- MiniLM Chroma collection `lestrade_txn_minilm`, 38,610 chunks
- Ollama `llama3.2`
- Demo session `2026-06-30`
- Query entry point: `answer_question()`

Eval work may add traces, gold cases, judges, and harness code. Do not change retrieve, SQL, parser, prompts, MiniLM, or the frozen index while scoring V1.

## Layout

- `eval/trial1/` — first baseline traces, cases, runner, and hand scorecard
- `eval/trial2/` — 40-case route-aware gold set
- `eval/trial3/` — component scorecard for router, SQL, and retrieval
- `eval/trial4/` — delivered-answer traces for the 40 gold cases; judge scoring comes next
- later trials will add the calibrated judge and regression loop

## Run the Trial 1 tracer

The runner observes frozen `answer_question()`. It does not change V1.

```bash
PYTHONPATH=src .venv/bin/python eval/trial1/trace.py
```

It uses the same local environment as the app: database URL, Chroma path, and Ollama settings. Keep secrets in `.env`. Do not put credentials in this directory.

## Run the Trial 3 component eval

The runner observes frozen router, SQL, and retrieval. It does not call the generator and does not change V1.

```bash
PYTHONPATH=src .venv/bin/python eval/trial3/run.py
```

## Run the Trial 4 tracer

The runner observes frozen `answer_question()` on the Trial 2 gold set. It does not call a judge and does not change V1.

```bash
PYTHONPATH=src .venv/bin/python eval/trial4/trace.py
```

If a run stops mid-set, rerun the same command. Already saved traces are kept.

## What these reports cover

Public eval notes discuss slices, gold labels, traces, scores, and V1 trade-offs. They do not include credentials or environment-specific connection details.
