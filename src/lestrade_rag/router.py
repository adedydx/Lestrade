from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Literal

RouteType = Literal["sql", "rag"]
RoutingMode = Literal["auto", "sql", "rag"]
SortBy = Literal["date_desc", "date_asc", "value_desc", "shares_desc"]


@dataclass(frozen=True)
class QueryFilters:
    """Structured filters shared between SQL queries, vector metadata, and follow-up turns."""

    ticker: str | None = None
    trading_date: date | None = None
    universe_group: str | None = None  # "high" | "low"
    transaction_code: str | None = None  # "P", "S", "M", "A", "G", etc.
    acquired_disposed: str | None = None  # "A" | "D"
    min_value: float | None = None
    max_value: float | None = None
    min_shares: float | None = None
    start_date: date | None = None
    end_date: date | None = None
    insider_name: str | None = None
    insider_title: str | None = None
    is_amendment: bool | None = None
    sort_by: SortBy = "date_desc"
    limit: int = 20

    def active_summary(self) -> dict[str, object]:
        out: dict[str, object] = {}
        if self.ticker:
            out["ticker"] = self.ticker
        if self.trading_date:
            out["trading_date"] = self.trading_date.isoformat()
        if self.universe_group:
            out["universe_group"] = self.universe_group
        if self.transaction_code:
            out["transaction_code"] = self.transaction_code
        if self.acquired_disposed:
            out["acquired_disposed"] = self.acquired_disposed
        if self.min_value is not None:
            out["min_value"] = self.min_value
        if self.max_value is not None:
            out["max_value"] = self.max_value
        if self.min_shares is not None:
            out["min_shares"] = self.min_shares
        if self.start_date:
            out["start_date"] = self.start_date.isoformat()
        if self.end_date:
            out["end_date"] = self.end_date.isoformat()
        if self.insider_name:
            out["insider_name"] = self.insider_name
        if self.insider_title:
            out["insider_title"] = self.insider_title
        if self.is_amendment is not None:
            out["is_amendment"] = self.is_amendment
        if self.sort_by != "date_desc":
            out["sort_by"] = self.sort_by
        return out


@dataclass(frozen=True)
class RouteDecision:
    route: RouteType
    reason: str
    filters: QueryFilters
    is_followup: bool = False


_TICKER_STOPWORDS = frozenset(
    {
        "A", "I", "AM", "AN", "AS", "AT", "BE", "BY", "DO", "GO", "IF", "IN", "IS",
        "IT", "ME", "MY", "NO", "OF", "ON", "OR", "SO", "TO", "UP", "US", "WE",
        "ALL", "AND", "ANY", "ARE", "AVG", "BIG", "BUT", "BUY", "CAN", "CEO", "CFO",
        "COO", "CTO", "DAY", "DID", "END", "ETF", "EVP", "FOR", "GET", "HAS", "HAD",
        "HER", "HIM", "HIS", "HOW", "IPO", "ITS", "LET", "LLM", "LOW", "MAX", "MIN",
        "NEW", "NOT", "NOW", "OFF", "OLD", "ONE", "OUR", "OUT", "OWN", "PER", "PUT",
        "RAG", "RUN", "SEC", "SEE", "SET", "SHE", "SQL", "SUM", "SVP", "THE", "TOP",
        "TWO", "USD", "USE", "WAS", "WAY", "WHO", "WHY", "YES", "YET", "YOU",
        "BUYS", "DATA", "DATE", "DAYS", "FORM", "FROM", "HAVE", "HIGH", "JUST",
        "LAST", "LIST", "LOWS", "MORE", "MOST", "ONLY", "OVER", "PAST", "RANK",
        "SALE", "SELL", "SHOW", "SOME", "THAN", "THAT", "THEM", "THEY", "THIS",
        "TIME", "WEEK", "WHAT", "WHEN", "WITH", "YEAR", "HIGHS", "SALES", "SELLS",
        "SHARE", "SINCE", "STOCK", "TOTAL", "TRADE", "UNDER", "VALUE", "WHERE",
        "WHICH", "ABOVE", "AFTER", "BELOW", "COUNT", "FILED", "LARGE", "MONTH",
    }
)

