import base64
import json
import logging
import secrets
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from . import alerts, fx, imap_poll
from .config import Settings, get_settings
from .db import Database
from .ingest import doc_path, ingest_email, ingest_pdf, reparse_all
from .mail import parse_mail
from .providers import BY_ID, PROVIDERS
from .summary import build_summary, invoice_row, load_invoices

log = logging.getLogger("cloudtab")
STATIC = Path(__file__).parent / "static"
MAX_UPLOAD = 25 * 1024 * 1024


def create_app(settings: Settings | None = None, start_jobs: bool = True) -> FastAPI:
    s = settings or get_settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    s.docs_dir.mkdir(parents=True, exist_ok=True)
    db = Database(s.db_path)

    def conv() -> fx.Converter:
        return fx.Converter(db, s.base_currency)

    def after_ingest():
        alerts.evaluate(db, s, conv())
        alerts.notify_pending(db, s)

    def poll_job():
        imap_poll.poll(db, s)
        after_ingest()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        sched = None
        if start_jobs:
            sched = BackgroundScheduler(timezone=s.tz)
            if s.fx_enabled:
                sched.add_job(fx.refresh, "cron", hour=17, minute=30, args=[db], id="fx")
                sched.add_job(fx.refresh, args=[db], id="fx-boot")
            if s.imap_enabled:
                sched.add_job(poll_job, "interval", minutes=s.imap_interval_min, id="imap")
                sched.add_job(poll_job, id="imap-boot")
            sched.add_job(after_ingest, "cron", minute=7, id="alerts")
            sched.start()
        if not s.auth_password:
            log.warning("AUTH_PASSWORD is empty: the dashboard has no authentication of its own")
        yield
        if sched:
            sched.shutdown(wait=False)

    app = FastAPI(title="cloudtab", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.db, app.state.settings = db, s

    @app.middleware("http")
    async def basic_auth(request: Request, call_next):
        path = request.url.path
        if not s.auth_password or path == "/healthz" or path == "/api/ingest/email":
            return await call_next(request)
        header = request.headers.get("authorization", "")
        if header.startswith("Basic "):
            try:
                user, _, pw = base64.b64decode(header[6:]).decode().partition(":")
            except Exception:
                user, pw = "", ""
            if secrets.compare_digest(user, s.auth_user) and secrets.compare_digest(pw, s.auth_password):
                return await call_next(request)
        return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="cloudtab"'})

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/api/config")
    def config():
        return {
            "base_currency": s.base_currency.upper(),
            "language": s.language,
            "providers": {pid: {"name": p.name, "color": p.color, "cadence": p.cadence} for pid, p in BY_ID.items()},
            "known": [p.id for p in PROVIDERS],
            "imap": s.imap_enabled,
            "ingest_webhook": bool(s.ingest_token),
            "notify": bool(s.notify_urls.strip()),
        }

    @app.get("/api/summary")
    def summary():
        return build_summary(db, conv(), date.today(), s.rules_path)

    @app.get("/api/invoices")
    def invoices():
        rows = [invoice_row(i) for i in load_invoices(db, conv())]
        return sorted(rows, key=lambda r: (r["period"], r["issued_on"] or ""), reverse=True)

    @app.get("/api/invoices/{invoice_id}")
    def invoice(invoice_id: int):
        r = db.one("SELECT * FROM invoices WHERE id = ?", (invoice_id,))
        if not r:
            raise HTTPException(404)
        inv = next(i for i in load_invoices(db, conv()) if i.id == invoice_id)
        lines = [dict(x) for x in db.q("SELECT grp, description, quantity, unit, amount FROM lines WHERE invoice_id = ? ORDER BY id", (invoice_id,))]
        docs = [dict(x) for x in db.q(
            "SELECT d.id, d.kind, d.filename, d.sender, d.subject, d.received_at, d.via FROM documents d"
            " JOIN invoice_documents l ON l.document_id = d.id WHERE l.invoice_id = ? ORDER BY d.kind DESC, d.received_at",
            (invoice_id,))]
        events = [dict(x) for x in db.q(
            "SELECT e.id, e.kind, e.occurred_at, e.message, e.resolved_at, d.subject FROM events e"
            " LEFT JOIN documents d ON d.id = e.document_id WHERE e.invoice_id = ? ORDER BY e.occurred_at", (invoice_id,))]
        prev = db.one("SELECT id FROM invoices WHERE provider = ? AND vendor = ? AND period < ? ORDER BY period DESC LIMIT 1",
                      (r["provider"], r["vendor"], r["period"]))
        prev_row = None
        if prev:
            prev_row = invoice_row(next(i for i in load_invoices(db, conv()) if i.id == prev["id"]))
        return {**invoice_row(inv), "account": r["account"], "due_on": r["due_on"], "subtotal": r["subtotal"],
                "tax": r["tax"], "lines": lines, "documents": docs, "events": events, "previous": prev_row,
                "created_at": r["created_at"]}

    @app.post("/api/invoices/{invoice_id}/paid")
    def mark_paid(invoice_id: int):
        db.mark_paid(invoice_id)
        alerts.evaluate(db, s, conv())
        return {"ok": True}

    @app.delete("/api/invoices/{invoice_id}")
    def delete_invoice(invoice_id: int):
        with db.tx() as c:
            c.execute("DELETE FROM invoices WHERE id = ?", (invoice_id,))
        return {"ok": True}

    @app.get("/api/alerts")
    def list_alerts():
        rows = db.q("SELECT * FROM alerts ORDER BY resolved_at IS NOT NULL, opened_at DESC LIMIT 100")
        return [{**dict(r), "params": json.loads(r["detail"] or "{}")} for r in rows]

    @app.post("/api/alerts/{alert_id}/dismiss")
    def dismiss(alert_id: int):
        alerts.dismiss(db, alert_id)
        return {"ok": True}

    @app.get("/api/sources")
    def sources():
        rows = {r["name"]: dict(r) for r in db.q("SELECT * FROM sources")}
        counts = {r["status"]: r["n"] for r in db.q("SELECT status, COUNT(*) n FROM documents WHERE parent_id IS NULL GROUP BY status")}
        recent = [dict(r) for r in db.q(
            "SELECT id, kind, filename, sender, subject, received_at, via, provider, status FROM documents"
            " WHERE parent_id IS NULL ORDER BY id DESC LIMIT 50")]
        return {"sources": rows, "documents": counts, "recent": recent,
                "imap": {"enabled": s.imap_enabled, "folder": s.imap_folder, "host": s.imap_host},
                "webhook": bool(s.ingest_token), "fx": s.fx_enabled}

    @app.get("/api/documents/{doc_id}")
    def document(doc_id: int, download: bool = False):
        r = db.one("SELECT * FROM documents WHERE id = ?", (doc_id,))
        if not r:
            raise HTTPException(404)
        path = doc_path(s.docs_dir, r["sha256"], r["kind"])
        if not path.exists():
            raise HTTPException(410, "file missing")
        media = "application/pdf" if r["kind"] == "pdf" else "message/rfc822"
        return FileResponse(path, media_type=media, filename=r["filename"],
                            content_disposition_type="attachment" if download or r["kind"] == "email" else "inline")

    @app.get("/api/documents/{doc_id}/text", response_class=PlainTextResponse)
    def document_text(doc_id: int):
        r = db.one("SELECT * FROM documents WHERE id = ? AND kind = 'email'", (doc_id,))
        if not r:
            raise HTTPException(404)
        mail = parse_mail(doc_path(s.docs_dir, r["sha256"], "email").read_bytes())
        return f"From: {mail.sender}\nDate: {mail.date:%Y-%m-%d %H:%M}\nSubject: {mail.subject}\n\n{mail.text.strip()}"

    @app.post("/api/upload")
    async def upload(files: list[UploadFile]):
        results = []
        for f in files:
            data = await f.read(MAX_UPLOAD + 1)
            if len(data) > MAX_UPLOAD:
                raise HTTPException(413, f"{f.filename} is larger than 25 MB")
            name = f.filename or "upload"
            if name.lower().endswith(".pdf") or data[:5] == b"%PDF-":
                res = ingest_pdf(db, s.docs_dir, data, name, via="upload")
            else:
                res = ingest_email(db, s.docs_dir, data, via="upload")
            results.append({"file": name, **res.__dict__})
        after_ingest()
        return results

    @app.post("/api/ingest/email")
    async def ingest_webhook(request: Request):
        if not s.ingest_token:
            raise HTTPException(404)
        token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not secrets.compare_digest(token, s.ingest_token):
            raise HTTPException(401)
        raw = await request.body()
        if not raw or len(raw) > MAX_UPLOAD:
            raise HTTPException(413 if raw else 400)
        res = ingest_email(db, s.docs_dir, raw, via="webhook")
        db.source_ok("webhook", res.status)
        after_ingest()
        return JSONResponse(res.__dict__)

    @app.post("/api/sync")
    def sync():
        new = imap_poll.poll(db, s) if s.imap_enabled else 0
        if s.fx_enabled:
            fx.refresh(db)
        after_ingest()
        return {"new": new}

    @app.post("/api/reparse")
    def reparse():
        n = reparse_all(db, s.docs_dir)
        after_ingest()
        return {"reparsed": n}

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    return app


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
