# Trial 4 judge calibration

23 Dec 2026

This is a short human check of the first Claude scores. It does not regenerate V1 answers and does not change retrieve, SQL, parser, prompts, or the index.

Scores checked: `eval/trial4/scores.json`
Judge: Claude `claude-sonnet-5-6`
Sample: 16 cases, 55 dimension labels

The sample includes SQL fallback passes, count misses, RAG identity and date traps, the `10%` owner miss, refusals, and follow-ups.

## Agreement

Human labels matched Claude on **52/55** dimension labels.

Claude was useful on the organic V1 failures:

- missing citations
- wrong counts in prose
- Nora identity merge
- session date used as a trade date
- gift reported as a sale
- SQL fallback that hid a share-count ranking

Exact SQL checks still overrule the judge when Postgres already knows the number.

## Disagreements

| Case | Dimension | Claude | Human | Why |
|------|-----------|--------|-------|-----|
| `t2-11` | relevance | fail | pass | Session `2026-06-30` is universe membership. Trade dates before that day can still be valid. The faithfulness fail for two vs three MMS purchases stands. |
| `t2-39` | relevance | fail | pass | Same session-date mistake on the CEO-purchase follow-up. |
| `t2-22` | citations | fail | pass on generation | Retrieval returned no chunks, so there was no retrieved filing to cite. The case still fails as a title-filter / retrieval miss. |

`t2-22` stays a V1 miss. The delivered empty-result message invented nothing, so faithfulness can pass. The system still failed the question: `10% owners` became filter `10%`, stored titles say `ten percent owner`, and retrieval returned 0 chunks.

## What did not change

- First Claude scores in `scores.json` stay as recorded.
- Judge prompts were not rewritten in this pass.
- `t2-22` is not patched in frozen V1.

## Locked V1 generation scorecard

The V1 generation scorecard is locked with these calibration notes.

Headline numbers remain:

- Deterministic checks: 25/40
- Faithfulness: 30/40
- Relevance: 33/40
- SQL faithfulness: 13/20
- Citations: 11/27
- Refusal: 6/6

Read relevance with the session-date caveat on `t2-11` and `t2-39`. Read `t2-22` as a retrieval miss, not as a successful refusal.

## Next

Keep `v1.0.0` frozen. The same 40 cases and saved answers were re-scored in LangSmith. See `eval/langsmith/LANGSMITH.md`. LangChain agent work is the next baseline.
