"""Phase 4 — Hybrid SQL (Postgres) + MiniLM retrieval + Ollama chat (local, low cost)."""

from lestrade_rag.chat import RagAnswer, answer_question
from lestrade_rag.retrieve import retrieve
from lestrade_rag.router import QueryFilters, RouteDecision, route_question

__all__ = [
    "QueryFilters",
    "RagAnswer",
    "RouteDecision",
    "answer_question",
    "retrieve",
    "route_question",
]
