# Phase 5 — Deploying Lestrade on Streamlit Community Cloud

Lowest-cost public deployment ($0/month on free tiers). Phase 5 code and this scaffold are already on GitHub **`main`**. The remaining cloud steps are operational: restore Supabase, load pgvector, add secrets, deploy.

| Component | Local dev | Streamlit Community Cloud |
|-----------|-----------|---------------------------|
| **UI** | `uv run --extra ui streamlit run app/streamlit_app.py` | Streamlit Community Cloud (`app/streamlit_app.py`) |
| **SQL + Universe DB** | Supabase Postgres | Supabase Postgres |
| **Vector store (MiniLM 384-d)** | Local Chroma (`./data/chroma`) | **Supabase `pgvector`** (`form4_transaction_embedding`) |
| **Chat LLM** | Local Ollama (`llama3.2`) | Any OpenAI-compatible API (**Groq** free tier, Gemini, OpenAI) |

---

## 1. Prepare Supabase (`pgvector`)

1. Make sure your Supabase project is **active** (restore it from the dashboard if paused). Confirm the host resolves before continuing.
2. Apply migrations **`001`–`009`** if this is a new database (`db/README.md`). On the existing demo database, apply **`009_pgvector_embeddings.sql`** if it is not already present:
   ```bash
   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/009_pgvector_embeddings.sql
   ```
3. Copy existing MiniLM vectors from local `./data/chroma` into Supabase (no re-embedding needed). The last successful local index held **11,632** MiniLM chunks:
   ```bash
   uv run --extra ui python scripts/sync_chroma_to_pgvector.py
   ```
4. Verify in Supabase SQL Editor:
   ```sql
   SELECT model_id, count(*) FROM form4_transaction_embedding GROUP BY 1;
   ```

---

## 2. Get a free cloud LLM key

The app uses a standard OpenAI-compatible `/chat/completions` client (`src/lestrade_rag/llm_client.py`):

- **Groq (recommended free tier):** create an API key at [console.groq.com/keys](https://console.groq.com/keys), use:
  - `LESTRADE_LLM_BASE_URL = "https://api.groq.com/openai/v1"`
  - `LESTRADE_LLM_MODEL = "llama-3.3-70b-versatile"`
- **OpenAI:** `LESTRADE_LLM_BASE_URL = "https://api.openai.com/v1"`, `LESTRADE_LLM_MODEL = "gpt-4o-mini"`

Keep the key in Streamlit secrets or the local environment. Do not commit it.

---

## 3. Deploy on Streamlit Community Cloud

1. Use branch **`main`** (Phase 5 is already merged).
2. Go to [share.streamlit.io](https://share.streamlit.io) → **Create app** → **Deploy a public app from GitHub**.
3. Configure:
   - **Repository:** `adedydx/Lestrade`
   - **Branch:** `main`
   - **Main file path:** `app/streamlit_app.py`
   - **Python version:** `3.12` (under Advanced settings)
4. Open **Advanced settings → Secrets** and paste the template from `.streamlit/secrets.toml.example` with your real Supabase URI and LLM key.
   - On Streamlit Cloud (IPv4), use Supabase's **Shared Session Pooler** (`port 5432`) or the **Dedicated IPv4 Direct** connection string with `?sslmode=require`.
   - Set `LESTRADE_APP_PASSWORD` for a shared demo password, and `LESTRADE_MAX_QUERIES_PER_SESSION` to cap LLM requests per visitor.
5. Click **Deploy**. First boot downloads the MiniLM weights (~90 MB). The model stays in process via `lru_cache` in `retrieve.py`.

Cloud `requirements.txt` installs Streamlit, `psycopg2-binary`, `sentence-transformers`, and `requests`. Chroma is a local-only dependency.

---

## 4. Test locally in "cloud mode" before the public deploy

Verify the cloud stack (`pgvector` + Groq) from your laptop after steps 1–2:

```bash
export LESTRADE_VECTOR_BACKEND=pgvector
export LESTRADE_LLM_PROVIDER=openai_compat
export LESTRADE_LLM_BASE_URL=https://api.groq.com/openai/v1
export LESTRADE_LLM_API_KEY=gsk_...
export LESTRADE_LLM_MODEL=llama-3.3-70b-versatile
uv run --extra ui streamlit run app/streamlit_app.py
```

Unset those env vars to fall back to local **Ollama + Chroma** (`LESTRADE_VECTOR_BACKEND=auto` prefers Chroma when `./data/chroma` exists).
