from __future__ import annotations

import os
from typing import Any, Sequence

from lestrade_embed.config import ModelSpec


def chroma_persist_dir() -> str:
    path = (os.environ.get("LESTRADE_CHROMA_PERSIST_DIR") or "").strip()
    if not path:
        raise ValueError(
            "LESTRADE_CHROMA_PERSIST_DIR is required (e.g. /opt/airflow/chroma on Docker volume)"
        )
    return path


def _sanitize_metadata(meta: dict[str, Any]) -> dict[str, str | int | float | bool]:
    out: dict[str, str | int | float | bool] = {}
    for k, v in meta.items():
        if v is None:
            continue
        if isinstance(v, bool):
            out[k] = v
        elif isinstance(v, int) and not isinstance(v, bool):
            out[k] = v
        elif isinstance(v, float):
            out[k] = v
        elif isinstance(v, str):
            out[k] = v
        else:
            out[k] = str(v)
    return out


class ChromaTransactionStore:
    def __init__(self, spec: ModelSpec, *, persist_directory: str | None = None) -> None:
        import chromadb

        self._spec = spec
        path = persist_directory or chroma_persist_dir()
        self._client = chromadb.PersistentClient(path=path)
        self._collection = self._client.get_or_create_collection(
            name=spec.chroma_collection,
            metadata={"hnsw:space": "cosine", "model_id": spec.model_id},
        )

    @property
    def collection_name(self) -> str:
        return self._spec.chroma_collection

    def upsert(
        self,
        *,
        ids: Sequence[str],
        embeddings: Sequence[Sequence[float]],
        documents: Sequence[str],
        metadatas: Sequence[dict[str, Any]],
    ) -> None:
        if not ids:
            return
        self._collection.upsert(
            ids=list(ids),
            embeddings=[list(e) for e in embeddings],
            documents=list(documents),
            metadatas=[_sanitize_metadata(m) for m in metadatas],
        )

    def query(
        self,
        query_embedding: Sequence[float],
        *,
        n_results: int = 5,
        where: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "query_embeddings": [list(query_embedding)],
            "n_results": n_results,
            "include": ["documents", "metadatas", "distances"],
        }
        if where:
            kwargs["where"] = where
        return self._collection.query(**kwargs)

    def iter_records(
        self,
        *,
        where: dict[str, Any] | None = None,
        include: Sequence[str] | None = None,
        page_size: int = 2000,
    ):
        """Yield Chroma ``get`` pages so callers can scan metadata without a full load."""
        offset = 0
        includes = list(include or ["documents", "metadatas", "embeddings"])
        while True:
            kwargs: dict[str, Any] = {
                "include": includes,
                "limit": page_size,
                "offset": offset,
            }
            if where:
                kwargs["where"] = where
            batch = self._collection.get(**kwargs)
            ids = batch.get("ids") or []
            if not ids:
                break
            yield batch
            if len(ids) < page_size:
                break
            offset += len(ids)
