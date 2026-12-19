-- Lestrade Phase 5 — pgvector table in Supabase Postgres for cloud-deployed RAG.
-- Allows Streamlit Community Cloud (or any remote host) to query MiniLM 384-d
-- transaction embeddings directly from Supabase without hosting a separate Chroma server.
--
-- Apply with:
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/009_pgvector_embeddings.sql

BEGIN;

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS form4_transaction_embedding (
    chunk_id TEXT PRIMARY KEY,
    accession_number TEXT NOT NULL REFERENCES filing (accession_number) ON DELETE CASCADE,
    transaction_index INTEGER NOT NULL,
    model_id TEXT NOT NULL DEFAULT 'all-MiniLM-L6-v2',
    document TEXT NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    issuer_ticker TEXT,
    transaction_code TEXT,
    acquired_disposed_code CHAR(1),
    universe_group TEXT,
    is_amendment BOOLEAN,
    embedding vector(384) NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_f4_emb_model_ticker
    ON form4_transaction_embedding (model_id, issuer_ticker)
    WHERE issuer_ticker IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_f4_emb_model_code
    ON form4_transaction_embedding (model_id, transaction_code)
    WHERE transaction_code IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_f4_emb_model_group
    ON form4_transaction_embedding (model_id, universe_group)
    WHERE universe_group IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_f4_emb_hnsw_cosine
    ON form4_transaction_embedding
    USING hnsw (embedding vector_cosine_ops);

ALTER TABLE form4_transaction_embedding ENABLE ROW LEVEL SECURITY;

COMMIT;
