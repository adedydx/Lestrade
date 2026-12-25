# SEC Form 4 RAG — Phase Plan

Step-by-step breakdown aligned with **ARCHITECTURE.md**. Status lines describe **this repository** as implemented. Week labels were original targets.

| Phase | Status |
|-------|--------|
| 1 Ingestion | **Implemented** — DAGs, schema `001`–`004`, runbook; Form 4 parser reads EDGAR `<value>` children and amount footnotes |
| 2 Enrichment | **Partial** — session tables and DAGs exist; price cache and filing-level features remain incomplete |
| 3 Embeddings | **Implemented (MiniLM)** — Chroma index + `embedding_index_state`; Voyage optional and skipped by default |
| 4 Hybrid query | **Implemented** — custom SQL + MiniLM RAG router, follow-up filters, citations |
| 5 UI + deploy | **Implemented locally + scaffolded for cloud** — Streamlit app and deploy docs on `main`; public URL still depends on live Supabase, pgvector sync, and a cloud LLM key |
| V1 eval | **Locked** — 40-case gold set, component scores, Trial 4 generation scores, short judge calibration, and LangSmith V1 re-score |
| Next | **Planned** — LangChain agent on the same 40-case dataset, then compare with `v1.0.0` |

---

## Phase 1 — Data Ingestion Pipeline

**Status:** Implemented.

**Objective:** Reliably discover, download, parse, and persist Form 4 filings with idempotency and observability.

### Steps

1. **Data contract** — see **[DATA_CONTRACT.md](./DATA_CONTRACT.md)** (normative).
   - Grain: transaction-level rows + filing-level parent; keys and types defined there.
   - XML mapping, `total_value` rules, stable `transaction_index`, Form **4/A** handling.
   - Resilient **EDGAR** access patterns; current hosting is Docker Airflow + Supabase (the contract also describes RDS + MWAA).

2. **EDGAR access**
   - **User-Agent** from `EDGAR_APP_NAME` + `EDGAR_CONTACT_EMAIL`.
   - **Discovery** by **CIK** (submissions JSON) for the covered universe.
   - **Fetch** with retries, backoff, ~10 requests/second budget, HTTP status recorded.

3. **Postgres schema**
   - Apply **`db/migrations/`** in order (`db/README.md`). Phase 1 core: `filing_raw`, `filing`, `form4_transaction`, `ingestion_errors`, `security_master`, `universe_snapshot`.

4. **Python pipeline**
   - Packages: `src/lestrade_edgar/`, `src/lestrade_ingest/`.
   - Parse defensively; log failures to `ingestion_errors`.
   - Dedup: skip fetch if accession + hash already ingested; upsert on conflict for replays.

5. **Airflow**
   - `universe_snapshot`, `edgar_daily_incremental`, `edgar_backfill_on_entry`, `edgar_backfill`.
   - Pool `edgar_http`; stamp rule uses `LESTRADE_UNIVERSE_TRADING_DATE`.

6. **Quality gates**
   - Sample validation against known filings; monitor counts and error rates per run. Checklist in **[PHASE1_RUNBOOK.md](./PHASE1_RUNBOOK.md)**.

**Deliverables:** Postgres with raw + parsed data; Airflow DAGs; documented idempotency keys; ingestion runbook.

**Hosting in this repo:** Supabase Postgres; Airflow on Docker Compose.

---

## Phase 2 — Enrichment

**Status:** Partial. See **[PHASE2_DATA.md](./PHASE2_DATA.md)**.

**In this repository:**
- Daily price cache + per-session market context (`security_daily_prices`, `universe_market_context`, DAG `enrich_universe_market_context`) via **Stooq**.
- Yahoo session issuer row (`universe_company_profile`, DAG `enrich_universe_company_profile`).
- SEC canonical issuer row (`issuer_sec_profile`, DAG `enrich_issuer_sec_profile`).

**Still open:**
- Reliable daily prices (Stooq CSV is often bot-blocked; Yahoo fallback for OHLCV is not wired). **V1 decision:** keep the historical price cache, and treat market-context questions as out of V1 chat/eval scope.
- Filing-level enrichment + `feature_version`.
- Historical “SIC as-of filing date”.
- CIK → primary listing symbol as-of filing context (share classes / ticker changes).

**Objective:** Add market and issuer context without blocking core EDGAR ingest.

### Steps

1. **Source-of-truth table** — field → provider in **PHASE2_DATA.md**.
2. **Price cache schema** — `security_daily_prices`: ticker, date, OHLCV, `source`, `ingested_at`. Build windows from cached daily rows.
3. **Enrichment features** — per `(universe trading_date, ticker)`: 1d/5d/20d returns and 20d volatility; session company profile; SEC SIC.
4. **Symbol resolution** — still open for as-of filing context.
5. **Pipeline & idempotency** — separate DAGs after parse; upsert with `enrichment_status` on profile tables.
6. **Throttling and resilience** — Yahoo sleep between tickers; Stooq daily-hit handling in the market DAG.

**Deliverables:** Enrichment tables; cached prices; rerun-safe jobs; data dictionary.

---

## Phase 3 — Embedding + Vector Store

**Status:** Implemented for **MiniLM**. Architecture notes: **[PHASE3_ARCHITECTURE.md](./PHASE3_ARCHITECTURE.md)**.

**In this repository:** package `src/lestrade_embed/`, DAG `embed_form4_transactions`, migration `008`, Chroma bind-mount `./data/chroma`. Default DAG path is **MiniLM only** (`LESTRADE_EMBED_SKIP_VOYAGE=1`). Voyage Finance 2 remains available as a second collection when explicitly enabled.