_RE_MONEY_MIN = re.compile(
    r"(?:over|above|greater\s+than|more\s+than|at\s+least|exceeding|>=|>)\s*"
    r"\$?\s*(\d+(?:,\d{3})*(?:\.\d+)?)\s*(k|m|b|thousand|million|billion)?\b",
    re.IGNORECASE,
)
_RE_MONEY_MAX = re.compile(
    r"(?:under|below|less\s+than|at\s+most|<=|<)\s*"
    r"\$?\s*(\d+(?:,\d{3})*(?:\.\d+)?)\s*(k|m|b|thousand|million|billion)?\b",
    re.IGNORECASE,
)
_RE_SHARES_MIN = re.compile(
    r"(?:over|above|greater\s+than|more\s+than|at\s+least|>=|>)\s*"
    r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*(k|m|thousand|million)?\s+shares?\b",
    re.IGNORECASE,
)
_RE_TOP_N = re.compile(
    r"\b(?:top|largest|biggest|highest|most\s+recent|latest|first|last)\s+(\d{1,3})\b",
    re.IGNORECASE,
)
_RE_LAST_N_PERIOD = re.compile(
    r"\b(?:last|past)\s+(\d{1,3})\s+(day|days|week|weeks|month|months|year|years)\b",
    re.IGNORECASE,
)
_RE_BETWEEN_DATES = re.compile(
    r"\bbetween\s+(\d{4}-\d{2}-\d{2})\s+and\s+(\d{4}-\d{2}-\d{2})\b",
    re.IGNORECASE,
)
_RE_SINCE_DATE = re.compile(
    r"\b(?:since|from|after)\s+(\d{4}-\d{2}-\d{2})\b",
    re.IGNORECASE,
)
_RE_BEFORE_DATE = re.compile(
    r"\b(?:before|until|through|to)\s+(\d{4}-\d{2}-\d{2})\b",
    re.IGNORECASE,
)
_RE_DOLLAR_TICKER = re.compile(r"\$([A-Z][A-Z0-9.\-]{0,5})\b")
_RE_LABELED_TICKER = re.compile(
    r"\b(?:ticker|symbol|stock)\s+([A-Z][A-Z0-9.\-]{0,5})\b"
)
_RE_PREP_TICKER = re.compile(
    r"\b(?:for|at|in|of|on)\s+([A-Z]{2,5})\b"
)

_RE_AGGREGATION = re.compile(
    r"\b(how\s+many|count|number\s+of|total\s+(?:value|shares|dollar|amount|buys|sales|purchases|filings|transactions)|"
    r"sum\s+of|average|avg\b|mean\b|largest|biggest|highest|smallest|lowest|top\s+\d+|"
    r"rank(?:ed|ing)?|most\s+(?:shares|active|valuable|bought|sold)|net\s+(?:buy|buying|sell|selling)|"
    r"breakdown|group\s+by|by\s+ticker|by\s+insider)\b",
    re.IGNORECASE,
)
_RE_EXHAUSTIVE = re.compile(
    r"\b(list\s+all|show\s+all|all\s+(?:buys|purchases|sales|sells|filings|transactions|amendments|insider)|"
    r"every\s+(?:filing|transaction|buy|sale|purchase)|latest\s+(?:\d+\s+)?(?:filings|transactions|buys|sales|purchases)|"
    r"most\s+recent\s+(?:\d+\s+)?(?:filings|transactions|buys|sales|purchases))\b",
    re.IGNORECASE,
)
_RE_FOLLOWUP_LEAD = re.compile(
    r"^\s*(?:only|just|now|also|instead|and\b|or\b|what\s+about|how\s+about|"
    r"filter(?:\s+to|\s+by)?|narrow(?:\s+to)?|limit(?:\s+to)?|same\s+(?:for|but)|"
    r"show\s+only|exclude|switch\s+to|change\s+to)\b",
    re.IGNORECASE,
)


def _scale_number(raw_num: str, suffix: str | None) -> float:
    val = float(raw_num.replace(",", ""))
    s = (suffix or "").strip().lower()
    if s in ("k", "thousand"):
        return val * 1_000.0
    if s in ("m", "million"):
        return val * 1_000_000.0
    if s in ("b", "billion"):
        return val * 1_000_000_000.0
    return val


def _is_money_match(question: str, match: re.Match[str]) -> bool:
    """Confirm a numeric threshold refers to dollars rather than shares/days."""
    segment = match.group(0)
    tail = question[match.end() : match.end() + 18].lower()
    if re.match(r"^\s*(?:shares?|days?|weeks?|months?|years?|filings?|transactions?)\b", tail):
        return False
    if "$" in segment:
        return True
    if re.match(r"^\s*(?:dollars?|usd)\b", tail):
        return True
    # Suffixes like 1M / 500k when not followed by "shares" indicate dollar value.
    if match.group(2):
        return True
    return False


