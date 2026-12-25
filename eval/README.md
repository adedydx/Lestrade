# Lestrade eval

Public eval artifacts for frozen Lestrade V1.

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
- `eval/trial4/` — delivered-answer traces, deterministic checks, Claude generation scores, and the short calibration note
- `eval/langsmith/` — LangSmith dataset upload and the frozen V1 re-score

The V1 generation scorecard is locked. The LangSmith V1 baseline is also locked on the same 40 cases and the same Trial 4 answers. LangChain agent work starts next as a new baseline.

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

## Score the Trial 4 traces

Deterministic checks do not call Claude:

```bash
PYTHONPATH=eval/trial4 .venv/bin/python eval/trial4/score.py
```

Claude judge, after a local Anthropic key is set:

```bash
PYTHONPATH=eval/trial4 .venv/bin/python eval/trial4/score.py --judge
```

The scorer reads saved traces. It does not regenerate V1 answers. See `eval/trial4/JUDGE.md`.

The V1 generation scorecard is locked. The LangSmith re-score is recorded in `eval/langsmith/LANGSMITH.md`. Next: a LangChain agent on the same dataset.

## Upload the 40-case gold set to LangSmith

The uploader reads `eval/trial2/cases.json` and writes one LangSmith example per case. Inputs are the case id, question, and session/sidebar filters. Outputs keep the expected route and nested gold labels. Follow-up turn-2 cases also keep the prior question.

```bash
.venv/bin/python eval/langsmith/upload_dataset.py --dry-run
.venv/bin/python eval/langsmith/upload_dataset.py --replace
```

`--replace` deletes an existing `Lestrade-40-cases` dataset and recreates it from the local gold file. Keep `LANGSMITH_API_KEY` in `.env`. Do not put the key in this directory.

## Re-score frozen V1 in LangSmith

This pass scores the locked Trial 4 answers. It does not regenerate V1.

```bash
.venv/bin/python eval/langsmith/score_v1.py
.venv/bin/python eval/langsmith/score_v1.py --judge
```

See `eval/langsmith/LANGSMITH.md`.

## What these reports cover

Public eval notes discuss slices, gold labels, traces, scores, and V1 trade-offs. They do not include credentials or environment-specific connection details.
