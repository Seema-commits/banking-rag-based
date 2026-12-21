from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    # LLM (Groq)
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    llm_temperature: float = 0.0

    # Embeddings (Hugging Face, runs locally)
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_device: str = "cpu"

    # Vector store (Chroma)
    chroma_dir: Path = BASE_DIR / "storage" / "chroma"
    collection_name: str = "documents"

    # Ingestion
    upload_dir: Path = BASE_DIR / "storage" / "uploads"
    registry_path: Path = BASE_DIR / "storage" / "documents.json"
    # Audit log of questions (PII-masked), answers and feedback, for the admin Insights tab.
    store_interactions: bool = True
    # "sqlite" (local file below; wiped on Cloud Run restarts) or "firestore" (permanent).
    storage_backend: str = "sqlite"
    interactions_db: Path = BASE_DIR / "storage" / "interactions.db"
    firestore_project: str = ""  # empty = the project the app runs in
    firestore_database: str = "(default)"
    firestore_collection: str = "interactions"
    interaction_retention_days: int = 90  # records are deleted after this; 0 = keep forever

    # Cloud Storage bucket where uploaded PDFs are kept, so they survive restarts. On startup
    # every PDF in the bucket is re-indexed. Empty = keep uploads only on the local disk.
    documents_bucket: str = ""
    chunk_size: int = 1000
    chunk_overlap: int = 200
    # Drop lines that repeat on most pages of a PDF (headers, footers, "Page N") before chunking,
    # so they don't add noise to every chunk.
    strip_repeated_lines: bool = True
    max_upload_mb: int = 25

    # Retrieval
    top_k: int = 4
    # "vector" (embeddings only) or "hybrid" (embeddings + BM25 keyword search, merged with
    # reciprocal rank fusion). Hybrid catches exact terms such as "closure", "Form 60", "CKYC".
    retrieval_mode: str = "hybrid"
    # If no chunk scores at least this (0 = unrelated, 1 = identical), the question gets the
    # "not found" answer without calling the LLM. Tuned for recall (eval: 0.15 keeps 100% of
    # real questions); the LLM grader handles the harder out-of-scope cases.
    relevance_threshold: float = 0.15
    max_history_messages: int = 10

    # Agent / self-correction (each LLM check adds one Groq call)
    self_correction: bool = True  # LLM grades retrieved chunks and decides: answer, retry or refuse
    grounding_check: bool = True  # LLM verifies the answer's claims against the sources
    max_query_rewrites: int = 1  # retries with a reworded search when the chunks don't answer
    max_regenerations: int = 1  # retries when the answer has unsupported claims
    # Model for the agent's internal checks (grading, rewriting, grounding check). A small fast
    # model makes these much quicker; the customer-facing answer always uses GROQ_MODEL.
    # Empty = use GROQ_MODEL for everything. If this model fails (for example the provider retires
    # it), checks fall back to GROQ_MODEL and the model is tried again after check_model_retry_seconds;
    # the Monitoring tab shows a warning while that's happening.
    check_model: str = "openai/gpt-oss-20b"
    check_model_retry_seconds: int = 600
    # Reasoning effort for checks on reasoning models (gpt-oss, qwen3): "low" is faster.
    check_reasoning_effort: str = "low"

    # Web search tool (Tavily): used only when the documents don't answer a banking question,
    # and only on these official sites. Active when enabled AND a TAVILY_API_KEY is set.
    web_search_enabled: bool = True
    tavily_api_key: str = ""
    web_search_domains: list[str] = ["rbi.org.in", "uidai.gov.in", "incometax.gov.in", "npci.org.in"]
    web_search_max_results: int = 4
    # Speed: with the web tool on, skip the query-rewrite retry and go straight to the web, and
    # don't re-grade web results (they come only from allowlisted sites and the answer is still
    # grounding-checked). Set these to true for the slower, more cautious path.
    rewrite_before_web: bool = False
    grade_web_results: bool = False

    # Server (used by run.py; Cloud Run and similar hosts set PORT for you)
    host: str = "127.0.0.1"
    port: int = 8731
    reload: bool = True  # auto-restart on code changes; the Docker image sets RELOAD=false
    # "text" for readable local logs, "json" for structured logs (Cloud Logging); Docker uses json.
    log_format: str = "text"

    # Built React app served by FastAPI at "/" when present (production/Docker).
    # In development the Vite dev server serves the frontend instead.
    static_dir: Path = BASE_DIR.parent / "frontend" / "dist"
    # PDFs indexed automatically at startup when the knowledge base is empty
    # (the Docker image points this at sample-docs/general). Empty = off.
    seed_docs_dir: Path | None = None

    # Answer cache: repeated questions (without earlier conversation) are answered instantly.
    # Cleared when documents change; an answer marked 👎 is removed.
    answer_cache_enabled: bool = True
    answer_cache_ttl_seconds: int = 6 * 60 * 60
    answer_cache_max_entries: int = 500

    # Stream the answer to the browser as it is written (the final, checked answer replaces it).
    stream_answer: bool = True

    # Example questions shown as clickable buttons on the empty chat screen and after a greeting.
    suggested_questions: list[str] = [
        "What documents do I need to open a bank account?",
        "How does Video KYC work?",
        "How often do I need to update my KYC?",
        "How do I complain if my bank doesn't solve a problem?",
    ]

    # What the assistant calls itself. It is a general banking guide, not a bank. Documents can carry
    # a bank tag (set when uploading): a question that names a bank is answered from that bank's
    # documents plus the general ones, with citations. For a bank with no documents the assistant
    # says so plainly and shares only the general rules.
    assistant_name: str = "Indian Banking Guide"
    extra_bank_names: list[str] = []  # bank names to recognise, on top of the built-in list

    # Abuse protection for the public chat endpoint (0 disables a limit).
    chat_requests_per_minute_per_ip: int = 10
    chat_requests_per_day: int = 500  # across all users, protects the Groq quota

    # Owner alerts: daily usage that triggers a warning (80% and 100%), for providers whose
    # billing Google Cloud can't see. Set them to your Groq / Tavily plan limits. 0 = off.
    daily_llm_token_warning: int = 300_000
    daily_web_search_warning: int = 30  # Tavily free tier: ~1,000 searches a month

    # Monitoring tab: answers slower than this are listed as slow; optional token prices (USD per
    # million tokens, from your Groq plan) to estimate LLM cost. 0 = don't estimate.
    slow_answer_ms: int = 10_000
    llm_cost_per_million_input_tokens: float = 0.0
    llm_cost_per_million_output_tokens: float = 0.0

    # Voice questions: the chat page's microphone records a short question, Groq Whisper turns it into
    # text, and the text is asked like a typed question (docs/voice-and-hindi.md). Audio is never stored.
    voice_enabled: bool = True
    whisper_model: str = "whisper-large-v3-turbo"
    voice_max_audio_kb: int = 2048  # about 30 seconds of speech is far below this
    voice_requests_per_minute_per_ip: int = 6
    # Words Whisper is told to expect, so "SBI" isn't heard as "SBA" and "KYC" as "case". Only names and terms.
    whisper_prompt: str = (
        "Indian banking: SBI, State Bank of India, HDFC Bank, ICICI Bank, Axis Bank, Punjab National Bank, "
        "Bank of Baroda, Kotak, RBI, KYC, Aadhaar, PAN, FD, RD, UPI, NEFT, RTGS, IMPS, savings account, "
        "net banking, cheque, EMI, interest rate."
    )
    spoken_summary_max_words: int = 45

    # MCP server at /mcp, so AI agents (Claude Desktop, Claude Code, ...) can use the knowledge base
    # (docs/mcp.md). Off unless a token is set; clients send it as "Authorization: Bearer <token>".
    mcp_token: str = ""
    mcp_requests_per_minute: int = 10  # all MCP clients together; the daily cap is shared with the chat

    # Security / API
    admin_api_key: str = ""
    # Extra allowed frontend origins, e.g. a deployed site. Any localhost port is always allowed.
    cors_origins: list[str] = []
    cors_origin_regex: str = r"http://(localhost|127\.0\.0\.1)(:\d+)?"


@lru_cache
def get_settings() -> Settings:
    return Settings()
