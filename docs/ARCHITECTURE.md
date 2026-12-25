# SEC Form 4 Insider Trading RAG — Architecture

This document describes the end-to-end system for ingesting SEC Form 4 filings for a **covered universe** of issuers, enriching them, indexing them for semantic search, and answering natural-language questions with grounded citations.

**Implemented stack (this repo):** Docker Airflow + **Supabase Postgres**, **MiniLM** embeddings, **Chroma** locally / **pgvector** in the cloud, hybrid **SQL + RAG**, **Ollama** locally / **OpenAI-compatible** cloud LLM (Groq by default), **Streamlit** UI.

---

## 1. Goals and scope

- **Ingest** Form 4 XML from SEC EDGAR with idempotent, schedulable pipelines.
- **Parse** structured fields: filer, issuer, transactions (dates, P/S, shares, price, ownership type, derivatives where applicable).
- **Enrich** with market and issuer context (prices, sector, market cap) for analytics and LLM grounding.
- **Index** transaction-level text for semantic retrieval with strong metadata for filtering.
- **Query** via a hybrid layer: **SQL** for precise/numeric questions, **RAG** for fuzzy or narrative questions, with **citations** to filings.
- **Present** a portfolio-friendly UI (Streamlit) with filters and conversational follow-ups. The landing experience emphasizes **browseable highs and lows** from the coverage list so users can pick a ticker and ask grounded **natural-language questions**—combining **market-structure signals** (new highs/lows) with **insider activity** as a research aid (not advisory).

**Scope update (universe-driven ingest):**
- We ingest only issuers whose tickers are in the daily **covered universe**: stocks that cleared a **3-month new high** or **3-month new low** on **US exchanges**, for the stamped session (**all names** in those Barchart downloads for `LESTRADE_UNIVERSE_TRADING_DATE`).
- The universe is refreshed from paired **Barchart CSV exports** (filename date suffix aligned to the stamp), then persisted in Postgres for auditability.
- Incremental ingest checks for new filings only for issuers in that universe (no market-wide daily index crawl).

**Design principle:** Postgres holds the **source of truth**; the vector store is a **search index**. DDL is applied from **`db/migrations/`** (see **`db/README.md`**). Many user questions are answered best with **structured queries**; RAG complements that for language flexibility and summarization.

---

## 2. High-level diagram

```
                    ┌─────────────────┐
                    │   SEC EDGAR     │
                    │ (submissions,   │
                    │   Archives,     │
                    │     XML)        │
                    └────────┬────────┘
                             │
                             ▼
┌──────────────────────────────────────────────────────────────┐
│ Phase 1 — Ingestion (Python + Airflow)                        │
│  Discover → Fetch XML → Parse → Load Postgres (raw + parsed)  │
└────────────────────────────┬─────────────────────────────────┘
                             │
                             ▼
┌──────────────────────────────────────────────────────────────┐
│ Universe snapshot (daily, Barchart CSV pair → Postgres)      │
│  Trading-date-stamped high/low symbols → resolve ticker→CIK  │
└────────────────────────────┬─────────────────────────────────┘
                             │
                             ▼
┌──────────────────────────────────────────────────────────────┐
│ Phase 2 — Enrichment (Airflow, async from core ingest)        │
│  Price cache (Stooq) + session returns / volatility           │
│  Issuer metadata: Yahoo session profile; SEC SIC / name       │
└────────────────────────────┬─────────────────────────────────┘
                             │
              ┌──────────────┴──────────────┐
              ▼                             ▼
┌─────────────────────────┐     ┌─────────────────────────────┐
│ Postgres (Supabase)     │     │ Phase 3 — Embedding          │
│  filings, transactions, │     │  Template text → MiniLM 384  │
│  prices, profiles,      │────▶│  Local: Chroma               │
│  embedding_index_state  │     │  Cloud: pgvector (sync)      │
└────────────┬────────────┘     └──────────────┬──────────────┘
             │                                │
             └────────────┬───────────────────┘
                          ▼
┌──────────────────────────────────────────────────────────────┐
│ Phase 4 — Hybrid query layer                                  │
│  Router: SQL (Postgres) vs MiniLM retrieval                    │
│  Metadata filter → vector search → Ollama / Groq              │
│  Session filters for follow-ups                               │
│  System prompt: cite accession, dates, amounts, buy/sell     │
└────────────────────────────┬─────────────────────────────────┘
                             ▼
┌──────────────────────────────────────────────────────────────┐
│ Phase 5 — UI + Deployment                                      │
│  Streamlit: browse highs/lows + chat + sources                 │
│  Local: Ollama + Chroma                                        │
│  Cloud target: Streamlit Community Cloud + pgvector + Groq     │
└──────────────────────────────────────────────────────────────┘

V1 query path above is frozen at tag `v1.0.0`. The V1 eval scorecard is locked, including the LangSmith re-score of the same 40 cases. The next architecture change is planned, not implemented: wrap the current SQL and retrieval functions as LangChain agent tools.
```

