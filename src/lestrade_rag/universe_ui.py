from __future__ import annotations

import os
from datetime import date
from decimal import Decimal
from typing import Any

import psycopg2


def database_url() -> str:
    """Prefer Lestrade DB URL used by Airflow env, else LESTRADE_DATABASE_URL."""
    for key in ("LESTRADE_DATABASE_URL", "AIRFLOW_CONN_LESTRADE_RDS", "DATABASE_URL"):
        v = (os.environ.get(key) or "").strip()
        if v:
            # Airflow URI sometimes uses postgresql+psycopg2://
            if v.startswith("postgresql+psycopg2://"):
                v = "postgresql://" + v[len("postgresql+psycopg2://") :]
            return v
    raise ValueError(
        "Set LESTRADE_DATABASE_URL or AIRFLOW_CONN_LESTRADE_RDS to your Supabase Postgres URI"
    )


def connect():
    return psycopg2.connect(database_url())


def list_trading_dates(conn: Any, *, limit: int = 30) -> list[date]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT trading_date
            FROM universe_snapshot
            ORDER BY trading_date DESC
            LIMIT %s
            """,
            (limit,),
        )
        return [r[0] for r in (cur.fetchall() or [])]


def tickers_for_session(
    conn: Any,
    trading_date: date,
    *,
    universe_group: str | None = None,
) -> list[tuple[str, str]]:
    """Return [(ticker, universe_group), ...] for a session."""
    with conn.cursor() as cur:
        if universe_group in ("high", "low"):
            cur.execute(
                """
                SELECT ticker, universe_group
                FROM universe_snapshot
                WHERE trading_date = %s AND universe_group = %s
                ORDER BY ticker
                """,
                (trading_date, universe_group),
            )
        else:
            cur.execute(
                """
                SELECT ticker, universe_group
                FROM universe_snapshot
                WHERE trading_date = %s
                ORDER BY universe_group, ticker
                """,
                (trading_date,),
            )
        return [(str(t), str(g)) for t, g in (cur.fetchall() or [])]


def _to_float(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float, Decimal)):
        return float(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def universe_overview_for_session(
    conn: Any,
    trading_date: date,
    *,
    universe_group: str | None = None,
) -> list[dict[str, Any]]:
    """
    Summarize universe highs/lows tickers for a session alongside Form 4 filing activity.

    Powers the Phase 5 browseable Highs & Lows landing table.
    """
    group_clause = ""
    params: list[Any] = [trading_date]
    if universe_group in ("high", "low"):
        group_clause = "AND u.universe_group = %s"
        params.append(universe_group)

    sql = f"""
        SELECT
            u.ticker,
            u.universe_group,
            MAX(f.issuer_name) AS issuer_name,
            COUNT(DISTINCT f.accession_number)::bigint AS filings,
            COUNT(t.transaction_index)::bigint AS transactions,
            COUNT(*) FILTER (WHERE upper(trim(coalesce(t.transaction_code, ''))) = 'P')::bigint AS buys,
            COUNT(*) FILTER (WHERE upper(trim(coalesce(t.transaction_code, ''))) = 'S')::bigint AS sells,
            SUM(t.total_value) FILTER (WHERE upper(trim(coalesce(t.transaction_code, ''))) = 'P') AS buy_value,
            SUM(t.total_value) FILTER (WHERE upper(trim(coalesce(t.transaction_code, ''))) = 'S') AS sell_value,
            MAX(t.transaction_date) AS latest_tx_date
        FROM universe_snapshot u
        LEFT JOIN filing f
          ON f.parse_error IS NULL
         AND (
                (u.cik IS NOT NULL AND u.cik = f.issuer_cik)
             OR upper(trim(u.ticker)) = upper(trim(coalesce(f.issuer_ticker, '')))
         )
        LEFT JOIN form4_transaction t
          ON t.accession_number = f.accession_number
        WHERE u.trading_date = %s
          {group_clause}
        GROUP BY u.ticker, u.universe_group
        ORDER BY filings DESC, transactions DESC, u.ticker ASC
    """
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall() or []

    out: list[dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "ticker": str(r[0]),
                "list": str(r[1]),
                "issuer": str(r[2]).strip() if r[2] else None,
                "filings": int(r[3] or 0),
                "transactions": int(r[4] or 0),
                "buys (P)": int(r[5] or 0),
                "sells (S)": int(r[6] or 0),
                "buy_value": _to_float(r[7]),
                "sell_value": _to_float(r[8]),
                "latest_tx_date": r[9].isoformat() if r[9] else None,
            }
        )
    return out
