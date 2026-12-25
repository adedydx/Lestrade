# LangSmith V1 baseline

24 Dec 2026

This pass moved the locked V1 generation scorecard into LangSmith. It scored the same 40 delivered answers from Trial 4. It did not regenerate `llama3.2` answers and did not change retrieve, SQL, parser, prompts, or the index.

Dataset: `Lestrade-40-cases`
Gold source: `eval/trial2/cases.json` version `1.0.1`
Traces: `eval/trial4/traces.jsonl`
Runner: `eval/langsmith/score_v1.py`
Scores: `eval/langsmith/v1_scores.json`
Experiment: `v1.0.0-b90aabea`
Freeze: tag `v1.0.0`, commit `68c2161`, session `2026-06-30`, MiniLM 38,610, `llama3.2`
Judge: Claude `claude-sonnet-5-6`

LangSmith free-tier traces expire. This local scorecard is the durable copy.

## Why the answers were reused

Trial 4 locked the V1 delivered answers. Regenerating them would create a new sample, not a re-score of frozen V1. LangSmith replayed those saved traces, then applied the same deterministic checks and Claude prompts.

## Scores

Deterministic checks still passed **25/40**, matching Trial 4.

| Dimension | LangSmith | Trial 4 | Cases scored |
|-----------|----------:|--------:|-------------:|
| Faithfulness | 29 | 30 | 40 |
| Relevance | 33 | 33 | 40 |
| SQL faithfulness | 13 | 13 | 20 |
| Citations | 12 | 11 | 27 |
| Refusal | 6 | 6 | 6 |

Claude flipped 2 of 133 dimension labels on the same answers:

- `t2-28` faithfulness: Trial 4 pass, LangSmith fail. The lows-list answer named two example dates without saying the 96-row result was partial.
- `t2-35` citations: Trial 4 fail, LangSmith pass. Cited accessions matched the SQL rows. The false “on or after June 12” close remained a summary error.

Exact SQL checks still overrule the judge. Read relevance with the Trial 4 session-date caveat on `t2-11` and `t2-39`. Read `t2-22` as a retrieval miss.

## Run

```bash
.venv/bin/python eval/langsmith/score_v1.py
.venv/bin/python eval/langsmith/score_v1.py --judge
```

Keep `LANGSMITH_API_KEY` and the Claude key in `.env`. Do not put keys in this directory.

## Next

The LangSmith V1 baseline is locked. Keep `v1.0.0` frozen. LangChain agent work can start as a new baseline on the same 40-case dataset.
