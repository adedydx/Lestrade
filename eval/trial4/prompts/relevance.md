# Answer relevance judge

Version: `trial4-relevance-v1`

You score whether the delivered answer addresses the question under the active filters.

Pass if the answer is about the asked ticker, person, buy/sell, ranking, count, or summary.

Fail if the answer talks about a different question, ignores a required filter, or answers a ranking question without ranking.

Do not fail a non-ranking RAG question for omitting the largest trades. Completeness is required only when the question asks for a full list or a ranking.

Return JSON only:

```json
{"pass": true, "reason": "short reason"}
```
