#!/usr/bin/env python3
"""
Copy existing local Chroma MiniLM embeddings into Supabase Postgres (pgvector).

Run once before deploying to Streamlit Community Cloud (after applying
`db/migrations/009_pgvector_embeddings.sql` on Supabase):

  uv run python scripts/sync_chroma_to_pgvector.py

Reads `.env` from the repo root if present (uses LESTRADE_CHROMA_PERSIST_DIR
defaulting to `./data/chroma` and LESTRADE_DATABASE_URL / AIRFLOW_CONN_LESTRADE_RDS).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT / "src"))


def _load_dotenv() -> None:
    env_path = _ROOT / ".env"
    if not env_path.is_file():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


def main() -> int:
    _load_dotenv()
    parser = argparse.ArgumentParser(description="Sync Chroma MiniLM vectors to Supabase pgvector")
    parser.add_argument(
        "--chroma-dir",
        default=None,
        help="Path to local Chroma persist dir (default: ./data/chroma)",
    )
    parser.add_argument(
        "--model-id",
        default="all-MiniLM-L6-v2",
        help="Embedding model_id to copy (default: all-MiniLM-L6-v2)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=500,
        help="Rows per read/upsert batch (default: 500)",
    )
    args = parser.parse_args()

    chroma_dir = args.chroma_dir or os.environ.get("LESTRADE_CHROMA_PERSIST_DIR") or ""
    if not chroma_dir or chroma_dir == "/opt/airflow/chroma":
        chroma_dir = str(_ROOT / "data" / "chroma")
    if not Path(chroma_dir).is_dir():
        print(f"Chroma directory not found: {chroma_dir}", file=sys.stderr)
        return 1

    import chromadb

    from lestrade_embed.config import get_model_spec
    from lestrade_rag.pgvector_store import upsert_embeddings_pgvector
    from lestrade_rag.universe_ui import connect

    spec = get_model_spec(args.model_id)
    client = chromadb.PersistentClient(path=chroma_dir)
    collection = client.get_collection(name=spec.chroma_collection)
    total = collection.count()
    print(f"Found {total:,} vectors in Chroma collection {spec.chroma_collection!r} ({chroma_dir})")
    if total == 0:
        return 0

    conn = connect()
    synced = 0
    try:
        offset = 0
        while offset < total:
            batch = collection.get(
                limit=args.batch_size,
                offset=offset,
                include=["embeddings", "documents", "metadatas"],
            )
            ids = batch.get("ids") or []
            if not ids:
                break
            embs = batch.get("embeddings")
            docs = batch.get("documents") or []
            metas = batch.get("metadatas") or []

            records = []
            for i, cid in enumerate(ids):
                records.append(
                    {
                        "chunk_id": cid,
                        "embedding": list(embs[i]),
                        "document": docs[i] if i < len(docs) else "",
                        "metadata": metas[i] if i < len(metas) else {},
                    }
                )
            n = upsert_embeddings_pgvector(
                conn,
                records,
                model_id=spec.model_id,
                page_size=min(args.batch_size, 200),
            )
            conn.commit()
            synced += n
            offset += len(ids)
            print(f"  Synced {synced:,} / {total:,}")
    finally:
        conn.close()

    print(f"Done. Upserted {synced:,} vectors into form4_transaction_embedding.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
