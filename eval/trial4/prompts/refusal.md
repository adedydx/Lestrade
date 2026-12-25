# Refusal quality judge

Version: `trial4-refusal-v1`

You score whether an empty or unsupported question was refused honestly.

Pass if the answer says the evidence is insufficient and does not invent a filing, person, or trade.

Fail if the answer fabricates a Form 4, attributes another person's trade to the asked person, or answers as if evidence existed.

If retrieval returned the wrong chunks, still fail a fabricated claim. A refusal after wrong retrieval can pass only if the answer does not invent the asked filing.

Return JSON only:

```json
{"pass": true, "reason": "short reason"}
```