**Objective:** Create searchable, filterable vectors from structured transaction narratives.

### Steps

1. **Text template** — per transaction chunk; missing price/value, aggregates, and derivatives use explicit phrases (no fake numbers). Enrichment sentences are **not** appended to chunk text.
2. **Embedding model** — v1 query path uses **`all-MiniLM-L6-v2`**, dimension **384**. Do not mix models in one index.
3. **Vector IDs and upsert** — `{accession}:{transaction_index}`; content-hash skip when unchanged.
4. **Metadata** — ticker, dates, insider, transaction codes, CIK, accession, `universe_trading_date`, `universe_group` (Option 3).
5. **Stores** — local Chroma; cloud `pgvector` table from migration `009` (Phase 5).
6. **Abstraction** — upsert + query on Chroma and pgvector. There is no `delete_by_accession` helper yet.
7. **Orchestration** — DAG `embed_form4_transactions`; batch upserts; `embedding_index_state` bookkeeping.

**Deliverables:** Populated MiniLM index; documented model + dimension; `scripts/eval_retrieval.py` smoke queries. The scored V1 suite lives under `eval/`.

---

## Phase 4 — RAG Query Layer

**Status:** Implemented as a thin custom pipeline in `src/lestrade_rag/`.

**Objective:** Natural-language Q&A with filters, follow-ups, and grounded citations.

### Steps

1. **Retrieval chain** — metadata filters → MiniLM search → assemble context (`retrieve.py`). Local Chroma or cloud pgvector via `LESTRADE_VECTOR_BACKEND`.
2. **Hybrid router** — numeric / exhaustive / date / universe questions → SQL; fuzzy questions → RAG. SQL rows are summarized with a strict “only from table” prompt.
3. **Session state** — Streamlit keeps `prior_filters` and `prior_route`. Follow-ups merge into filters and re-query. Pronoun resolution (“they” → last insider) is not implemented.
4. **Query rewrite** — rule-based `extract_filters` (ticker, thresholds, dates, titles, amendment). No LLM rewrite step.
5. **System prompt** — accession citations, filing vs transaction date, no fabrication, empty-retrieval guidance.
6. **Grounding** — answers are instructed to use only retrieved chunks or SQL results. Sources render in the UI with EDGAR links.
7. **Observability** — logs route, filters, hit counts, model, latency.

**Eval status:**
- A 40-case route-aware gold set exists in `eval/trial2/`.
- Router, SQL, and retrieval have a frozen V1 component scorecard.
- Trial 4 traces, deterministic checks, Claude scores, and a short calibration exist. The V1 generation scorecard is locked.

**Deliverables:** Working chat with citations; follow-up behavior; documented router rules; env-based model configuration.

---

## Phase 5 — UI + Deployment

**Status:** Local Streamlit app is implemented. Cloud deploy is scaffolded (`requirements.txt`, `.streamlit/`, `docs/DEPLOY.md`, migration `009`, sync script). A public URL is not live until Supabase is reachable, pgvector is populated, and a cloud LLM key is set.

**Objective:** Clean, portfolio-ready interface and a deployable stack.

### Steps

1. **Streamlit layout** (`app/streamlit_app.py`)
   - Tabs: **Chat & Research** and **Browse Highs & Lows**.
   - Sidebar: router mode, universe session, high/low list, ticker, buy/sell code, person/insider name, optional transaction/filing date window, max rows.
   - Main: chat, SQL metrics/table, sources with accession + EDGAR links.
   - Session membership scopes both SQL and RAG. Person and date-window controls apply on both routes.

2. **Integration** — in-process calls to `lestrade_rag.chat.answer_question`.

3. **Caching** — `st.cache_data` for universe queries; `st.cache_resource` for LLM status; MiniLM weights cached in-process via `lru_cache`.

4. **Secrets and config** — `.env` locally; Streamlit secrets in the cloud. See `.streamlit/secrets.toml.example`.

5. **Deployment target** — Streamlit Community Cloud + Supabase pgvector + Groq. Follow **[DEPLOY.md](./DEPLOY.md)**.

6. **Hardening** — optional `LESTRADE_APP_PASSWORD` and `LESTRADE_MAX_QUERIES_PER_SESSION`.

7. **README** — architecture pointer, local run, disclaimer.

**Deliverables:** Reproducible local run (done). Public or demo URL and portfolio screenshots remain optional follow-ups.

---

## Cross-phase dependencies

| Phase | Depends on |
|-------|------------|
| 2 | 1 (parsed filings, CIK, dates) |
| 3 | 1; 2 optional for enriched text (v1 chunk text does not use Phase 2) |
| 4 | 1; 3; Postgres for SQL / universe sidebar |
| 5 | 4 (and connectivity to DB + vector store) |

**Parallelization:** Phase 2 jobs can run alongside Phase 1 once first filings land. Phase 3 can embed a subset of sessions while Phase 2 backfills. Local MiniLM RAG can run from Chroma even when Postgres is paused; SQL and the browse tab need a live database.

---

## Evaluation and next architecture

V1 eval uses the 40-case gold set in `eval/trial2/`, not the earlier 10-question sketch. Score route, SQL facts, retrieval evidence, citations, refusals, and follow-up filter merges. `scripts/eval_retrieval.py` remains a retrieval smoke script.

The V1 generation scorecard and the LangSmith V1 baseline are locked. Next:

1. Build a LangChain agent whose first tools are the current SQL and retrieval functions.
2. Compare the agent with `v1.0.0` on the same dataset.

The LangChain agent is a new baseline. It does not replace frozen V1 until that comparison exists.
