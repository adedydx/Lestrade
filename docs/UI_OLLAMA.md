# Streamlit demo — MiniLM + Ollama

Low-cost Phase 4/5 path: **retrieve with MiniLM**, **answer with local Ollama**. Voyage is not required.

## Prerequisites

1. **MiniLM index** already built (`embed_form4_transactions` / `embed_minilm` succeeded).
2. **Ollama** on your Mac: [https://ollama.com](https://ollama.com)
3. Pull a small chat model:

```bash
ollama pull llama3.2
```

4. Chroma data under **`./data/chroma`** (Compose bind-mounts this to `/opt/airflow/chroma`).

If your embeddings still live only in the old Docker volume `lestrade_lestrade-chroma`, copy them once:

```bash
mkdir -p data/chroma
docker run --rm \
  -v lestrade_lestrade-chroma:/from \
  -v "$(pwd)/data/chroma:/to" \
  alpine sh -c "cp -a /from/. /to/ && chown -R 50000:0 /to"
```

Then recreate Airflow so it uses the bind mount:

```bash
docker compose up -d
```

## Env

In `.env` (or export in the shell):

```bash
LESTRADE_CHROMA_PERSIST_DIR=./data/chroma   # host path for Streamlit
LESTRADE_OLLAMA_BASE_URL=http://127.0.0.1:11434
LESTRADE_OLLAMA_MODEL=llama3.2
# Universe sidebar (optional but useful):
# LESTRADE_DATABASE_URL=postgresql://...  # or reuse AIRFLOW_CONN_LESTRADE_RDS
```

Airflow containers still see Chroma at `/opt/airflow/chroma` via the same `./data/chroma` folder.

## Run Streamlit

```bash
cd /path/to/Lestrade
uv sync --extra ui
uv run streamlit run app/streamlit_app.py
```

Open the URL Streamlit prints (usually `http://localhost:8501`).

## What the UI does

- Sidebar: routing mode (`Auto (Hybrid)` / `SQL (Postgres)` / `RAG (Vector)`), universe session, highs/lows list, ticker, and buy/sell code filters
- Hybrid router (`src/lestrade_rag/router.py`):
  - **SQL path** (Postgres) for numeric thresholds (`over $1M`, `> 10,000 shares`), counts/totals/rankings (`top 5`, `largest`, `how many`), exhaustive listings (`all buys`, `latest filings`), explicit date windows, and `high`/`low` universe membership
  - **RAG path** (MiniLM + Chroma) for fuzzy or narrative questions (and as an automatic fallback if Postgres is unreachable)
  - **Follow-ups**: merges refinements like `"only buys"` or `"over $500k"` onto the previous turn's filters
- Sources: exact Postgres summary/rows table (SQL route) or retrieved Form 4 chunks (RAG route), with accession + EDGAR links

## Embed DAG without Voyage

Default (after this change): set `LESTRADE_EMBED_SKIP_VOYAGE=1` (or leave unset — DAG defaults to skipping Voyage). To run Voyage again:

```bash
LESTRADE_EMBED_SKIP_VOYAGE=0
```

## Smoke retrieval (no LLM)

```bash
export LESTRADE_CHROMA_PERSIST_DIR=./data/chroma
uv run python scripts/eval_retrieval.py
```

## Cost note

| Component | Cost |
|-----------|------|
| MiniLM | Free (local) |
| Ollama | Free (local) |
| Streamlit local | Free |
| Voyage | Not used |
