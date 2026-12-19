from __future__ import annotations

import json
from typing import Any, Iterable, Sequence

from psycopg2.extras import execute_batch

from lestrade_rag.citations import accession_to_edgar_index_url


def format_pgvector(vec: Sequence[float]) -> str:
    """Format a float vector as a pgvector literal like ``[0.1,-0.2,...]``."""
    return "[" + ",".join(f"{float(x):.8f}" for x in vec) + "]"


def build_pgvector_where(
    *,
    model_id: str,
    ticker: str | None = None,
    acquired_disposed: str | None = None,
    universe_group: str | None = None,
    transaction_code: str | None = None,
    is_amendment: bool | None = None,
) -> tuple[str, list[Any]]:
    clauses: list[str] = ["model_id = %s"]
    params: list[Any] = [model_id]

    if ticker:
        clauses.append("issuer_ticker = %s")
        params.append(ticker.strip().upper())
    if transaction_code:
        clauses.append("transaction_code = %s")
        params.append(transaction_code.strip().upper())
    if acquired_disposed:
        ad = acquired_disposed.strip().upper()
        if ad == "P":
            ad = "A"
        elif ad == "S":
            ad = "D"
        clauses.append("acquired_disposed_code = %s")
        params.append(ad)
    if universe_group in ("high", "low"):
        clauses.append("universe_group = %s")
        params.append(universe_group)
    if is_amendment is not None:
        clauses.append("is_amendment = %s")
        params.append(bool(is_amendment))

    return " AND ".join(clauses), params


def upsert_embeddings_pgvector(
    conn: Any,
    rows: Iterable[dict[str, Any]],
    *,
    model_id: str = "all-MiniLM-L6-v2",
    page_size: int = 200,
) -> int:
    """
    Batch-upsert embedding records into ``form4_transaction_embedding``.

    Each item expects: ``chunk_id``, ``document``, ``embedding``, ``metadata`` (dict).
    """
    sql = """
        INSERT INTO form4_transaction_embedding (
            chunk_id,
            accession_number,
            transaction_index,
            model_id,
            document,
            metadata,
            issuer_ticker,
            transaction_code,
            acquired_disposed_code,
            universe_group,
            is_amendment,
            embedding,
            updated_at
        )
        VALUES (
            %s, %s, %s, %s, %s, %s::jsonb,
            %s, %s, %s, %s, %s, %s::vector, now()
        )
        ON CONFLICT (chunk_id) DO UPDATE
          SET document = EXCLUDED.document,
              metadata = EXCLUDED.metadata,
              issuer_ticker = EXCLUDED.issuer_ticker,
              transaction_code = EXCLUDED.transaction_code,
              acquired_disposed_code = EXCLUDED.acquired_disposed_code,
              universe_group = EXCLUDED.universe_group,
              is_amendment = EXCLUDED.is_amendment,
              embedding = EXCLUDED.embedding,
              updated_at = now()
    """
    argslist: list[tuple[Any, ...]] = []
    for r in rows:
        cid = str(r["chunk_id"])
        meta = dict(r.get("metadata") or {})
        acc = str(meta.get("accession_number") or cid.rsplit(":", 1)[0])
        tidx = int(meta.get("transaction_index") if meta.get("transaction_index") is not None else cid.rsplit(":", 1)[1])
        ticker = meta.get("issuer_ticker")
        ticker_norm = str(ticker).strip().upper() if ticker else None
        code = meta.get("transaction_code")
        code_norm = str(code).strip().upper() if code else None
        ad = meta.get("acquired_disposed_code")
        ad_norm = str(ad).strip().upper()[:1] if ad else None
        ug = meta.get("universe_group")
        ug_norm = str(ug).strip().lower() if ug in ("high", "low") else None
        is_amend = meta.get("is_amendment")
        is_amend_val = bool(is_amend) if is_amend is not None else None
        vec_lit = format_pgvector(r["embedding"])
        argslist.append(
            (
                cid,
                acc,
                tidx,
                model_id,
                str(r.get("document") or ""),
                json.dumps(meta),
                ticker_norm,
                code_norm,
                ad_norm,
                ug_norm,
                is_amend_val,
                vec_lit,
            )
        )

    if not argslist:
        return 0
    with conn.cursor() as cur:
        execute_batch(cur, sql, argslist, page_size=page_size)
    return len(argslist)


def query_pgvector(
    conn: Any,
    query_embedding: Sequence[float],
    *,
    model_id: str = "all-MiniLM-L6-v2",
    ticker: str | None = None,
    acquired_disposed: str | None = None,
    universe_group: str | None = None,
    transaction_code: str | None = None,
    is_amendment: bool | None = None,
    n_results: int = 6,
) -> list[dict[str, Any]]:
    """Return top-K cosine-similar chunks from ``form4_transaction_embedding``."""
    where_sql, params = build_pgvector_where(
        model_id=model_id,
        ticker=ticker,
        acquired_disposed=acquired_disposed,
        universe_group=universe_group,
        transaction_code=transaction_code,
        is_amendment=is_amendment,
    )
    vec_lit = format_pgvector(query_embedding)
    k = max(1, min(int(n_results), 50))
    sql = f"""
        SELECT
            chunk_id,
            document,
            metadata,
            (embedding <=> %s::vector) AS distance
        FROM form4_transaction_embedding
        WHERE {where_sql}
        ORDER BY embedding <=> %s::vector
        LIMIT %s
    """
    with conn.cursor() as cur:
        cur.execute(sql, [vec_lit, *params, vec_lit, k])
        raw_rows = cur.fetchall() or []

    out: list[dict[str, Any]] = []
    for cid, doc, meta_raw, dist in raw_rows:
        if isinstance(meta_raw, str):
            meta = json.loads(meta_raw)
        elif isinstance(meta_raw, dict):
            meta = dict(meta_raw)
        else:
            meta = {}
        acc = str(meta.get("accession_number") or "")
        cik = meta.get("issuer_cik")
        cik_s = str(cik) if cik is not None else None
        out.append(
            {
                "chunk_id": str(cid),
                "text": str(doc or ""),
                "distance": float(dist) if dist is not None else None,
                "metadata": meta,
                "edgar_url": accession_to_edgar_index_url(acc, cik_s),
            }
        )
    return out
