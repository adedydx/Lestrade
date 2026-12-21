# Phase 3 — Embeddings architecture

Normative notes for transaction-level vectors. Postgres remains **source of truth**; Chroma (local) and pgvector (cloud) are **rebuildable search indexes**.

**Implemented query path:** MiniLM only. Voyage remains in the embed DAG as an optional second collection.

Related: [PHASES.md](./PHASES.md) § Phase 3, [ARCHITECTURE.md](./ARCHITECTURE.md) §5 hybrid query, [PHASE2_DATA.md](./PHASE2_DATA.md), [DEPLOY.md](./DEPLOY.md).

---

## Decisions

| Topic | Decision |
|-------|----------|
| Chunk grain | One vector per **`form4_transaction`** row |
| Vector ID | `{accession_number}:{transaction_index}` |
| Chunk text | Deterministic template from `filing` ⋈ `form4_transaction` only (**no** Yahoo/SEC sentence in body) |
| Query embedding model | **`all-MiniLM-L6-v2`**, dim **384**, collection **`lestrade_txn_minilm`** |
| Optional second model | **`voyage-finance-2`**, dim **1024**, collection **`lestrade_txn_voyage`** — skipped by default (`LESTRADE_EMBED_SKIP_VOYAGE=1`) |
| Local vector store | **Chroma**, Compose bind-mount `./data/chroma` → `/opt/airflow/chroma` |
| Cloud vector store | Supabase **`form4_transaction_embedding`** (`pgvector`, migration **`009`**); populated by `scripts/sync_chroma_to_pgvector.py` |
| Bookkeeping | Postgres **`embedding_index_state`** per `(accession, transaction_index, model_id)` |
| Backfill scope | Transactions for issuers in **`universe_snapshot`** for chosen `trading_date`(s) |
| `universe_group` metadata | **Option 3** (see below) |
| Out of scope v1 | Pre-chunk LLM summarization, contextual chunking (LLM), knowledge graph |

Never mix MiniLM and Voyage vectors in one collection or one pgvector `model_id`. The chat UI queries MiniLM only.

---

## Multi-entity without a graph

Relations are already explicit in Postgres (issuer, insider, filing, transaction, universe session). Phase 4 uses:

- **SQL** for filters, counts, thresholds, and universe membership.
- **Vectors** for fuzzy / narrative retrieval after metadata filters.

A graph DB is deferred until cross-document multi-hop reasoning is required.

---

## `universe_group` metadata (Option 3)

When joining a transaction to `universe_snapshot` for embed metadata:

1. If the issuer’s ticker has **exactly one** `universe_group` row for that `trading_date` → set `universe_group` to `high` or `low`.
2. If the ticker has **both** `high` and `low` rows on that date → set **`universe_group` to null** (omit or explicit null in metadata); still set `universe_trading_date`.
3. Phase 4 filters like “low list only” for ambiguous tickers should use **SQL** on `universe_snapshot`, not vector metadata alone.

Check for duplicates:

```sql
SELECT trading_date, ticker, array_agg(universe_group ORDER BY universe_group) AS groups
FROM universe_snapshot
GROUP BY trading_date, ticker
HAVING count(*) > 1;
```

---

## Components

```text
Postgres                          Chroma (./data/chroma)          Cloud (optional)
────────                          ──────────────────────          ────────────────
filing                            lestrade_txn_minilm  (384) ──►  form4_transaction_embedding
form4_transaction        ──►      lestrade_txn_voyage  (1024, optional)
universe_snapshot                 same IDs, same text/metadata
embedding_index_state
```

### Chunk builder

- SQL: in-scope rows (universe-scoped `trading_date` list).
- `content_hash = hash(template_version + canonical_text)`.
- Metadata: accession, indices, CIK, ticker, insider, dates, codes, `is_amendment`, `universe_trading_date`, `universe_group` (nullable per Option 3).

### Embedding providers

| `model_id` | Provider | Notes |
|------------|----------|--------|
| `all-MiniLM-L6-v2` | Local `sentence-transformers` | Index: `input_type` N/A |
| `voyage-finance-2` | Voyage API | Index: `input_type=document`; query: `input_type=query` |

### `embedding_index_state`

| Column | Purpose |
|--------|---------|
| `accession_number`, `transaction_index`, `model_id` | PK |
| `content_hash` | Skip if unchanged |
| `chroma_collection` | Target collection name |
| `status`, `error_message`, `embedded_at` | Observability |

### Airflow DAG

- **`embed_form4_transactions`**: always runs **`embed_minilm`**. Runs **`embed_voyage`** only when `LESTRADE_EMBED_SKIP_VOYAGE` is `0`. Batch upsert; commit per batch.

---

## Environment variables

| Variable | Purpose |
|----------|---------|
| `LESTRADE_CHROMA_PERSIST_DIR` | Chroma path (`/opt/airflow/chroma` in Compose; `./data/chroma` on the host) |
| `LESTRADE_UNIVERSE_TRADING_DATE` | Single session backfill |
| `LESTRADE_EMBED_TRADING_DATES` | Comma-separated dates for multi-day backfill |
| `LESTRADE_EMBED_SKIP_VOYAGE` | Default `1` (MiniLM only) |
| `VOYAGE_API_KEY` | Required only when Voyage is enabled |
| `LESTRADE_EMBED_BATCH_SIZE` | Batch size (default 32) |
| `LESTRADE_RAG_EMBED_MODEL` | Query-time model; RAG requires MiniLM |

---

## Implementation status

1. Migration **`008_embedding_index_state.sql`** — done
2. Package **`src/lestrade_embed/`** — done
3. Unit tests (template, Option 3 metadata, content_hash) — done
4. DAG **`embed_form4_transactions`** — done
5. Compose bind-mount + `airflow.env.example` — done
6. **`scripts/eval_retrieval.py`** — smoke retrieval (Voyage questions need the optional collection + key)
7. Runbook section in **`PHASE1_RUNBOOK.md`** — done
8. Cloud copy: migration **`009`** + **`scripts/sync_chroma_to_pgvector.py`** — code done; run after Supabase is active

---

## Phase 4 handoff

- Query uses **MiniLM** and the same 384-d index (Chroma locally, pgvector in the cloud).
- Structured questions → SQL; fuzzy → metadata filter + vector search + LLM with accession citations.
- Current RAG metadata filters: ticker, transaction code / buy-sell, `universe_group`, amendment flag. Session date and person filters are applied on the **SQL** path.
