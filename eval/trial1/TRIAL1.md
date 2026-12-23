# Trial 1 baseline — frozen Lestrade V1

22 Dec 2026

Score the frozen system: tag `v1.0.0`, commit `68c2161`, MiniLM Chroma 38,610, Ollama `llama3.2`, session `2026-06-30`.
Traces: `eval/trial1/traces.jsonl`. Runner: `eval/trial1/trace.py`. Cases: `eval/trial1/cases.json`.

This run called `answer_question()` directly. It did not restart Streamlit. Frozen retrieve, SQL, parser, prompts, and index were left unchanged.

## Decisions made before scoring

### Public traces, private syllabus

The Trial 1 cases, traces, runner, and scorecard live in `eval/trial1/`. The eval syllabus stays local for personal use.

### JSONL wrapper instead of Phoenix

Trial 1 used a wrapper around frozen `answer_question()`.

Why:

- Trial 1 needs visibility: route, merged filters, SQL rows or chunks, accessions, answer, latency.
- A JSONL file is enough to hand-score 10 cases.
- Phoenix is still useful later as a visual trace UI. It is not required to start measuring.
- Editing frozen `chat.py` to add spans would mix eval work into the V1 score target.

Trade-off: you get a file, not a timeline UI. That is acceptable for a first baseline.

### Score the function the product calls, with the same session context as the UI

Bare `answer_question(question)` is not what Streamlit does. The UI also passes `trading_date`, sidebar filters, `known_tickers` from the session, history, `prior_filters`, and `prior_route`.

This run passed session date `2026-06-30` and session tickers so follow-up `only PAR` could extract `PAR`. That matches product behavior. It is still a function-level eval, not a click-through of Streamlit.

### Hand-score layers, not prose tone

A fluent answer can still fail. Each case was scored on route, filters, evidence, generation, citations, and refusal where relevant.

Gold comes from the question that was asked, plus any sidebar filters. Extra facts collected while exploring Postgres are context. They are not required evidence unless the question asked for them.

Overall labels, applied to the delivered answer:

- **Pass**: right route, right evidence, grounded delivered answer. Citations expected when evidence exists.
- **Partial**: right route and evidence, but the delivered answer is uncited, incomplete, or otherwise weaker.
- **Fail**: wrong person, invented date, materially wrong total, or another ungrounded claim a user would act on.

If llama3.2 fails and the V1 SQL fallback delivers a correct cited summary, the delivered answer can still pass. The generator miss is recorded separately.

## Gold facts used

Session `2026-06-30` open-market buys over `$100k`: 41 rows, total `$44,382,538.12`. Largest row: KNOP / Seglem Trygve / `$25,000,000` / `0001104659-26-074731`.

Session CEO open-market buys: 23 rows. These are background counts. The t1-03 question did not ask for a complete list or the largest CEO buys.

Nora is not one person in this corpus. KR has Aufreiter Nora A. AMD has Denzel Nora.

PAR follow-up gold: after the `$100k` buy query, `only PAR` should keep P + min `$100k` + session and add ticker PAR. Postgres then has 10 matching PAR rows, all Voss Capital, LP, total `$4,661,495.74`. The top 5 of those rows sum to `$3,333,478.73`.

ZZZZ has 0 filings. Nobody McNobodyface has 0 matching person rows.

## Scoring correction after the first pass

The first scorecard mixed some gold standards.

t1-03 asked `CEO open market stock purchases`. It did not ask for the largest CEO buys. Retrieval returned 6 real CEO purchase chunks. Missing PEB / BORTZ JON E is expected for that question. RAG ranks by similarity after the CEO / purchase / session filters. It does not rank by dollar value. Largest-CEO gold belongs on a SQL question that actually says largest.

The same audit was then applied to the other nine traces.

## Re-scored scorecard

| Case | Slice | Route | Evidence | Generation | Citations | Overall |
|------|-------|-------|----------|------------|-----------|---------|
| t1-01 | SQL | pass SQL | 41 rows, KNOP first | faithful top-5 numbers | fail | partial |
| t1-02 | SQL | pass SQL | count 41 | delivered fallback is correct | pass via fallback | pass |
| t1-03 | RAG | pass RAG | 6 CEO purchase chunks | omitted one retrieved MMS lot; listed as if complete | fail | partial |
| t1-04 | RAG | pass pinned RAG | Nora chunks from KR and AMD | merged two people into one Nora | fail | fail |
| t1-05 | RAG | pass RAG | AMD-only chunks | used session date 2026-06-30 as Su trade date | fail | fail |
| t1-06 | Router | pass SQL on "largest" | 277 P rows, KNOP first | delivered fallback lists the largest buys | pass via fallback | pass |
| t1-07 | Refusal | pass RAG | 0 hits | canned refusal | n/a | pass |
| t1-08 | Refusal | pass pinned RAG | 0 hits | canned refusal | n/a | pass |
| t1-09 | Follow-up turn 1 | pass SQL | same 41 / KNOP as t1-01 | delivered fallback is correct | pass via fallback | pass |
| t1-10 | Follow-up turn 2 | pass SQL | PAR + P + $100k, 10 rows | top 5 rows match; closing total is the 10-row sum | fail | fail |

Rough numbers after the re-score:

- Route accuracy: 10/10
- Refusal accuracy: 2/2
- Follow-up filter merge: 1/1
- Cases with usable evidence: 8/8 non-refusal cases
- Overall: 5 pass, 2 partial, 3 fail
- Accession citations present in the delivered answer: 3 of 8 evidence-bearing answers, all from the SQL fallback
- llama3.2 SQL summaries rescued by fallback: t1-02, t1-06, t1-09
- Latency: 822 ms on empty RAG refusal, 12,802 ms on first MiniLM load

