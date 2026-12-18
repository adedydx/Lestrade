from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from lestrade_rag.citations import accession_to_edgar_index_url
from lestrade_rag.router import QueryFilters


@dataclass(frozen=True)
class SqlSummary:
    total_matching_rows: int
    distinct_filings: int
    distinct_tickers: int
    distinct_insiders: int
    total_shares: float | None
    total_value: float | None
    min_tx_date: date | None
    max_tx_date: date | None


@dataclass(frozen=True)
class SqlTransactionRow:
    accession_number: str
    transaction_index: int
    document_type: str
    is_amendment: bool
    filing_date: date | None
    issuer_cik: str | None
    issuer_name: str | None
    issuer_ticker: str | None
    insider_name: str | None
    insider_title: str | None
    transaction_category: str
    security_title: str | None
    transaction_date: date | None
    transaction_code: str | None
    acquired_disposed_code: str | None
    shares: float | None
    price_per_share: float | None
    total_value: float | None
    direct_indirect: str | None
    edgar_url: str | None

    def to_display_dict(self) -> dict[str, Any]:
        return {
            "ticker": self.issuer_ticker,
            "tx_date": self.transaction_date.isoformat() if self.transaction_date else None,
            "filing_date": self.filing_date.isoformat() if self.filing_date else None,
            "insider": self.insider_name,
            "title": self.insider_title,
            "code": self.transaction_code,
            "A/D": self.acquired_disposed_code,
            "shares": self.shares,
            "price": self.price_per_share,
            "total_value": self.total_value,
            "doc": self.document_type,
            "accession": self.accession_number,
            "edgar_url": self.edgar_url,
        }


@dataclass(frozen=True)
class SqlQueryResult:
    summary: SqlSummary
    rows: list[SqlTransactionRow]
    filters: QueryFilters
    where_preview: str


_ORDER_BY_MAP: dict[str, str] = {
    "date_desc": "COALESCE(t.transaction_date, fr.filing_date) DESC NULLS LAST, t.total_value DESC NULLS LAST, f.accession_number DESC, t.transaction_index ASC",
    "date_asc": "COALESCE(t.transaction_date, fr.filing_date) ASC NULLS LAST, f.accession_number ASC, t.transaction_index ASC",
    "value_desc": "t.total_value DESC NULLS LAST, COALESCE(t.transaction_date, fr.filing_date) DESC NULLS LAST, f.accession_number DESC, t.transaction_index ASC",
    "shares_desc": "t.shares DESC NULLS LAST, COALESCE(t.transaction_date, fr.filing_date) DESC NULLS LAST, f.accession_number DESC, t.transaction_index ASC",
}