def _extract_ticker(question: str, known_tickers: set[str] | None = None) -> str | None:
    m = _RE_DOLLAR_TICKER.search(question)
    if m:
        cand = m.group(1).upper()
        if cand not in _TICKER_STOPWORDS:
            return cand

    m = _RE_LABELED_TICKER.search(question)
    if m:
        cand = m.group(1).upper()
        if cand not in _TICKER_STOPWORDS:
            return cand

    if known_tickers:
        upper_known = {t.strip().upper() for t in known_tickers if t and t.strip()}
        for tok in re.findall(r"\b[A-Z][A-Z0-9.\-]{0,5}\b", question):
            if tok in upper_known and tok not in _TICKER_STOPWORDS:
                return tok

    m = _RE_PREP_TICKER.search(question)
    if m:
        cand = m.group(1).upper()
        if cand not in _TICKER_STOPWORDS:
            return cand

    return None


def extract_filters(
    question: str,
    *,
    reference_date: date | None = None,
    known_tickers: set[str] | None = None,
) -> QueryFilters:
    """Parse structured filters and ranking cues from a natural-language question."""
    q = (question or "").strip()
    ql = q.lower()
    ref = reference_date or date.today()

    ticker = _extract_ticker(q, known_tickers=known_tickers)

    # Universe group
    universe_group: str | None = None
    if re.search(r"\b(highs?\s+list|new\s+highs?|3-?month\s+highs?)\b", ql):
        universe_group = "high"
    elif re.search(r"\b(lows?\s+list|new\s+lows?|3-?month\s+lows?)\b", ql):
        universe_group = "low"

    # Transaction code vs acquired/disposed side
    transaction_code: str | None = None
    acquired_disposed: str | None = None
    has_buy = bool(re.search(r"\b(open[- ]market\s+purchases?|purchases?|bought|buys?|buying|buyers?)\b", ql))
    has_sell = bool(re.search(r"\b(open[- ]market\s+sales?|sales?|sold|sells?|selling|sellers?)\b", ql))
    has_exercise = bool(re.search(r"\b(option\s+exercises?|exercised\s+options?|exercises?)\b", ql))
    has_grant = bool(re.search(r"\b(grants?|awards?|rsus?)\b", ql))
    has_gift = bool(re.search(r"\b(gifts?|gifted)\b", ql))

    if has_buy and not has_sell:
        transaction_code = "P"
    elif has_sell and not has_buy:
        transaction_code = "S"
    elif has_exercise and not (has_buy or has_sell):
        transaction_code = "M"
    elif has_grant and not (has_buy or has_sell):
        transaction_code = "A"
    elif has_gift and not (has_buy or has_sell):
        transaction_code = "G"
    elif re.search(r"\b(acquisitions?|acquired)\b", ql) and not re.search(r"\b(dispositions?|disposed)\b", ql):
        acquired_disposed = "A"
    elif re.search(r"\b(dispositions?|disposed)\b", ql) and not re.search(r"\b(acquisitions?|acquired)\b", ql):
        acquired_disposed = "D"

    # Share threshold first so money parser won't confuse it
    min_shares: float | None = None
    ms = _RE_SHARES_MIN.search(q)
    if ms:
        min_shares = _scale_number(ms.group(1), ms.group(2))

    min_value: float | None = None
    for mm in _RE_MONEY_MIN.finditer(q):
        if _is_money_match(q, mm):
            min_value = _scale_number(mm.group(1), mm.group(2))
            break

    max_value: float | None = None
    for mx in _RE_MONEY_MAX.finditer(q):
        if _is_money_match(q, mx):
            max_value = _scale_number(mx.group(1), mx.group(2))
            break

    # Date window
    start_date: date | None = None
    end_date: date | None = None
    mb = _RE_BETWEEN_DATES.search(q)
    if mb:
        try:
            start_date = date.fromisoformat(mb.group(1))
            end_date = date.fromisoformat(mb.group(2))
        except ValueError:
            pass
    else:
        msince = _RE_SINCE_DATE.search(q)
        if msince:
            try:
                start_date = date.fromisoformat(msince.group(1))
            except ValueError:
                pass
        mbefore = _RE_BEFORE_DATE.search(q)
        if mbefore:
            try:
                end_date = date.fromisoformat(mbefore.group(1))
            except ValueError:
                pass
        mp = _RE_LAST_N_PERIOD.search(ql)
        if mp and start_date is None:
            n_val = int(mp.group(1))
            unit = mp.group(2).rstrip("s")
            days = {"day": 1, "week": 7, "month": 30, "year": 365}[unit] * n_val
            start_date = ref - timedelta(days=days)
            end_date = ref

    # Insider role / title
    insider_title: str | None = None
    if re.search(r"\b(ceo|chief\s+executive)\b", ql):
        insider_title = "CEO"
    elif re.search(r"\b(cfo|chief\s+financial)\b", ql):
        insider_title = "CFO"
    elif re.search(r"\b(coo|chief\s+operating)\b", ql):
        insider_title = "COO"
    elif re.search(r"\b(cto|chief\s+technology)\b", ql):
        insider_title = "CTO"
    elif re.search(r"\bdirectors?\b", ql):
        insider_title = "Director"
    elif re.search(r"\bpresidents?\b", ql):
        insider_title = "President"
    elif re.search(r"\b10%\s*owners?\b", ql):
        insider_title = "10%"

    # Form 4/A amendments
    is_amendment: bool | None = None
    if re.search(r"\b(4/a|amendments?|amended)\b", ql):
        is_amendment = True

    # Sort & limit
    sort_by: SortBy = "date_desc"
    if re.search(r"\b(largest|biggest|highest\s+value|most\s+valuable|top\s+\d+\s+.*(?:value|buys?|sales?|purchases?|trades?|transactions?))\b", ql):
        sort_by = "value_desc"
    elif re.search(r"\b(most\s+shares|largest\s+share)\b", ql):
        sort_by = "shares_desc"
    elif re.search(r"\b(oldest|earliest)\b", ql):
        sort_by = "date_asc"

    limit = 20
    mt = _RE_TOP_N.search(ql)
    if mt:
        limit = max(1, min(int(mt.group(1)), 50))
        # "top 5" without "recent/latest" implies value ranking unless shares were requested
        lead = mt.group(0).lower()
        if any(w in lead for w in ("top", "largest", "biggest", "highest")) and sort_by == "date_desc":
            sort_by = "value_desc"

    return QueryFilters(
        ticker=ticker,
        universe_group=universe_group,
        transaction_code=transaction_code,
        acquired_disposed=acquired_disposed,
        min_value=min_value,
        max_value=max_value,
        min_shares=min_shares,
        start_date=start_date,
        end_date=end_date,
        insider_title=insider_title,
        is_amendment=is_amendment,
        sort_by=sort_by,
        limit=limit,
    )