---

## 3. Data flow and grain

| Layer | Grain | Primary key / idempotency |
|-------|--------|---------------------------|
| Raw filing | One row per accession | `accession_number`, `content_sha256` |
| Parsed filing | One row per filing | `accession_number` |
| Transactions | One row per non-derivative or derivative line | `accession_number` + `transaction_index` |
| Daily prices | One row per symbol per trading day | `(ticker, price_date)` |
| Vectors | One vector per `form4_transaction` row | `{accession_number}:{transaction_index}` |

**Amendments (Form 4/A):** each accession is its own filing row. Vectors use the same stable IDs and upsert on re-embed. See **[DATA_CONTRACT.md](./DATA_CONTRACT.md)** §3.

---

## 4. External systems and constraints

| System | Role | Constraints |
|--------|------|-------------|
| SEC EDGAR | Source of Form 4 XML | Rate limits (~10 req/s), required descriptive `User-Agent` with contact |
| Postgres (Supabase) | System of record | Migrations, indexes for filter-heavy queries; IPv4 add-on or session pooler for hosts without IPv6 |
| Barchart CSV | Daily highs/lows universe | Filename date suffix must match `LESTRADE_UNIVERSE_TRADING_DATE` |
| Stooq | Daily OHLCV cache | Unofficial CSV; bot/captcha blocking has left price backfill incomplete |
| yfinance | Session issuer profile (sector, cap) | Unofficial; throttle via `LESTRADE_YFINANCE_SLEEP_S` |
| MiniLM (`all-MiniLM-L6-v2`) | Local 384-d embeddings | Same model at index and query time |
| Chroma | Local vector index | Persist dir `./data/chroma` (Compose bind-mount) |
| pgvector | Cloud vector index | Table `form4_transaction_embedding`; copy from Chroma with `scripts/sync_chroma_to_pgvector.py` |
| Ollama / Groq | Chat LLM | Local `llama3.2`; cloud OpenAI-compatible `/chat/completions` |
| Airflow (Docker) | Orchestration | Connection id `lestrade_rds` |

**Operational note (SEC Archives blocks):** Incremental ingest is universe-driven (CIK-scoped) and remains viable when `www.sec.gov/Archives` daily index endpoints return 403 for certain networks.

---

## 5. Hybrid query model (Phase 4)

Implemented in `src/lestrade_rag/` (`router.py`, `sql_query.py`, `retrieve.py`, `chat.py`).

- **Structured path:** Questions with clear filters and numeric thresholds (e.g., “> $1M”, date ranges, counts, rankings, ticker) → **SQL** against Postgres; the LLM summarizes **only** the returned table and totals.
- **Semantic path:** Vague or narrative questions → **metadata filter** then MiniLM **vector search** (Chroma or pgvector); the LLM answers **only** from retrieved chunks.
- **Router:** rule-based (`auto` / `sql` / `rag`). If SQL is unreachable in `auto` mode, the turn falls back to RAG.
- **Current RAG metadata filters:** ticker, transaction code / buy-sell, universe group (`high`/`low`), Form 4/A flag.
- **Current SQL filters:** the RAG set plus universe session date, dollar/share thresholds, date windows, insider title, and insider name when present on the filter object.
- **Session state:** Follow-ups (“only the buys”, “over $500k”) merge into structured filters and re-query. Short chat history is passed to the LLM.

