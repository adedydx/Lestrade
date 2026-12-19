from __future__ import annotations

import os


DEFAULT_EMBED_MODEL = "all-MiniLM-L6-v2"
DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_MODEL = "llama3.2"
DEFAULT_GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_N_RESULTS = 6
DEFAULT_MAX_QUERIES_PER_SESSION = 50


def chroma_persist_dir() -> str:
    from lestrade_embed.chroma_store import chroma_persist_dir as _embed_dir

    return _embed_dir()


def ollama_base_url() -> str:
    return (os.environ.get("LESTRADE_OLLAMA_BASE_URL") or DEFAULT_OLLAMA_HOST).strip().rstrip("/")


def ollama_model() -> str:
    return (os.environ.get("LESTRADE_OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL).strip()


def llm_api_key() -> str:
    for key in ("LESTRADE_LLM_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY"):
        val = (os.environ.get(key) or "").strip()
        if val:
            return val
    return ""


def llm_provider() -> str:
    """
    Return active LLM provider: ``"ollama"`` (local) or ``"openai_compat"`` (cloud).

    If ``LESTRADE_LLM_PROVIDER`` is unset, auto-selects ``"openai_compat"`` when
    an API key is configured, otherwise defaults to local ``"ollama"``.
    """
    raw = (os.environ.get("LESTRADE_LLM_PROVIDER") or "").strip().lower()
    if raw in ("ollama", "local"):
        return "ollama"
    if raw in ("openai_compat", "openai", "groq", "gemini", "openrouter", "cloud"):
        return "openai_compat"
    if llm_api_key():
        return "openai_compat"
    return "ollama"


def llm_base_url() -> str:
    explicit = (os.environ.get("LESTRADE_LLM_BASE_URL") or "").strip().rstrip("/")
    if explicit:
        return explicit
    if (os.environ.get("GROQ_API_KEY") or "").strip():
        return DEFAULT_GROQ_BASE_URL
    return DEFAULT_OPENAI_BASE_URL


def llm_model() -> str:
    explicit = (os.environ.get("LESTRADE_LLM_MODEL") or "").strip()
    if explicit:
        return explicit
    if llm_provider() == "ollama":
        return ollama_model()
    if (os.environ.get("GROQ_API_KEY") or "").strip():
        return DEFAULT_GROQ_MODEL
    return DEFAULT_OPENAI_MODEL


def vector_backend() -> str:
    """``"auto"`` | ``"chroma"`` | ``"pgvector"``."""
    raw = (os.environ.get("LESTRADE_VECTOR_BACKEND") or "auto").strip().lower()
    if raw in ("chroma", "pgvector", "auto"):
        return raw
    return "auto"


def embed_model_id() -> str:
    return (os.environ.get("LESTRADE_RAG_EMBED_MODEL") or DEFAULT_EMBED_MODEL).strip()


def n_results() -> int:
    raw = (os.environ.get("LESTRADE_RAG_N_RESULTS") or str(DEFAULT_N_RESULTS)).strip()
    try:
        n = int(raw)
    except ValueError:
        n = DEFAULT_N_RESULTS
    return max(1, min(n, 20))


def app_password() -> str:
    """Optional shared password to protect a public Streamlit URL."""
    return (os.environ.get("LESTRADE_APP_PASSWORD") or "").strip()


def max_queries_per_session() -> int:
    raw = (
        os.environ.get("LESTRADE_MAX_QUERIES_PER_SESSION")
        or str(DEFAULT_MAX_QUERIES_PER_SESSION)
    ).strip()
    try:
        n = int(raw)
    except ValueError:
        n = DEFAULT_MAX_QUERIES_PER_SESSION
    return max(1, min(n, 500))
