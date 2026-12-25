# Trial 3 — component scorecard for frozen V1

22 Dec 2026

This trial measures router, SQL, and retrieval before the generator writes an answer. It does not call `llama3.2`.

Dataset: `eval/trial2/cases.json` version `1.0.1`
Runner: `eval/trial3/run.py`
Scores: `eval/trial3/scores.json`
Freeze: tag `v1.0.0`, commit `68c2161`, session `2026-06-30`, MiniLM 38,610, `llama3.2`

Frozen retrieve, SQL, parser, prompts, and index were left unchanged.

## Decisions made before scoring

### Score components, not prose

Trial 1 already showed that a fluent answer can hide a router, SQL, or retrieval miss. Trial 3 pins each layer:

- Router: `auto` route on every case that is not pinned
- SQL: `routing_mode="sql"` and exact Postgres checks
- Retrieval: `routing_mode="rag"` and filter / accession checks

Generation, citations in the written answer, and SQL fallback stay for Trial 4.

### Keep the first frozen pass on current retrieval settings

This pass scores MiniLM as frozen: k=6, current filters, current index. No Voyage comparison and no chunk-size experiment until this baseline exists.

### Use deterministic checks instead of Ragas

Trial 2 gold is filter- and accession-based. Exact MiniLM chunk IDs are not the pass rule. This runner scores:

- route accuracy
- SQL filters, counts, totals, buy/sell, top rows, and `top N` limits
- retrieval filter precision
- empty retrieval on refusal cases
- accession recall@k and MRR only when gold names a required filing

Ragas context precision and recall were left out of this first frozen scorecard. They can be added later as supporting metrics. They are not the Lestrade contract.

### Gold still has to match V1 semantics

The first SQL pass failed four sale-count cases. Frozen SQL had returned the right top sale rows. Trial 2 gold had counted a few session sales twice, because the collection query joined `universe_snapshot` and some filings match two session rows that share a CIK. V1 SQL uses `EXISTS` and counts each transaction once.

Corrected counts are in Trial 2 gold version `1.0.1`:

- Open-market sales over `$100k`: 344 rows, `$592,891,224.18`
- All open-market sales: 2,702 rows

The top-5 questions also asked for `limit: 5`. V1 parsed that limit and returned 5 rows. The first runner compared gold to `active_summary()`, which omits `limit`, so those cases looked like misses. The re-score reads `limit` from the filter object.

## Scorecard

| Component | Cases scored | Passed | Accuracy |
|-----------|-------------:|-------:|---------:|
| Router, all `auto` cases | 37 | 37 | 37/37 |
| Router slice | 6 | 6 | 6/6 |
| SQL path, pinned SQL | 20 | 20 | 20/20 |
| Retrieval, pinned RAG | 20 | 17 | 17/20 |

Pinned routing is 3 cases: `t2-12`, `t2-30`, `t2-32`. Those cases were not scored on the auto router.

SQL 20 includes the SQL slice, router SQL cases, the empty AMD `$1M` buy case, and SQL follow-ups. Retrieval 20 includes the RAG slice, the router RAG case, RAG refusals, and the RAG follow-up pair.

## What passed

### Router

Every `auto` case chose the expected route. The router slice also matched the expected cue: ranking, date range, exhaustive listing, universe membership, and narrative retrieval.

### SQL

Pinned SQL matched V1 gold on filters, counts, totals, buy/sell, and gold top rows.

Examples:

- Top 5 buys over `$100k`: 41 rows, `$44,382,538.12`, KNOP / Seglem Trygve / `$25,000,000` / `0001104659-26-074731` first, 5 rows returned
- Top 5 sales over `$100k`: 344 rows, `$592,891,224.18`, CNXC then ELVN first, 5 rows returned
- AMD transactions: 308
- Highs-list buys over `$100k`: 32
- June buys with V1 date semantics: 141
- CFO buys: 5
- Follow-up `only PAR`: P + `$100k` + session kept, ticker PAR added, 10 matching rows
- Follow-up `only ROIV`: S + `$100k` + session kept, ticker ROIV added, 16 matching rows
- AMD buys over `$1M`: 0 rows

SQL is the strong component on this gold set.

### Retrieval that stayed inside the asked filters

When V1 parsed ticker, title, person, or buy/sell into filters, retrieved chunks stayed inside those filters.

- CEO purchases: 6 CEO purchase chunks, filter precision 1.00. Missing the largest CEO buys is not a miss for that wording.
- Nora with sidebar `insider_name=Nora`: KR and AMD Nora chunks only
- AMD, OXY, KR, and PEB ticker questions: ticker-only chunks
- OXY CEO buy: `0001628280-26-045313`, recall@k 1.00, MRR 1.00
- Follow-up `only OXY`: ticker OXY added, same OXY CEO accession
- Empty refusals with a parsed ticker or sidebar person: ZZZZ, ACRE, Nobody McNobodyface, Nobody at AMD all returned 0 chunks

## Retrieval misses

These three fails were already listed as V1 risks in Trial 2.

| Case | Question | What retrieval did | Why it failed |
|------|----------|--------------------|---------------|
| `t2-14` | What did Seglem Trygve report? | 6 chunks from TNK, T, and GAMB. Recall@k 0.00 for `0001104659-26-074731` | V1 does not parse a free-text person name into `insider_name` |
| `t2-22` | Purchases by 10% owners | 0 chunks | Parser sets `insider_title` to `10%`. Session titles are stored as `ten percent owner` |
| `t2-34` | What did BORTZ JON E buy at AMD? | 1 AMD purchase chunk, GUIDO PHILIP, `0000002488-25-000082` | Person name in the question is not a filter, so retrieval returned another AMD buy instead of empty evidence |

`t2-34` is a retrieval miss for a refusal case. Empty retrieval never happened, so the later generator would have been given the wrong evidence.

`t2-22` is a title-normalization miss. The question asks for ten-percent-owner purchases. Retrieval returned nothing because the parsed title string does not match the stored titles.

`t2-14` is a lookup miss. The KNOP filing exists. Similarity search without a person filter did not return it in the top 6.

## What this scorecard does not measure

- It does not score `llama3.2` answers, citations in prose, or SQL fallback.
- It does not treat Nora identity merge or AMD session-date wording as retrieval fails. Those are generation traps for Trial 4.
- It does not require a complete list of CEO buys, director buys, or ten-percent-owner buys.
- It does not change retrieve, SQL, parser, prompts, MiniLM, or the index.

## Next

Trial 4: generation evals. Score faithfulness, answer relevance, citation correctness, and refusal quality on the delivered answer. Keep SQL numeric checks above a judge. Use Claude, not `llama3.2`. Lock that V1 generation scorecard before LangSmith or LangChain work.
