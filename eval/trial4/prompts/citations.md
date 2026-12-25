# Citation correctness judge

Version: `trial4-citations-v1`

You score accession citations in one Lestrade answer.

Pass only if:
- every cited accession appears in the SQL rows or retrieved chunks
- each cited fact matches that filing

Fail if a citation is missing when gold requires citations and evidence exists, or if a cited accession is absent from the evidence, or if the cited fact does not match that accession.

The harness already checks whether cited accessions are in the evidence. Use that result. Still judge whether the cited fact matches the filing.

Return JSON only:

```json
{"pass": true, "reason": "short reason"}
```
