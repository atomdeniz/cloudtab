import hashlib
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import providers
from .db import Database
from .mail import parse_mail
from .pdf import pdf_text

log = logging.getLogger(__name__)


@dataclass
class IngestResult:
    document_id: int
    duplicate: bool = False
    provider: str | None = None
    status: str = "ignored"
    invoices: list[int] = field(default_factory=list)
    events: list[int] = field(default_factory=list)


def doc_path(docs_dir: Path, sha: str, kind: str) -> Path:
    return docs_dir / sha[:2] / f"{sha}.{'eml' if kind == 'email' else 'pdf'}"


def _save(docs_dir: Path, data: bytes, kind: str) -> str:
    sha = hashlib.sha256(data).hexdigest()
    path = doc_path(docs_dir, sha, kind)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
    return sha


def _apply(db: Database, provider, result, doc_ids: list[int]) -> IngestResult:
    res = IngestResult(document_id=doc_ids[0], provider=provider.id if provider else None)
    for inv in result.invoices:
        inv_id = db.upsert_invoice(inv, doc_ids[0])
        for extra in doc_ids[1:]:
            with db.tx() as c:
                c.execute("INSERT OR IGNORE INTO invoice_documents VALUES (?, ?)", (inv_id, extra))
        res.invoices.append(inv_id)
    for ev in result.events:
        res.events.append(db.add_event(ev, doc_ids[0]))
    res.status = "parsed" if result else ("unrecognized" if provider else "ignored")
    db.set_document_status(doc_ids[0], res.status, res.provider)
    return res


def ingest_email(db: Database, docs_dir: Path, raw: bytes, via: str) -> IngestResult:
    sha = hashlib.sha256(raw).hexdigest()
    existing = db.document_by_sha(sha)
    if existing:
        return IngestResult(document_id=existing["id"], duplicate=True, provider=existing["provider"], status=existing["status"])
    mail = parse_mail(raw)
    if mail.message_id:
        dup = db.one("SELECT * FROM documents WHERE message_id = ? AND kind = 'email'", (mail.message_id,))
        if dup:
            return IngestResult(document_id=dup["id"], duplicate=True, provider=dup["provider"], status=dup["status"])
    _save(docs_dir, raw, "email")
    doc_id = db.add_document(
        sha256=sha, kind="email", filename=(mail.subject or "email")[:200] + ".eml", via=via,
        received_at=mail.date.isoformat(timespec="seconds"), message_id=mail.message_id or None,
        sender=mail.sender, subject=mail.subject)
    ids = [doc_id]
    for pdf in mail.pdfs:
        psha = _save(docs_dir, pdf.content, "pdf")
        if not db.document_by_sha(psha):
            ids.append(db.add_document(sha256=psha, kind="pdf", filename=pdf.filename, via=via,
                                       received_at=mail.date.isoformat(timespec="seconds"), parent_id=doc_id))
    try:
        provider, result = providers.parse_mail(mail)
    except Exception:
        log.exception("parser crashed on %r", mail.subject)
        provider, result = None, providers.ParseResult()
        db.set_document_status(doc_id, "error", None)
        return IngestResult(document_id=doc_id, status="error")
    res = _apply(db, provider, result, ids)
    log.info("ingested %r from %s: %s (%s)", mail.subject, mail.sender, res.status, res.provider)
    return res


def ingest_pdf(db: Database, docs_dir: Path, data: bytes, filename: str, via: str) -> IngestResult:
    sha = hashlib.sha256(data).hexdigest()
    existing = db.document_by_sha(sha)
    if existing:
        return IngestResult(document_id=existing["id"], duplicate=True, provider=existing["provider"], status=existing["status"])
    _save(docs_dir, data, "pdf")
    doc_id = db.add_document(sha256=sha, kind="pdf", filename=filename, via=via,
                             received_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    provider, result = providers.parse_pdf(pdf_text(data))
    return _apply(db, provider, result, [doc_id])


def reparse_all(db: Database, docs_dir: Path) -> int:
    """Re-run parsers over every stored email, e.g. after a parser fix."""
    n = 0
    for row in db.q("SELECT * FROM documents WHERE kind = 'email' ORDER BY received_at"):
        path = doc_path(docs_dir, row["sha256"], "email")
        if not path.exists():
            continue
        mail = parse_mail(path.read_bytes())
        ids = [row["id"]] + [r["id"] for r in db.q("SELECT id FROM documents WHERE parent_id = ?", (row["id"],))]
        provider, result = providers.parse_mail(mail)
        with db.tx() as c:
            c.execute("DELETE FROM events WHERE document_id = ?", (row["id"],))
        _apply(db, provider, result, ids)
        n += 1
    return n
