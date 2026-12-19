"""Bank tag, source link and date on documents: upload, indexing, restart and seeding.
Run from backend/: python -m pytest"""

import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main
from app.api import admin
from app.config import get_settings
from app.rag import doc_storage, ingestion, registry
from app.rag.registry import DocumentRecord

PDF = Path(__file__).resolve().parents[2] / "sample-docs" / "general" / "video-kyc-guide.pdf"


@pytest.fixture
def indexed(monkeypatch, tmp_path):
    """Run the real ingestion on a real PDF, with the vector store replaced by a recorder."""
    s = get_settings()
    monkeypatch.setattr(s, "registry_path", tmp_path / "documents.json")
    added = []
    store = types.SimpleNamespace(add_documents=lambda docs, ids: added.extend(docs), delete=lambda ids: None)
    monkeypatch.setattr(ingestion, "get_vectorstore", lambda: store)
    return added


def test_ingestion_tags_every_chunk_and_the_registry(indexed):
    record = ingestion.ingest_pdf(PDF, "d1", "video-kyc-guide.pdf", bank="sbi",
                                  source_url="https://example.org/video-kyc", doc_date="2026-10")
    assert record.bank == "State Bank of India"  # tidied to the standard name
    assert record.source_url == "https://example.org/video-kyc" and record.doc_date == "2026-10"
    assert indexed and all(c.metadata["bank"] == "State Bank of India" for c in indexed)
    assert all(c.metadata["source_url"] == "https://example.org/video-kyc" for c in indexed)
    assert all(c.metadata["doc_date"] == "2026-10" and c.metadata["page"] >= 1 for c in indexed)
    assert registry.get_document("d1").bank == "State Bank of India"


def test_documents_without_a_tag_are_general_guidance(indexed):
    record = ingestion.ingest_pdf(PDF, "d2", "video-kyc-guide.pdf")
    assert record.bank == "" and all(c.metadata["bank"] == "" for c in indexed)  # "" never None: Chroma needs values


def test_old_registry_entries_without_tags_still_load(tmp_path, monkeypatch):
    path = tmp_path / "documents.json"
    path.write_text('{"x": {"id": "x", "filename": "a.pdf", "pages": 1, "chunks": 2, "uploaded_at": "t"}}')
    monkeypatch.setattr(get_settings(), "registry_path", path)
    assert registry.list_documents()[0].bank == ""


# ---- the upload endpoint ----

@pytest.fixture
def client(monkeypatch, tmp_path):
    s = get_settings()
    monkeypatch.setattr(s, "admin_api_key", "secret")
    monkeypatch.setattr(s, "upload_dir", tmp_path / "uploads")
    monkeypatch.setattr(s, "documents_bucket", "")
    calls = []

    def fake_ingest(path, doc_id, filename, **tags):
        calls.append(tags)
        return DocumentRecord(id=doc_id, filename=filename, pages=1, chunks=1, uploaded_at="t",
                              bank="State Bank of India" if tags.get("bank") else "")

    monkeypatch.setattr(admin, "ingest_pdf", fake_ingest)
    c = TestClient(main.app)
    c.calls = calls
    return c


def _upload(client, **form):
    return client.post("/api/admin/documents", headers={"X-Admin-Key": "secret"}, data=form,
                       files=[("files", ("kyc.pdf", PDF.read_bytes(), "application/pdf"))])


def test_upload_passes_bank_link_and_date(client):
    r = _upload(client, bank=" SBI ", source_url="https://sbi.example/charges.pdf", doc_date="2026-10")
    assert r.status_code == 200 and r.json()["uploaded"][0]["bank"] == "State Bank of India"
    assert client.calls == [{"bank": "SBI", "source_url": "https://sbi.example/charges.pdf", "doc_date": "2026-10"}]


def test_upload_without_tags_is_general(client):
    assert _upload(client).status_code == 200
    assert client.calls == [{"bank": "", "source_url": "", "doc_date": ""}]


def test_upload_rejects_a_link_that_is_not_http(client):
    r = _upload(client, source_url="javascript:alert(1)")
    assert r.status_code == 422 and "http" in r.json()["detail"] and client.calls == []


# ---- restarts: the tags survive in Cloud Storage and the seed manifest ----

def test_tags_are_saved_with_the_pdf_and_read_back(monkeypatch, tmp_path):
    blobs = {}

    class Blob:
        def __init__(self, name):
            self.name, self.metadata, self.time_created = name, None, None

        def upload_from_filename(self, path, content_type=None):
            blobs[self.name] = self

    bucket = types.SimpleNamespace(blob=lambda name: blobs.get(name) or Blob(name),
                                   list_blobs=lambda prefix: list(blobs.values()))
    monkeypatch.setattr(doc_storage, "_bucket", lambda: bucket)
    doc_storage.save("d1", PDF, "charges.pdf", "State Bank of India", "https://sbi.example/c.pdf", "2026-10")
    (saved,) = doc_storage.list_saved()
    assert (saved.filename, saved.bank, saved.source_url, saved.doc_date) == (
        "charges.pdf", "State Bank of India", "https://sbi.example/c.pdf", "2026-10")


def test_seed_manifest(tmp_path):
    (tmp_path / "sources.json").write_text(
        '{"a.pdf": {"bank": "SBI", "source_url": "https://x.org/a", "doc_date": "2026-10", "ignored": "x"}}')
    assert main._seed_tags(tmp_path) == {"a.pdf": {"bank": "SBI", "source_url": "https://x.org/a", "doc_date": "2026-10"}}
    (tmp_path / "sources.json").write_text("not json")
    assert main._seed_tags(tmp_path) == {}
    assert main._seed_tags(tmp_path / "missing") == {}