System prompts require accession citations, distinguish filing date vs transaction date, and state that the app is not investment advice.

---

## 6. Security and operations

- Secrets (DB URI, API keys, Airflow passwords) live in local `.env` or Streamlit Cloud secrets; they are never committed. Templates: `docker/airflow/airflow.env.example`, `.streamlit/secrets.toml.example`.
- Public demos: set `LESTRADE_APP_PASSWORD`; `LESTRADE_MAX_QUERIES_PER_SESSION` caps LLM calls per browser session.
- Postgres tables enable **RLS** with no anon policies; Airflow and Streamlit connect as the database role.
- Logging: discovery counts, parse failures, enrichment status, retrieval filters, route, and latency.
- Compliance posture: EDGAR attribution; no investment advice.

---

## 7. Technology choices (implemented)

| Component | Implemented now | Later options |
|-----------|-----------------|---------------|
| Database | Supabase PostgreSQL | AWS RDS, Neon, Cloud SQL |
| Orchestration | Airflow 2.10 on Docker Compose | AWS MWAA, Prefect, Dagster |
| Embeddings | `all-MiniLM-L6-v2` (384-d) | Voyage Finance 2 (optional, skipped by default), `text-embedding-3-small` |
| Vector DB (local) | Chroma (`./data/chroma`) | — |
| Vector DB (cloud) | Supabase `pgvector` | Pinecone, Qdrant |
| Query layer | Thin custom Python router (SQL + RAG) | LangChain agent with SQL and retrieval tools |
| LLM (local) | Ollama `llama3.2` | Other local models |
| LLM (cloud) | Groq `llama-3.3-70b-versatile` (OpenAI-compat) | OpenAI, Gemini, OpenRouter, Claude as eval judge |
| Eval | Local Trial 1–4 artifacts plus a LangSmith V1 baseline on the same 40 cases | LangSmith experiment comparison of a LangChain agent against `v1.0.0` |
| UI | Streamlit | FastAPI + frontend later |

---

## 8. Planned next architecture

V1 remains the control: custom hybrid router, MiniLM retrieval, `llama3.2` generation, Streamlit UI.

The next work is sequenced:

1. Frozen V1 generation scoring is locked, including the short judge calibration.
2. The same 40 cases are in LangSmith, and frozen V1 has been re-scored there.
3. Agentify Lestrade in LangChain on a new branch. The first agent should call the current SQL and retrieval functions as tools.
4. Re-run the same LangSmith dataset and compare the agent with `v1.0.0`.

Do not replace the V1 router, prompts, or index. The LangChain agent is a new baseline, not a silent edit of `v1.0.0`.

LangSmith is the planned eval platform for traces, datasets, judges, and V1-versus-agent comparison. Exact SQL checks still overrule a judge when Postgres already knows the number. Claude is the planned judge. `llama3.2` does not grade itself.

---

## 9. Related documents

- **[PHASES.md](./PHASES.md)** — Phase status, remaining work, and sequencing.
- **[DATA_CONTRACT.md](./DATA_CONTRACT.md)** — Phase 1 grain, Postgres tables, field rules, and EDGAR access.
- **[PHASE2_DATA.md](./PHASE2_DATA.md)** — Enrichment field → source.
- **[PHASE3_ARCHITECTURE.md](./PHASE3_ARCHITECTURE.md)** — Embeddings, Chroma, metadata Option 3.
- **[UI_OLLAMA.md](./UI_OLLAMA.md)** — Local Streamlit demo.
- **[DEPLOY.md](./DEPLOY.md)** — Streamlit Community Cloud + pgvector.
- **[PHASE1_RUNBOOK.md](./PHASE1_RUNBOOK.md)** — DAG order, env vars, validation.
- **[eval/README.md](../eval/README.md)** — public V1 eval artifacts, gold cases, and scorecards.
