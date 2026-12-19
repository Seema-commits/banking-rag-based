import json
import logging
from contextlib import asynccontextmanager

import shutil
import time
import uuid

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from app import mcp_server
from app.api import admin, chat, voice
from app.config import get_settings
from app.observability import configure_logging, log_event
from app.rag import doc_storage, registry
from app.rag.ingestion import ingest_pdf
from app.rag.vectorstore import get_vectorstore

configure_logging(get_settings().log_format)
logger = logging.getLogger(__name__)


def restore_saved_documents() -> None:
    """Re-index PDFs kept in Cloud Storage (DOCUMENTS_BUCKET) that aren't indexed yet.

    Cloud Run's disk is wiped on restart; the PDFs in the bucket are the permanent copy.
    """
    if not doc_storage.enabled():
        return
    settings = get_settings()
    start = time.perf_counter()
    indexed = {d.id for d in registry.list_documents()}
    try:
        saved = doc_storage.list_saved()
    except Exception:
        logger.exception("Could not list saved documents in %s", settings.documents_bucket)
        return
    restored = chunks = 0
    for doc in saved:
        if doc.doc_id in indexed:
            continue
        dest = settings.upload_dir / f"{doc.doc_id}.pdf"
        try:
            doc_storage.download(doc.doc_id, dest)
            record = ingest_pdf(dest, doc.doc_id, doc.filename, uploaded_at=doc.uploaded_at,
                                bank=doc.bank, source_url=doc.source_url, doc_date=doc.doc_date)
            restored, chunks = restored + 1, chunks + record.chunks
        except Exception:
            dest.unlink(missing_ok=True)
            logger.exception("Failed to restore %s", doc.filename)
    log_event(logger, "documents_restored", documents=restored, chunks=chunks, saved=len(saved),
              duration_ms=round((time.perf_counter() - start) * 1000))


def _seed_tags(folder) -> dict[str, dict[str, str]]:
    """Optional <folder>/sources.json: {"file.pdf": {"bank": "...", "source_url": "...", "doc_date": "..."}}."""
    path = folder / "sources.json"
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        allowed = ("bank", "source_url", "doc_date")
        return {name: {k: str(v) for k, v in tags.items() if k in allowed} for name, tags in raw.items()}
    except (ValueError, AttributeError):
        logger.exception("Could not read %s", path)
        return {}


def seed_documents() -> None:
    """Index the sample PDFs in SEED_DOCS_DIR that aren't indexed yet (matched by filename).

    Cloud Run's disk is wiped on every restart, so the demo documents are re-indexed each time a
    new instance starts. Admin uploads are kept separately (see restore_saved_documents).
    """
    settings = get_settings()
    folder = settings.seed_docs_dir
    if not folder:
        return
    pdfs = sorted(folder.glob("*.pdf")) if folder.is_dir() else []
    if not pdfs:
        logger.warning("SEED_DOCS_DIR %s has no PDFs", folder)
        return
    present = {d.filename for d in registry.list_documents()}
    tags = _seed_tags(folder)
    start = time.perf_counter()
    seeded = chunks = 0
    for pdf in pdfs:
        if pdf.name in present:
            continue
        doc_id = uuid.uuid4().hex
        dest = settings.upload_dir / f"{doc_id}.pdf"
        shutil.copy(pdf, dest)
        try:
            record = ingest_pdf(dest, doc_id, pdf.name, **tags.get(pdf.name, {}))
            seeded, chunks = seeded + 1, chunks + record.chunks
            logger.info("Seeded %s (%d chunks)", pdf.name, record.chunks)
        except Exception:
            dest.unlink(missing_ok=True)
            logger.exception("Failed to seed %s", pdf.name)
    if seeded:
        log_event(logger, "seed", documents=seeded, chunks=chunks,
                  duration_ms=round((time.perf_counter() - start) * 1000))


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    if not settings.groq_api_key:
        logger.warning("GROQ_API_KEY is not set; /api/chat will return 503")
    if not settings.admin_api_key:
        logger.warning("ADMIN_API_KEY is not set; admin endpoints are disabled")
    # Load the embedding model and open Chroma up front, so the first request isn't slow.
    # The first run downloads the model from Hugging Face.
    logger.info("Loading embedding model %s ...", settings.embedding_model)
    start = time.perf_counter()
    await run_in_threadpool(get_vectorstore)
    await run_in_threadpool(restore_saved_documents)
    await run_in_threadpool(seed_documents)
    log_event(logger, "startup", duration_ms=round((time.perf_counter() - start) * 1000),
              embedding_model=settings.embedding_model, llm_model=settings.groq_model,
              top_k=settings.top_k, relevance_threshold=settings.relevance_threshold,
              documents=len(registry.list_documents()), storage=settings.storage_backend,
              documents_bucket=bool(settings.documents_bucket))
    if settings.mcp_token:
        logger.info("MCP server enabled at %s", mcp_server.PATH)
    logger.info("Ready")
    async with mcp_server.session_manager():  # the /mcp endpoint needs this running
        yield


app = FastAPI(title="RAG Chatbot API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_origin_regex=get_settings().cors_origin_regex,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def cache_headers(request, call_next):
    """Browsers must re-check the page after a deploy, or they keep showing the old app.

    Vite gives built JS/CSS files a content hash in their name (assets/index-3f2a.js), so those
    can be cached for good; index.html and everything else is re-validated on every visit (a
    cheap 304 when nothing changed).
    """
    response = await call_next(request)
    path = request.url.path
    if (request.method == "GET" and not path.startswith(("/api", mcp_server.PATH))
            and "cache-control" not in response.headers):
        response.headers["Cache-Control"] = (
            "public, max-age=31536000, immutable" if path.startswith("/assets/") else "no-cache")
    return response


app.include_router(chat.router)
app.include_router(admin.router)
app.include_router(voice.router)
# MCP server for AI agents (docs/mcp.md); answers 404 unless MCP_TOKEN is set.
app.router.routes.extend(mcp_server.build_routes())


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


# Serve the built React app (frontend/dist) at "/" when it exists. Registered last so the
# /api routes above take priority. In development, Vite serves the frontend instead.
if get_settings().static_dir.is_dir():
    app.mount("/", StaticFiles(directory=get_settings().static_dir, html=True), name="frontend")