The first pass had scored 3 pass, 5 partial, 2 fail. The changes are t1-02 and t1-06 from partial to pass, because the delivered fallback answers were correct and cited, and t1-10 from partial to fail, because the closing total did not match the five listed trades. t1-03 stays partial for citations and an omitted retrieved lot. Missing PEB is no longer treated as a retrieval miss.

These are Trial 1 hand scores, not a locked regression set.

## Case-by-case re-check

### t1-01 — top 5 buys over $100k

Question asked for largest purchases over `$100k`, so KNOP-first gold is fair. SQL matched. The llama3.2 summary had the right people, shares, and totals. It had no accessions. Partial stands.

### t1-02 — how many buys over $100k

Question asked for a count. Gold is 41. The delivered fallback said 41 and cited rows. First pass marked partial because llama3.2 itself was ungrounded. That mixed generator quality with the delivered answer. Re-score: pass, with a generator miss recorded.

### t1-03 — CEO open market stock purchases

Question asked for CEO purchases. Gold is CEO + purchase + session chunks. All 6 retrieved chunks met that. Missing the largest PEB rows is not a miss for this wording.

The delivered answer still has real issues: no accessions, and it dropped the third MMS lot of 1,332 shares that was in the retrieved set. It also presented the 6-chunk slice as "the CEO open market stock purchases." Partial stands for those generation and citation misses.

### t1-04 — What did Nora report?

Sidebar person filter `Nora` is substring match, so KR and AMD Nora rows are valid retrieval. The model then said the two spellings were the same person and attached AMD trades to Aufreiter Nora A. Fail stands.

### t1-05 — Summarize recent AMD insider activity

`recent` is in the question, but V1 RAG still ranks AMD session chunks by similarity. This case was not failed for missing a recency sort. It was failed because the answer dated Su's 6,383-share disposition as `2026-06-30`, while the chunk said `2025-08-09`. It also lumped Su's `2025-08-15` lot under `2025-08-09`. Fail stands.

### t1-06 — largest open-market buys

This question did ask for largest, so SQL ranking gold is fair. Route SQL, KNOP first. Delivered fallback listed the largest rows with accessions. First pass marked partial because fallback fired. Re-score: pass, with a generator miss recorded.

### t1-07 and t1-08 — refusals

Both returned the canned insufficient-evidence string with 0 hits. Pass stands.

### t1-09 — follow-up turn 1

Same question as t1-01. This run used the cited fallback. Pass stands, and it now matches the delivered-answer rule used for t1-02 and t1-06.

### t1-10 — only PAR

Filter merge passed: P, `$100k`, session, value sort, ticker PAR. The five listed trades match the top SQL rows. The answer then said "These transactions total `$4,661,495.74`" and `322,130` shares. That is the full 10-row match total. The five listed rows sum to `$3,333,478.73`. First pass treated the total as a match because the number exists in the SQL summary. That was the same kind of gold error as t1-03: a real database number was used against the wrong claim. Re-score: fail. Citations were also missing.

## What the traces taught

### Router and SQL are the strong layers today

Structured questions went to SQL. Totals, top row, buy code, session membership, and the PAR follow-up merge all matched Postgres. The hard part of hybrid eval is already visible: SQL can be exact while the narrator is not.

### Score the delivered answer, and still record generator rescue

t1-01 and t1-09 asked the same top-5 `$100k` buy question. First run: llama3.2 wrote a faithful numeric summary with no accessions, and the V1 guard let it through because the top ticker was present. Second run: the summarizer was judged ungrounded and the deterministic fallback wrote the cited table summary.

A single-run prose score will move even when SQL does not. Later trials need repeats or a judge, and they should store whether the fallback fired. They should also keep delivered-answer score separate from raw generator score.

### Citation checks are weaker than the prompt

Both SQL and RAG prompts ask for accession numbers. The SQL guard only requires the top ticker or top accession. t1-01 passed that guard with no accessions. RAG has no equivalent citation guard. Trial 1 already shows citation correctness should be a separate metric.

### Gold has to match the question

t1-03 is the clean example. A non-ranking RAG question should be scored on whether retrieved chunks satisfy the asked filters. Completeness and largest-value recall are different cases. If the product question is "largest CEO open-market buys," that wording should be a SQL case.

RAG k=6 still cannot list all 23 session CEO purchases. That is a product limit worth a later case. It is not a reason to fail t1-03 for missing PEB.

### Person substring filters are not identity

t1-04 retrieved Nora chunks correctly under `insider_name=Nora`. The model then said the KR director and the AMD director were the same person. Retrieval did its job. Generation invented identity.

### Session date is not transaction date

t1-05 kept AMD-only sources. The model wrote "On 2026-06-30, Su Lisa T ... 6383 shares" even though the chunk said 2025-08-09. The sidebar session is universe membership, not the trade date.

### Empty retrieval already refuses without calling the model

t1-07 and t1-08 returned the canned insufficient-evidence string in about 1 second. That is the right refusal path.

### Follow-up merge worked; the narrator still has to bind totals to the right rows

`only PAR` kept P, `$100k`, session, and value sort, then added PAR. The five listed trades were right. The closing total used the 10-row match sum. SQL can hand the model both the page and the full-set total. The answer has to say which one it is using.

## What not to change yet

Do not patch retrieve, the router, prompts, MiniLM, or the index to make these 10 cases look better. Trial 1 is a baseline. Fixes belong after the gold set and component metrics exist.

## Next

Trial 2: write 30–50 route-aware gold cases. Keep market-return questions out. Write gold from the question wording. Include identity, date, citation, total-binding, and ranking-versus-RAG traps, because those are the failures this baseline already showed.