def _to_float(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float, Decimal)):
        return float(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def build_where_clause(filters: QueryFilters) -> tuple[str, list[Any]]:
    """
    Build a parameterized SQL WHERE clause against:
      form4_transaction t
      JOIN filing f ON f.accession_number = t.accession_number
      JOIN filing_raw fr ON fr.accession_number = f.accession_number
    """
    clauses: list[str] = ["f.parse_error IS NULL"]
    params: list[Any] = []

    if filters.ticker:
        clauses.append("upper(trim(coalesce(f.issuer_ticker, ''))) = %s")
        params.append(filters.ticker.strip().upper())

    if filters.trading_date is not None or filters.universe_group in ("high", "low"):
        sub_clauses: list[str] = [
            "((u.cik IS NOT NULL AND u.cik = f.issuer_cik) OR "
            "(u.ticker IS NOT NULL AND upper(trim(u.ticker)) = upper(trim(coalesce(f.issuer_ticker, '')))))"
        ]
        if filters.trading_date is not None:
            sub_clauses.append("u.trading_date = %s")
            params.append(filters.trading_date)
        if filters.universe_group in ("high", "low"):
            sub_clauses.append("u.universe_group = %s")
            params.append(filters.universe_group)
        clauses.append(f"EXISTS (SELECT 1 FROM universe_snapshot u WHERE {' AND '.join(sub_clauses)})")

    if filters.transaction_code:
        clauses.append("upper(trim(coalesce(t.transaction_code, ''))) = %s")
        params.append(filters.transaction_code.strip().upper())

    if filters.acquired_disposed:
        ad = filters.acquired_disposed.strip().upper()
        if ad == "P":
            ad = "A"
        elif ad == "S":
            ad = "D"
        clauses.append("upper(trim(coalesce(t.acquired_disposed_code, ''))) = %s")
        params.append(ad)

    if filters.min_value is not None:
        clauses.append("t.total_value >= %s")
        params.append(filters.min_value)

    if filters.max_value is not None:
        clauses.append("t.total_value <= %s")
        params.append(filters.max_value)

    if filters.min_shares is not None:
        clauses.append("t.shares >= %s")
        params.append(filters.min_shares)

    if filters.start_date is not None:
        clauses.append("COALESCE(t.transaction_date, fr.filing_date) >= %s")
        params.append(filters.start_date)

    if filters.end_date is not None:
        clauses.append("COALESCE(t.transaction_date, fr.filing_date) <= %s")
        params.append(filters.end_date)

    if filters.insider_name:
        clauses.append("f.insider_name ILIKE %s")
        params.append(f"%{filters.insider_name.strip()}%")

    if filters.insider_title:
        clauses.append("f.insider_title ILIKE %s")
        params.append(f"%{filters.insider_title.strip()}%")

    if filters.is_amendment is not None:
        clauses.append("f.is_amendment = %s")
        params.append(bool(filters.is_amendment))

    return " AND ".join(clauses), params


def run_structured_query(conn: Any, filters: QueryFilters) -> SqlQueryResult:
    """
    Execute exact aggregate summary + top-N detail query in Postgres.

    All predicates are parameterized; no dynamic SQL comes from user text.
    """
    where_sql, params = build_where_clause(filters)
    order_by = _ORDER_BY_MAP.get(filters.sort_by, _ORDER_BY_MAP["date_desc"])
    limit = max(1, min(int(filters.limit), 50))

    summary_sql = f"""
        SELECT
            COUNT(*)::bigint AS total_rows,
            COUNT(DISTINCT f.accession_number)::bigint AS distinct_filings,
            COUNT(DISTINCT upper(trim(f.issuer_ticker)))::bigint AS distinct_tickers,
            COUNT(DISTINCT coalesce(f.insider_cik, f.insider_name))::bigint AS distinct_insiders,
            SUM(t.shares) AS total_shares,
            SUM(t.total_value) AS total_value,
            MIN(t.transaction_date) AS min_tx_date,
            MAX(t.transaction_date) AS max_tx_date
        FROM form4_transaction t
        JOIN filing f ON f.accession_number = t.accession_number
        JOIN filing_raw fr ON fr.accession_number = f.accession_number
        WHERE {where_sql}
    """

    detail_sql = f"""
        SELECT
            f.accession_number,
            t.transaction_index,
            f.document_type,
            f.is_amendment,
            fr.filing_date,
            f.issuer_cik,
            f.issuer_name,
            f.issuer_ticker,
            f.insider_name,
            f.insider_title,
            t.transaction_category,
            t.security_title,
            t.transaction_date,
            t.transaction_code,
            t.acquired_disposed_code,
            t.shares,
            t.price_per_share,
            t.total_value,
            t.direct_indirect
        FROM form4_transaction t
        JOIN filing f ON f.accession_number = t.accession_number
        JOIN filing_raw fr ON fr.accession_number = f.accession_number
        WHERE {where_sql}
        ORDER BY {order_by}
        LIMIT %s
    """

    with conn.cursor() as cur:
        cur.execute(summary_sql, params)
        srow = cur.fetchone()
        summary = SqlSummary(
            total_matching_rows=int(srow[0] or 0) if srow else 0,
            distinct_filings=int(srow[1] or 0) if srow else 0,
            distinct_tickers=int(srow[2] or 0) if srow else 0,
            distinct_insiders=int(srow[3] or 0) if srow else 0,
            total_shares=_to_float(srow[4]) if srow else None,
            total_value=_to_float(srow[5]) if srow else None,
            min_tx_date=srow[6] if srow else None,
            max_tx_date=srow[7] if srow else None,
        )

        rows: list[SqlTransactionRow] = []
        if summary.total_matching_rows > 0:
            cur.execute(detail_sql, [*params, limit])
            for r in cur.fetchall() or []:
                acc = str(r[0])
                cik_s = str(r[5]).strip() if r[5] is not None else None
                rows.append(
                    SqlTransactionRow(
                        accession_number=acc,
                        transaction_index=int(r[1]),
                        document_type=str(r[2]),
                        is_amendment=bool(r[3]),
                        filing_date=r[4],
                        issuer_cik=cik_s,
                        issuer_name=str(r[6]).strip() if r[6] else None,
                        issuer_ticker=str(r[7]).strip() if r[7] else None,
                        insider_name=str(r[8]).strip() if r[8] else None,
                        insider_title=str(r[9]).strip() if r[9] else None,
                        transaction_category=str(r[10]),
                        security_title=str(r[11]).strip() if r[11] else None,
                        transaction_date=r[12],
                        transaction_code=str(r[13]).strip() if r[13] else None,
                        acquired_disposed_code=str(r[14]).strip() if r[14] else None,
                        shares=_to_float(r[15]),
                        price_per_share=_to_float(r[16]),
                        total_value=_to_float(r[17]),
                        direct_indirect=str(r[18]).strip() if r[18] else None,
                        edgar_url=accession_to_edgar_index_url(acc, cik_s),
                    )
                )

    return SqlQueryResult(
        summary=summary,
        rows=rows,
        filters=filters,
        where_preview=where_sql,
    )
