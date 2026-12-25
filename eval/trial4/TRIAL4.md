# Trial 4 — generation scorecard

23 Dec 2026

This pass scored the saved delivered answers for the 40 Trial 2 cases. It did not regenerate V1 answers.

Traces: `eval/trial4/traces.jsonl`
Runner: `eval/trial4/trace.py`
Scorer: `eval/trial4/score.py`
Scores: `eval/trial4/scores.json`
Gold: `eval/trial2/cases.json` version `1.0.1`
Freeze: tag `v1.0.0`, commit `68c2161`, session `2026-06-30`, MiniLM 38,610, `llama3.2`
Judge: Claude `claude-sonnet-5-6`

The tracer called frozen `answer_question()` with the same session date, session tickers, and follow-up history the UI uses. Retrieve, SQL, parser, prompts, and the index were left unchanged.

Exact SQL and citation checks stay above the judge. A short human calibration is in `eval/trial4/CALIBRATION.md`. The V1 generation scorecard is locked with those notes.

## Collection facts

- 40 of 40 cases traced
- Auto and pinned routes matched the Trial 2 expected route on all 40
- SQL fallback delivered the answer on 9 cases: `t2-02`, `t2-03`, `t2-04`, `t2-08`, `t2-09`, `t2-10`, `t2-23`, `t2-24`, `t2-37`
- Generator was skipped on 6 empty cases: `t2-22`, `t2-29`, `t2-30`, `t2-31`, `t2-32`, `t2-33`
- First trace run stopped at `t2-25` after an Ollama timeout. The resume kept the first 24 traces and continued from `t2-25`

## Deterministic score

**25/40** cases passed the exact checks.

These checks cover route, SQL gold counts and totals where present, required accessions, refusal flags, and a few known traps. A fluent answer can still fail if it omits a required citation or states the wrong count.

## Claude judge

Claude scored each applicable dimension separately. A case can pass some dimensions and fail others.

| Dimension | Passed | Cases scored |
|-----------|-------:|-------------:|
| Faithfulness | 30 | 40 |
| Relevance | 33 | 40 |
| SQL faithfulness | 13 | 20 |
| Citations | 11 | 27 |
| Refusal | 6 | 6 |

All 6 refusal-slice cases passed the refusal judge, including `t2-34`. That case refused to claim a BORTZ AMD buy after retrieval returned another AMD purchase.

SQL fallback rescued several count questions. Those delivered fallback answers mostly passed the judge: `t2-02`, `t2-03`, `t2-04`, `t2-08`, `t2-09`, `t2-23`, `t2-24`, `t2-37`. `t2-10` passed the deterministic checks, then failed relevance because the share-count ranking was not visible in the delivered prose.

## What the scores caught

Citation misses are common. Many otherwise usable answers cite no accession.

Generation still mixes or invents details even when SQL or retrieval returned usable evidence:

- `t2-01` listed the right top-5 buys and cited no accession
- `t2-05` named only the top `$1M` purchase and dropped the next two rows
- `t2-06` answered with 18 distinct AMD insiders instead of 308 transactions
- `t2-07` said 2 highs-list buys over `$100k`; SQL matched 32
- `t2-12` attributed Denzel Nora AMD trades to Aufreiter Nora A
- `t2-13` dated Su Lisa T's 6,383-share disposition as `2026-06-30`
- `t2-25` asked for all AMD transactions and then misstated gifts, sales, totals, and which insider made which trade
- `t2-22` retrieved nothing because `10%` does not match stored `ten percent owner` titles. The delivered refusal invented nothing. The case still fails as a title-filter / retrieval miss.

Nine cases passed every deterministic check and still failed at least one judge dimension: `t2-10`, `t2-19`, `t2-22`, `t2-25`, `t2-26`, `t2-27`, `t2-28`, `t2-35`, `t2-39`. That is why generation needs its own score.

## Calibration notes

Human labels matched Claude on 52/55 sampled dimension labels. Two relevance fails, `t2-11` and `t2-39`, treated older trade dates as session-filter misses. Session membership is ticker-in-universe, so those fails should not be read as V1 generation misses. See `eval/trial4/CALIBRATION.md`.

## Next

The V1 generation scorecard is locked. The same 40 cases and these saved answers were re-scored in LangSmith. See `eval/langsmith/LANGSMITH.md`. Keep `v1.0.0` frozen. LangChain agent work is the next baseline.
