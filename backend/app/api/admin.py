import json
import logging
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field

from app.api.deps import require_admin
from app.config import get_settings
from app.insights import monitoring as monitor
from app.insights import store
from app.rag import answer_cache
from app.observability import log_event
from app.rag import doc_storage, registry
from app.rag.ingestion import IngestionError, delete_document, ingest_pdf
from app.rag.registry import DocumentRecord

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)]
)


class FailedUpload(BaseModel):
    filename: str
    error: str


class UploadResult(BaseModel):
    uploaded: list[DocumentRecord]
    failed: list[FailedUpload]


@router.get("/verify")
def verify() -> dict:
    """Lets the frontend check an admin key."""
    return {"ok": True}


@router.get("/documents", response_model=list[DocumentRecord])
def list_documents() -> list[DocumentRecord]:
    return registry.list_documents()


def _save_upload(file: UploadFile, dest: Path, max_bytes: int) -> None:
    size = 0
    with dest.open("wb") as out:
        while chunk := file.file.read(1024 * 1024):
            size += len(chunk)
            if size > max_bytes:
                raise IngestionError(f"File exceeds {max_bytes // (1024 * 1024)} MB limit")
            out.write(chunk)
    if size == 0:
        raise IngestionError("File is empty")


# Sync endpoint: FastAPI runs it in a worker thread, so CPU-heavy
# embedding doesn't block the event loop.
@router.post("/documents", response_model=UploadResult)
def upload_documents(
    files: list[UploadFile] = File(...),
    bank: str = Form("", max_length=80),
    source_url: str = Form("", max_length=500),
    doc_date: str = Form("", max_length=40),
) -> UploadResult:
    """Index PDFs. bank (empty = general guidance for all banks), source_url and doc_date apply to
    every file in this upload and appear in the answers' citations."""
    settings = get_settings()
    bank, source_url, doc_date = bank.strip(), source_url.strip(), doc_date.strip()
    if source_url and not source_url.lower().startswith(("http://", "https://")):
        raise HTTPException(422, "The source link must start with http:// or https://")
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    max_bytes = settings.max_upload_mb * 1024 * 1024

    result = UploadResult(uploaded=[], failed=[])
    for file in files:
        filename = Path(file.filename or "document.pdf").name
        if not filename.lower().endswith(".pdf"):
            result.failed.append(FailedUpload(filename=filename, error="Only PDF files are supported"))
            continue

        doc_id = uuid.uuid4().hex
        dest = settings.upload_dir / f"{doc_id}.pdf"
        started = time.perf_counter()
        try:
            _save_upload(file, dest, max_bytes)
            record = ingest_pdf(dest, doc_id, filename, bank=bank, source_url=source_url, doc_date=doc_date)
            if doc_storage.enabled():
                try:
                    doc_storage.save(doc_id, dest, filename, record.bank, source_url, doc_date)  # keep across restarts
                except Exception:
                    delete_document(record)  # don't keep a document that would vanish on restart
                    raise IngestionError("Could not save the file to permanent storage. Please try again.")
            result.uploaded.append(record)
            log_event(logger, "document_indexed", pages=record.pages, chunks=record.chunks,
                      size_kb=round(dest.stat().st_size / 1024),
                      duration_ms=round((time.perf_counter() - started) * 1000))
        except IngestionError as exc:
            dest.unlink(missing_ok=True)
            result.failed.append(FailedUpload(filename=filename, error=str(exc)))
            log_event(logger, "document_rejected", level=logging.WARNING, reason=str(exc))
        except Exception:
            dest.unlink(missing_ok=True)
            logger.exception("Failed to ingest %s", filename)
            result.failed.append(FailedUpload(filename=filename, error="Unexpected error while indexing"))
    return result


@router.delete("/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_document(doc_id: str) -> None:
    record = registry.get_document(doc_id)
    if record is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    if doc_storage.enabled():
        doc_storage.delete(doc_id)
    delete_document(record)


@router.get("/insights")
def get_insights() -> dict:
    """Usage, answer rate, feedback, unanswered questions and downvoted answers."""
    return store.insights()


@router.get("/insights/eval-candidates", response_class=PlainTextResponse)
def export_eval_candidates() -> PlainTextResponse:
    """Unanswered and downvoted questions as JSON lines, ready to label for eval/questions.jsonl."""
    lines = "\n".join(json.dumps(c, ensure_ascii=False) for c in store.eval_candidates())
    return PlainTextResponse(
        lines + ("\n" if lines else ""),
        media_type="application/x-ndjson",
        headers={"Content-Disposition": 'attachment; filename="eval-candidates.jsonl"'},
    )


@router.get("/monitoring")
def get_monitoring(hours: int = Query(24, ge=1, le=24 * 90), show_hidden: bool = False) -> dict:
    """Owner dashboard: health, trends, time per step, problems and suggested fixes."""
    return monitor.monitoring(hours, show_hidden)


class MarkRequest(BaseModel):
    """Which records (ids and/or a whole conversation) and what to set. Omitted flags are unchanged."""

    ids: list[str] = Field(default_factory=list, max_length=store.MAX_MARK)
    session_id: str | None = Field(default=None, max_length=100)
    reviewed: bool | None = None
    excluded: bool | None = None
    note: str | None = Field(default=None, max_length=500)


@router.post("/interactions/mark")
def mark_interactions(req: MarkRequest) -> dict:
    """Mark records reviewed / excluded from stats (or undo). Nothing is deleted."""
    if not req.ids and not req.session_id:
        raise HTTPException(422, "Give ids or a session_id")
    if req.reviewed is None and req.excluded is None:
        raise HTTPException(422, "Set reviewed and/or excluded")
    updated = store.mark(req.ids, session_id=req.session_id, reviewed=req.reviewed,
                         excluded=req.excluded, note=req.note)
    log_event(logger, "interactions_marked", updated=updated, reviewed=req.reviewed, excluded=req.excluded,
              by_session=bool(req.session_id))
    return {"updated": updated}


@router.get("/interactions/{message_id}")
def get_interaction(message_id: str) -> dict:
    """The full audit record of one question (for the dashboard's detail view)."""
    record = store.get(message_id)
    if record is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return record


@router.post("/cache/clear")
def clear_cache() -> dict:
    cleared = answer_cache.size()
    answer_cache.clear()
    log_event(logger, "cache_cleared", entries=cleared)
    return {"cleared": cleared}


@router.get("/audit.csv")
def export_audit(hours: int = Query(24 * 30, ge=1, le=24 * 90)) -> Response:
    """The audit log as CSV (questions are already PII-masked)."""
    return Response(monitor.audit_csv(hours), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="audit-log.csv"'})