def is_followup_question(question: str) -> bool:
    """True when the prompt looks like a refinement on the prior turn's filters."""
    q = (question or "").strip()
    if not q:
        return False
    if _RE_FOLLOWUP_LEAD.search(q):
        return True
    # Very short filter fragments like "over $1M" or "under 50k" or "last 30 days"
    words = q.split()
    if len(words) <= 4 and (
        _RE_MONEY_MIN.search(q)
        or _RE_MONEY_MAX.search(q)
        or _RE_SHARES_MIN.search(q)
        or _RE_LAST_N_PERIOD.search(q)
    ):
        return True
    return False


def merge_filters(
    *,
    ui_filters: QueryFilters | None,
    parsed_filters: QueryFilters,
    prior_filters: QueryFilters | None,
    is_followup: bool,
) -> QueryFilters:
    """
    Combine sidebar UI filters, prior turn state (on follow-ups), and parsed prompt cues.

    Precedence:
    - Explicit sidebar UI filters always win over prior turn state.
    - Explicit cues parsed from the new prompt override prior turn state (and fill unset UI filters).
    - Switching transaction_code clears conflicting acquired_disposed (and vice versa).
    """
    base = prior_filters if (is_followup and prior_filters is not None) else QueryFilters()
    ui = ui_filters or QueryFilters()

    ticker = parsed_filters.ticker or ui.ticker or base.ticker
    trading_date = ui.trading_date or base.trading_date
    universe_group = parsed_filters.universe_group or ui.universe_group or base.universe_group

    transaction_code = base.transaction_code
    acquired_disposed = base.acquired_disposed
    if ui.transaction_code is not None:
        transaction_code = ui.transaction_code
        acquired_disposed = None
    elif ui.acquired_disposed is not None:
        acquired_disposed = ui.acquired_disposed
        transaction_code = None

    if parsed_filters.transaction_code is not None:
        transaction_code = parsed_filters.transaction_code
        acquired_disposed = None
    elif parsed_filters.acquired_disposed is not None:
        acquired_disposed = parsed_filters.acquired_disposed
        transaction_code = None

    min_value = parsed_filters.min_value if parsed_filters.min_value is not None else (
        ui.min_value if ui.min_value is not None else base.min_value
    )
    max_value = parsed_filters.max_value if parsed_filters.max_value is not None else (
        ui.max_value if ui.max_value is not None else base.max_value
    )
    min_shares = parsed_filters.min_shares if parsed_filters.min_shares is not None else (
        ui.min_shares if ui.min_shares is not None else base.min_shares
    )
    start_date = parsed_filters.start_date or ui.start_date or base.start_date
    end_date = parsed_filters.end_date or ui.end_date or base.end_date
    insider_name = parsed_filters.insider_name or ui.insider_name or base.insider_name
    insider_title = parsed_filters.insider_title or ui.insider_title or base.insider_title
    is_amendment = (
        parsed_filters.is_amendment
        if parsed_filters.is_amendment is not None
        else (ui.is_amendment if ui.is_amendment is not None else base.is_amendment)
    )

    sort_by = parsed_filters.sort_by
    if sort_by == "date_desc" and is_followup and base.sort_by != "date_desc":
        sort_by = base.sort_by

    limit = parsed_filters.limit
    if limit == 20 and ui.limit != 20:
        limit = ui.limit
    elif limit == 20 and is_followup and base.limit != 20:
        limit = base.limit

    return replace(
        QueryFilters(),
        ticker=ticker,
        trading_date=trading_date,
        universe_group=universe_group,
        transaction_code=transaction_code,
        acquired_disposed=acquired_disposed,
        min_value=min_value,
        max_value=max_value,
        min_shares=min_shares,
        start_date=start_date,
        end_date=end_date,
        insider_name=insider_name,
        insider_title=insider_title,
        is_amendment=is_amendment,
        sort_by=sort_by,
        limit=limit,
    )


