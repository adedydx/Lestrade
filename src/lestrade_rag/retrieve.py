from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Sequence

from lestrade_embed.config import get_model_spec
from lestrade_rag.citations import accession_to_edgar_index_url
from lestrade_rag.config import (
    embed_model_id,
    n_results as default_n_results,
    vector_backend as configured_vector_backend,
)


@lru_cache(maxsize=1)
def _minilm_model(model_id: str):
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(model_id)


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    text: str
    distance: float | None
    metadata: dict[str, Any]
    edgar_url: str | None


def _iso_date(value: date | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    return text[:10] if text else None


def _parse_meta_date(raw: Any) -> date | None:
    if raw is None:
        return None
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    text = str(raw).strip()[:10]
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _normalize_tickers(tickers: Iterable[str] | None) -> list[str] | None:
    if tickers is None:
        return None
    out = sorted({str(t).strip().upper() for t in tickers if str(t).strip()})
    return out


def chunk_matches_filters(
    metadata: dict[str, Any],
    *,
    insider_name: str | None = None,
    insider_title: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    text: str | None = None,
) -> bool:
    """Post-filter for substring name/title match and COALESCE(transaction_date, filing_date)."""
    if insider_name:
        hay = str(metadata.get("insider_name") or "").lower()
        if insider_name.strip().lower() not in hay:
            return False
    if insider_title:
        title_hay = " ".join(
            [
                str(metadata.get("insider_title") or ""),
                str(text or ""),
            ]
        ).lower()
        if insider_title.strip().lower() not in title_hay:
            return False
    if start_date is not None or end_date is not None:
        event = _parse_meta_date(metadata.get("transaction_date")) or _parse_meta_date(
            metadata.get("filing_date")
        )
        if event is None:
            return False
        if start_date is not None and event < start_date:
            return False
        if end_date is not None and event > end_date:
            return False
    return True


def _build_where(
    *,
    ticker: str | None,
    acquired_disposed: str | None,
    universe_group: str | None,
    transaction_code: str | None = None,
    is_amendment: bool | None = None,
    trading_date: date | str | None = None,
    allowed_tickers: Sequence[str] | None = None,
) -> dict[str, Any] | None:
    clauses: list[dict[str, Any]] = []
    ticker_norm = ticker.strip().upper() if ticker else None
    allow = _normalize_tickers(allowed_tickers)
    if ticker_norm:
        clauses.append({"issuer_ticker": ticker_norm})
    elif allow is not None:
        if not allow:
            clauses.append({"issuer_ticker": "__none__"})
        elif len(allow) == 1:
            clauses.append({"issuer_ticker": allow[0]})
        else:
            clauses.append({"issuer_ticker": {"$in": allow}})
    if transaction_code:
        clauses.append({"transaction_code": transaction_code.strip().upper()})
    if acquired_disposed:
        code = acquired_disposed.strip().upper()
        if code in ("P", "A", "D", "S"):
            # Form 4 uses A/D; some templates may store P/S — accept both in UI.
            if code == "P":
                code = "A"
            if code == "S":
                code = "D"
            clauses.append({"acquired_disposed_code": code})
    if universe_group in ("high", "low"):
        clauses.append({"universe_group": universe_group})
    if is_amendment is not None:
        clauses.append({"is_amendment": bool(is_amendment)})
    session = _iso_date(trading_date)
    if session and allow is None:
        # Fallback when Postgres ticker membership is unavailable.
        clauses.append({"universe_trading_date": session})
    if not clauses:
        return None
    if len(clauses) == 1:
        return clauses[0]
    return {"$and": clauses}


def resolve_vector_backend(
    *,
    backend: str | None = None,
    persist_directory: str | None = None,
) -> str:
    """Resolve effective vector backend: ``"chroma"`` or ``"pgvector"``."""
    choice = (backend or configured_vector_backend()).strip().lower()
    if choice in ("chroma", "pgvector"):
        return choice
    # auto: prefer local Chroma when directory exists on disk, else pgvector.
    chroma_dir = (persist_directory or os.environ.get("LESTRADE_CHROMA_PERSIST_DIR") or "").strip()
    if chroma_dir and Path(chroma_dir).is_dir():
        return "chroma"
    return "pgvector"


def _cosine_distance(query_embedding: Sequence[float], stored: Sequence[float] | None) -> float | None:
    if stored is None:
        return None
    try:
        stored_len = len(stored)
    except TypeError:
        return None
    if stored_len == 0 or stored_len != len(query_embedding):
        return None
    dot = 0.0
    qn = 0.0
    sn = 0.0
    for q, s in zip(query_embedding, stored):
        qf = float(q)
        sf = float(s)
        dot += qf * sf
        qn += qf * qf
        sn += sf * sf
    if qn <= 0.0 or sn <= 0.0:
        return None
    cosine = dot / ((qn ** 0.5) * (sn ** 0.5))
    return 1.0 - cosine


def rank_filtered_records(
    query_embedding: Sequence[float],
    *,
    ids: Sequence[str],
    documents: Sequence[str],
    metadatas: Sequence[dict[str, Any] | None],
    embeddings: Sequence[Sequence[float] | None],
    insider_name: str | None = None,
    insider_title: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    n_results: int,
) -> dict[str, Any]:
    """Rank chunks that survive person/title/date filters by cosine distance."""
    scored: list[tuple[float, str, str, dict[str, Any]]] = []
    for i, cid in enumerate(ids):
        meta = dict(metadatas[i] or {}) if i < len(metadatas) else {}
        doc = documents[i] if i < len(documents) else ""
        if not chunk_matches_filters(
            meta,
            insider_name=insider_name,
            insider_title=insider_title,
            start_date=start_date,
            end_date=end_date,
            text=str(doc or ""),
        ):
            continue
        stored = embeddings[i] if i < len(embeddings) else None
        dist = _cosine_distance(query_embedding, stored)
        if dist is None:
            dist = 1.0
        scored.append((dist, str(cid), str(doc or ""), meta))
    scored.sort(key=lambda row: row[0])
    top = scored[: max(0, n_results)]
    return {
        "ids": [[row[1] for row in top]],
        "documents": [[row[2] for row in top]],
        "metadatas": [[row[3] for row in top]],
        "distances": [[row[0] for row in top]],
    }


def retrieve(
    question: str,
    *,
    ticker: str | None = None,
    acquired_disposed: str | None = None,
    universe_group: str | None = None,
    transaction_code: str | None = None,
    is_amendment: bool | None = None,
    trading_date: date | None = None,
    allowed_tickers: Sequence[str] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    insider_name: str | None = None,
    insider_title: str | None = None,
    n_results: int | None = None,
    model_id: str | None = None,
    persist_directory: str | None = None,
    backend: str | None = None,
    conn: Any | None = None,
) -> list[RetrievedChunk]:
    """Embed ``question`` with MiniLM and query either Chroma (local) or pgvector (Supabase)."""
    q = (question or "").strip()
    if not q:
        return []

    mid = model_id or embed_model_id()
    spec = get_model_spec(mid)
    if spec.provider != "minilm":
        raise ValueError(
            f"RAG demo uses MiniLM only; got provider={spec.provider!r} for {mid!r}"
        )

    ticker_norm = ticker.strip().upper() if ticker else None
    allow = _normalize_tickers(allowed_tickers)
    if ticker_norm and allow is not None and ticker_norm not in allow:
        return []

    model = _minilm_model(spec.model_id)
    qvec = model.encode([q], normalize_embeddings=True)[0].tolist()
    k = n_results if n_results is not None else default_n_results()
    needs_post = (
        bool(insider_name)
        or bool(insider_title)
        or start_date is not None
        or end_date is not None
    )

    effective_backend = resolve_vector_backend(
        backend=backend,
        persist_directory=persist_directory,
    )

    if effective_backend == "pgvector":
        from lestrade_rag.pgvector_store import query_pgvector

        owned_conn = None
        active_conn = conn
        try:
            if active_conn is None:
                from lestrade_rag.universe_ui import connect

                owned_conn = connect()
                active_conn = owned_conn
            rows = query_pgvector(
                active_conn,
                qvec,
                model_id=spec.model_id,
                ticker=ticker_norm,
                acquired_disposed=acquired_disposed,
                universe_group=universe_group,
                transaction_code=transaction_code,
                is_amendment=is_amendment,
                trading_date=trading_date,
                allowed_tickers=allow,
                start_date=start_date,
                end_date=end_date,
                insider_name=insider_name,
                insider_title=insider_title,
                n_results=k,
            )
        finally:
            if owned_conn is not None:
                try:
                    owned_conn.close()
                except Exception:
                    pass
        return [
            RetrievedChunk(
                chunk_id=r["chunk_id"],
                text=r["text"],
                distance=r["distance"],
                metadata=r["metadata"],
                edgar_url=r["edgar_url"],
            )
            for r in rows
        ]

    from lestrade_embed.chroma_store import ChromaTransactionStore

    store = ChromaTransactionStore(spec, persist_directory=persist_directory)
    where = _build_where(
        ticker=ticker_norm,
        acquired_disposed=acquired_disposed,
        universe_group=universe_group,
        transaction_code=transaction_code,
        is_amendment=is_amendment,
        trading_date=trading_date,
        allowed_tickers=allow,
    )
    if needs_post:
        ids: list[str] = []
        docs_all: list[str] = []
        metas_all: list[dict[str, Any] | None] = []
        embs_all: list[Sequence[float] | None] = []
        for batch in store.iter_records(where=where):
            batch_ids = batch.get("ids")
            ids.extend(str(x) for x in (list(batch_ids) if batch_ids is not None else []))
            batch_docs = batch.get("documents")
            docs_all.extend(str(x or "") for x in (list(batch_docs) if batch_docs is not None else []))
            batch_metas = batch.get("metadatas")
            metas_all.extend(list(batch_metas) if batch_metas is not None else [])
            batch_embs = batch.get("embeddings")
            embs_all.extend(list(batch_embs) if batch_embs is not None else [])
        raw = rank_filtered_records(
            qvec,
            ids=ids,
            documents=docs_all,
            metadatas=metas_all,
            embeddings=embs_all,
            insider_name=insider_name,
            insider_title=insider_title,
            start_date=start_date,
            end_date=end_date,
            n_results=k,
        )
    else:
        raw = store.query(qvec, n_results=k, where=where)

    docs = (raw.get("documents") or [[]])[0]
    metas = (raw.get("metadatas") or [[]])[0]
    dists = (raw.get("distances") or [[]])[0]
    ids = (raw.get("ids") or [[]])[0]

    out: list[RetrievedChunk] = []
    for i, doc in enumerate(docs):
        meta = dict(metas[i] if i < len(metas) else {})
        if not chunk_matches_filters(
            meta,
            insider_name=insider_name,
            insider_title=insider_title,
            start_date=start_date,
            end_date=end_date,
            text=str(doc or ""),
        ):
            continue
        dist = dists[i] if i < len(dists) else None
        cid = ids[i] if i < len(ids) else f"unknown:{i}"
        acc = str(meta.get("accession_number") or "")
        cik = meta.get("issuer_cik")
        cik_s = str(cik) if cik is not None else None
        out.append(
            RetrievedChunk(
                chunk_id=str(cid),
                text=str(doc or ""),
                distance=float(dist) if dist is not None else None,
                metadata=meta,
                edgar_url=accession_to_edgar_index_url(acc, cik_s),
            )
        )
        if len(out) >= k:
            break
    return out
