# Trial 4 judge scaffold

Claude is the planned judge. Frozen V1 still answers with `llama3.2`.

This scaffold scores the saved traces in `eval/trial4/traces.jsonl`. It does not regenerate answers and does not change retrieve, SQL, parser, prompts, or the index.

## Branch

Stay on `feature-eval-v01`. A new branch is not required for this scaffold.

## Local settings

Keep secrets in `.env`. Do not put keys in this directory.

```bash
ANTHROPIC_API_KEY=...
LESTRADE_JUDGE_MODEL=claude-sonnet-5-6
```

`LESTRADE_JUDGE_API_KEY` is also accepted. The judge model must not be `llama3.2`.

## Run deterministic checks

These checks do not call Claude. Exact SQL facts overrule a later judge. The first deterministic pass scored 25/40.

```bash
PYTHONPATH=eval/trial4 .venv/bin/python eval/trial4/score.py
```

## Run the Claude judge

```bash
PYTHONPATH=eval/trial4 .venv/bin/python eval/trial4/score.py --judge
```

If a run stops mid-set, keep the saved cases and continue:

```bash
PYTHONPATH=eval/trial4 .venv/bin/python eval/trial4/score.py --judge --resume
```

Each dimension has its own prompt in `eval/trial4/prompts/`:

- faithfulness
- SQL faithfulness
- relevance
- citations
- refusal

The first Claude scores are in `eval/trial4/scores.json`. The short calibration is in `eval/trial4/CALIBRATION.md`. The V1 generation scorecard is locked with those notes.
