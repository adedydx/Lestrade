# Trial 4 — generation traces

22 Dec 2026

This pass collected delivered answers for the 40 Trial 2 cases. It does not score them yet. The judge is deferred.

Traces: `eval/trial4/traces.jsonl`
Runner: `eval/trial4/trace.py`
Gold: `eval/trial2/cases.json` version `1.0.1`
Freeze: tag `v1.0.0`, commit `68c2161`, session `2026-06-30`, MiniLM 38,610, `llama3.2`

The tracer called frozen `answer_question()` with the same session date, session tickers, and follow-up history the UI uses. Retrieve, SQL, parser, prompts, and the index were left unchanged. No judge was called.

## What was saved

Each trace records route, filters, SQL rows or retrieved chunks, accessions, the delivered answer, latency, whether SQL fallback fired, and whether the generator ran.

Follow-up turns kept the prior filters and prior answer. `only PAR`, `only ROIV`, and `only OXY` merged as expected.

## Collection facts

- 40 of 40 cases traced
- Auto and pinned routes matched the Trial 2 expected route on all 40
- SQL fallback delivered the answer on 9 cases: `t2-02`, `t2-03`, `t2-04`, `t2-08`, `t2-09`, `t2-10`, `t2-23`, `t2-24`, `t2-37`
- Generator was skipped on 6 empty cases: `t2-22`, `t2-29`, `t2-30`, `t2-31`, `t2-32`, `t2-33`
- First run stopped at `t2-25` after an Ollama timeout. The resume kept the first 24 traces and continued from `t2-25`

These are collection notes, not a generation scorecard.

## What later scoring still has to judge

The traces already show why generation needs its own score:

- `t2-01` listed the right top-5 buys and no accession numbers
- `t2-06` answered with 18 distinct AMD insiders instead of 308 transactions
- `t2-07` said 2 highs-list buys over `$100k`; SQL matched 32
- `t2-12` narrated Nora as Aufreiter Nora A and included an AMD sale from the retrieved set
- `t2-13` dated Su Lisa T's 6,383-share disposition as `2026-06-30`
- `t2-34` refused to claim a BORTZ AMD buy, after retrieval returned another AMD purchase

SQL fallback rescued some count questions. The delivered answer and the raw generator still need separate records when scoring starts.

## Next

Add a judge that is not `llama3.2`. Score the saved traces. Do not regenerate these answers unless a new baseline is created on purpose.
