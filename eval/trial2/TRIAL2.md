# Trial 2 — route-aware gold set

22 Dec 2026

This is the frozen V1 gold set for later trials. It does not score answers yet. Trial 3 will measure router, SQL, and retrieval against these labels.

Dataset: `eval/trial2/cases.json`
Freeze: tag `v1.0.0`, commit `68c2161`, session `2026-06-30`, MiniLM 38,610, `llama3.2`

## Mix

40 cases:

| Slice | Count | What gold records |
|-------|------:|-------------------|
| SQL | 10 | route, filters, counts, totals, top accessions, buy/sell |
| RAG | 12 | route, filters, evidence rules, lookup accessions, forbidden claims |
| Router | 6 | expected `auto` route and the cue that should cause it |
| Refusal | 6 | must refuse and must not invent a filing |
| Follow-up | 6 | 3 pairs; turn-2 merged filters and constrained result |

Trial 1 cases were reused as seeds and given route-aware gold.

## Gold rules

- Write gold from the question and sidebar filters.
- Do not require largest or complete retrieval unless the question asks for ranking or a full list.
- Do not freeze MiniLM chunk IDs as the RAG pass rule.
- Do not require one canonical generator paragraph.
- SQL counts use V1 semantics: session membership via `EXISTS`, `parse_error` null, `filing_raw` join, and `total_value >= min_value` for “over $X”.
- Date-window SQL uses `COALESCE(transaction_date, filing_date)`.
- Score later trials on the delivered answer. Record SQL fallback separately.

## Cases expected to stress V1

- `t2-12` Nora identity merge
- `t2-13` session date used as AMD trade date
- `t2-10` null `total_value` on the largest share purchases
- `t2-14` and `t2-34` person names in free text are not filters
- `t2-22` “10% owners” does not match titles stored as “ten percent owner”
- `t2-36` follow-up total binding
- pronoun follow-ups such as “they” are still unimplemented and are not in this first 40

## What this trial does not do

- It does not run the generator over all 40 cases.
- It does not change retrieve, SQL, parser, prompts, MiniLM, or the index.
- Market-return questions stay out of V1 eval.

## Gold correction after the first Trial 3 pass

The first Trial 3 SQL pass failed four sale-count cases against this gold set. The sale rows themselves were real. The Trial 2 collection query INNER JOINed `universe_snapshot`, so a filing that matched two session rows sharing a CIK was counted twice. Frozen V1 SQL uses `EXISTS` and counts each transaction once.

Corrected V1 counts for session `2026-06-30`:

- Open-market sales over `$100k`: 344 rows, total `$592,891,224.18`
- All open-market sales: 2,702 rows

Buy counts were unchanged. Top sale accessions were unchanged: CNXC `0001193125-26-201465`, then ELVN `0000947871-26-000653`.

## Next

This gold set remains the V1 control. Later LangSmith evals and the LangChain agent comparison should reuse these 40 cases.