def route_question(
    question: str,
    *,
    ui_filters: QueryFilters | None = None,
    prior_filters: QueryFilters | None = None,
    prior_route: RouteType | None = None,
    mode: RoutingMode = "auto",
    reference_date: date | None = None,
    known_tickers: set[str] | None = None,
) -> RouteDecision:
    """
    Decide whether to answer via structured SQL (Postgres) or semantic RAG (Chroma).

    Rules (mode="auto"):
    - SQL: numeric thresholds, aggregations/counts/rankings, exhaustive listings,
      explicit date ranges, universe_group membership (Option 3 per PHASE3_ARCHITECTURE),
      or follow-up refinements to a structured query.
    - RAG: fuzzy / qualitative / narrative questions.
    """
    q = (question or "").strip()
    followup = is_followup_question(q) and prior_filters is not None
    parsed = extract_filters(q, reference_date=reference_date, known_tickers=known_tickers)
    merged = merge_filters(
        ui_filters=ui_filters,
        parsed_filters=parsed,
        prior_filters=prior_filters,
        is_followup=followup,
    )

    if mode == "sql":
        return RouteDecision(
            route="sql",
            reason="Manual override: SQL",
            filters=merged,
            is_followup=followup,
        )
    if mode == "rag":
        return RouteDecision(
            route="rag",
            reason="Manual override: RAG",
            filters=merged,
            is_followup=followup,
        )

    reasons: list[str] = []
    if merged.min_value is not None or merged.max_value is not None:
        reasons.append("dollar value threshold")
    if merged.min_shares is not None:
        reasons.append("share count threshold")
    if _RE_AGGREGATION.search(q):
        reasons.append("aggregation / ranking")
    if _RE_EXHAUSTIVE.search(q):
        reasons.append("exhaustive listing")
    if merged.start_date is not None or merged.end_date is not None:
        reasons.append("date range filter")
    if merged.universe_group in ("high", "low"):
        reasons.append(f"universe '{merged.universe_group}' membership (SQL)")
    if followup and prior_route == "sql":
        reasons.append("follow-up on structured query")

    if reasons:
        return RouteDecision(
            route="sql",
            reason=" + ".join(reasons),
            filters=merged,
            is_followup=followup,
        )

    return RouteDecision(
        route="rag",
        reason="semantic / narrative retrieval",
        filters=merged,
        is_followup=followup,
    )
