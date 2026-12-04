"""Knowledge-base ingestion: validate -> clean -> injection scan -> chunk -> embed -> store.

Usage (from backend/):
    .venv\\Scripts\\python -m app.rag.ingest            # index new/changed files in kb_docs_dir
    .venv\\Scripts\\python -m app.rag.ingest --reset    # rebuild the whole index
"""

import argparse
import hashlib
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models import KBDocument
from app.models.types import KBDocumentStatus
from app.rag.chunking import chunk_document, parse_markdown
from app.rag.safety import clean_text, scan_document
from app.rag.store import KnowledgeStore
from app.security import audit

logger = logging.getLogger(__name__)

ALLOWED_SUFFIXES = {".md", ".txt"}

Status = Literal["indexed", "replaced", "unchanged", "quarantined", "rejected"]


@dataclass
class IngestResult:
    filename: str
    status: Status
    chunks: int = 0
    reasons: list[str] = field(default_factory=list)


def _read_validated(path: Path, settings: Settings) -> tuple[bytes, str]:
    if path.suffix.lower() not in ALLOWED_SUFFIXES:
        raise ValueError(f"unsupported file type '{path.suffix}'")
    raw = path.read_bytes()
    if len(raw) > settings.kb_max_file_bytes:
        raise ValueError("file too large")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("file is not valid UTF-8 text") from None
    return raw, text


def ingest_file(
    db: Session,
    store: KnowledgeStore,
    path: Path,
    *,
    uploaded_by: int | None = None,
    settings: Settings | None = None,
) -> IngestResult:
    settings = settings or get_settings()
    filename = path.name[:255]

    try:
        raw, text = _read_validated(path, settings)
    except ValueError as exc:
        audit.record(
            db,
            "kb.ingest",
            "failure",
            actor_user_id=uploaded_by,
            resource_type="kb_document",
            resource_id=filename,
            details={"reason": str(exc)},
        )
        return IngestResult(filename, "rejected", reasons=[str(exc)])

    sha = hashlib.sha256(raw).hexdigest()
    if db.scalar(select(KBDocument).where(KBDocument.sha256 == sha)) is not None:
        return IngestResult(filename, "unchanged")

    # Same filename, new content: the old version is removed only after the new one is safely
    # indexed. A quarantined update therefore leaves the previous (trusted) version in place.
    previous = db.scalar(
        select(KBDocument).where(
            KBDocument.filename == filename, KBDocument.status == KBDocumentStatus.INDEXED
        )
    )

    cleaned = clean_text(text)
    # The RAW text is scanned: hidden content (HTML comments, hidden/styled HTML, invisible
    # characters) is removed by cleaning, but its presence alone makes the document suspicious.
    # Raw and visible text are both pattern-scanned. Nothing here relies on the LLM.
    reasons = list(scan_document(text).reasons)
    parsed = parse_markdown(cleaned, fallback_title=path.stem.replace("_", " ").title())

    doc = KBDocument(
        filename=filename,
        title=parsed.title,
        category=parsed.category,
        sha256=sha,
        uploaded_by=uploaded_by,
    )
    db.add(doc)
    db.flush()

    if reasons:
        doc.status = KBDocumentStatus.QUARANTINED
        audit.record(
            db,
            "kb.quarantine",
            "denied",
            actor_user_id=uploaded_by,
            resource_type="kb_document",
            resource_id=doc.id,
            details={"filename": filename, "reasons": reasons},
        )
        return IngestResult(filename, "quarantined", reasons=reasons)

    chunks = chunk_document(parsed, settings.rag_chunk_max_words)
    try:
        store.add_document_chunks(
            doc_id=doc.id,
            source=filename,
            title=parsed.title,
            category=parsed.category,
            chunks=chunks,
        )
    except Exception:
        db.rollback()
        store.delete_document(doc.id)  # remove any partially written chunks
        logger.exception("Indexing failed for %s", filename)
        raise
    if previous is not None:
        store.delete_document(previous.id)
        db.delete(previous)
    doc.status = KBDocumentStatus.INDEXED
    doc.chunk_count = len(chunks)
    audit.record(
        db,
        "kb.ingest",
        "success",
        actor_user_id=uploaded_by,
        resource_type="kb_document",
        resource_id=doc.id,
        details={"filename": filename, "chunks": len(chunks)},
    )
    return IngestResult(filename, "replaced" if previous else "indexed", chunks=len(chunks))


def ingest_directory(db: Session, store: KnowledgeStore, directory: Path) -> list[IngestResult]:
    return [ingest_file(db, store, p) for p in sorted(directory.iterdir()) if p.is_file()]


def reset_index(db: Session, store: KnowledgeStore) -> None:
    store.reset()
    db.execute(delete(KBDocument))
    db.commit()


def main() -> int:
    from app.db.session import SessionLocal  # local import: the CLI needs the real DB
    from app.rag.store import get_store

    parser = argparse.ArgumentParser(description="Index knowledge-base documents.")
    parser.add_argument("--reset", action="store_true", help="delete the index and rebuild it")
    parser.add_argument("--dir", type=Path, default=None, help="folder with .md/.txt files")
    args = parser.parse_args()

    settings = get_settings()
    directory = args.dir or settings.kb_docs_dir
    store = get_store()
    with SessionLocal() as db:
        if args.reset:
            reset_index(db, store)
        results = ingest_directory(db, store, directory)
    for r in results:
        extra = f" ({', '.join(r.reasons)})" if r.reasons else ""
        print(f"{r.status:12} {r.chunks:3} chunks  {r.filename}{extra}")
    print(f"Index now holds {store.count()} chunks.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
