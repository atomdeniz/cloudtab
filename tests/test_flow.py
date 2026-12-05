import base64
from datetime import date, datetime, timezone

from fastapi.testclient import TestClient

from app import alerts
from app.fx import Converter, load_daily, load_history
from app.ingest import ingest_email, ingest_pdf
from app.main import create_app
from app.summary import build_summary
from tests.conftest import (AWS_INVOICE_BODY, AWS_PAST_DUE_BODY, AWS_PDF_TEXT, AWS_STATEMENT_BODY, CLOUDFLARE_BODY,
                            HETZNER_BODY, HETZNER_PDF_TEXT, make_mail, text_pdf)

D = datetime(2026, 12, 1, 22, tzinfo=timezone.utc)


def _aws_all(db, settings):
    st = make_mail("invoicing@aws.com", "Amazon Web Services Billing Statement Available [Account: 000000000001]", AWS_STATEMENT_BODY, when=D)
    pd = make_mail("payment@aws.com", "We have not received payment for November-2026", AWS_PAST_DUE_BODY, when=D)
    iv = make_mail("invoicing@aws.com", "Amazon Web Services Invoice Available [Account: 000000000001]", AWS_INVOICE_BODY, when=D,
                   pdfs=[("TAA2026000000001-VATInvoice.pdf", text_pdf(AWS_PDF_TEXT))])
    return [ingest_email(db, settings.docs_dir, raw, "test") for raw in (st, pd, iv)]


def test_aws_emails_merge_into_one_invoice(db, settings):
    _aws_all(db, settings)
    rows = db.q("SELECT * FROM invoices")
    assert len(rows) == 1
    r = rows[0]
    assert (r["number"], r["total"], r["status"], r["tax"]) == ("TAA2026000000001", "22.60", "failed", "3.77")
    assert len(db.q("SELECT * FROM invoice_documents WHERE invoice_id = ?", (r["id"],))) == 3
    ev = db.q("SELECT * FROM events")
    assert ev[0]["invoice_id"] == r["id"]


def test_duplicate_ingest_is_noop(db, settings):
    raw = make_mail("noreply.billing@hetzner.com", "Hetzner Online GmbH - Invoice 090000000001 (K1)", HETZNER_BODY)
    a = ingest_email(db, settings.docs_dir, raw, "test")
    b = ingest_email(db, settings.docs_dir, raw, "test")
    assert not a.duplicate and b.duplicate
    assert len(db.q("SELECT * FROM invoices")) == 1


def test_pdf_upload_upgrades_email_invoice(db, settings):
    raw = make_mail("noreply.billing@hetzner.com", "Hetzner Online GmbH - Invoice 090000000001 (K1)", HETZNER_BODY)
    ingest_email(db, settings.docs_dir, raw, "test")
    ingest_pdf(db, settings.docs_dir, text_pdf(HETZNER_PDF_TEXT), "inv.pdf", "upload")
    assert len(db.q("SELECT * FROM invoices")) == 1
    assert len(db.q("SELECT * FROM lines")) == 4


def test_payment_alert_and_dismiss(db, settings, rates):
    _aws_all(db, settings)
    conv = Converter(db, "EUR")
    new = alerts.evaluate(db, settings, conv, today=date(2026, 12, 5))
    rows = db.q("SELECT * FROM alerts")
    assert len(new) == 1 and rows[0]["kind"] == "past_due" and rows[0]["severity"] == "critical"
    sent = []
    assert alerts.notify_pending(db, settings, sender=lambda t, b: sent.append(b) or True) == 1
    assert alerts.notify_pending(db, settings, sender=lambda t, b: True) == 0
    alerts.dismiss(db, rows[0]["id"])
    assert db.one("SELECT status FROM invoices")["status"] == "paid"
    assert alerts.evaluate(db, settings, conv, today=date(2026, 12, 5)) == []
    assert db.one("SELECT resolved_at FROM alerts")["resolved_at"]


def test_missing_and_spike_alerts(db, settings):
    for month, amount in [(6, "13.15"), (7, "13.15"), (8, "13.15"), (9, "13.15"), (10, "39.80")]:
        body = HETZNER_BODY.replace("€ 13.15", f"€ {amount}")
        raw = make_mail("noreply.billing@hetzner.com", f"Hetzner Online GmbH - Invoice 09000000000{month} (K1)", body,
                        when=datetime(2026, month + 1, 19, tzinfo=timezone.utc))
        ingest_email(db, settings.docs_dir, raw, "test")
    alerts.evaluate(db, settings, Converter(db, "EUR"), today=date(2026, 12, 30))
    assert alerts.notify_pending(db, settings, sender=lambda t, b: True) == 0
    assert alerts.notify_pending(db, settings, sender=lambda t, b: True, settle_minutes=0) == 2
    kinds = {r["kind"]: r for r in db.q("SELECT * FROM alerts")}
    assert "spike" in kinds and "3.0" in kinds["spike"]["title"]
    assert "missing" in kinds and "2026-11" in kinds["missing"]["title"]


def test_summary(db, settings, rates):
    raw = make_mail("noreply.billing@hetzner.com", "Hetzner Online GmbH - Invoice 090000000001 (K1)", HETZNER_BODY,
                    pdfs=[("h.pdf", text_pdf(HETZNER_PDF_TEXT))])
    ingest_email(db, settings.docs_dir, raw, "test")
    _aws_all(db, settings)
    cf = make_mail("noreply@notify.cloudflare.com", "Your invoice is available", CLOUDFLARE_BODY,
                   when=datetime(2026, 10, 14, tzinfo=timezone.utc))
    ingest_email(db, settings.docs_dir, cf, "test")
    s = build_summary(db, Converter(db, "EUR"), date(2026, 12, 5))
    assert s["periods"][-1] == "2026-12"
    h = s["series"]["hetzner"]
    assert h[-3] == 13.15 and s["estimated"]["hetzner"][-1] and s["estimated"]["hetzner"][-2]
    assert round(s["series"]["aws"][-2], 2) == round(22.60 / 41, 2)
    assert s["series"]["cloudflare"][-3] == round(10.46 / 1.16, 2)
    assert s["kpi"]["current"]["estimated"]
    labels = {b["label"] for b in s["breakdown"]}
    assert {"CAX21 Cloud Server", "BX11 Storage Box", "AWS Service Charges", ""} <= labels
    kinds = {u["provider"]: u for u in s["upcoming"]}
    assert (kinds["hetzner"]["date"], kinds["hetzner"]["period"]) == ("2026-12-19", "2026-11")
    assert kinds["aws"]["period"] == "2026-12"
    assert kinds["cloudflare"]["kind"] == "yearly"


def test_rules_categorize(db, settings, rates):
    settings.rules_path.write_text("categories:\n  - match: storage box\n    category: Backups\n")
    ingest_pdf(db, settings.docs_dir, text_pdf(HETZNER_PDF_TEXT), "inv.pdf", "upload")
    s = build_summary(db, Converter(db, "EUR"), date(2026, 11, 25), settings.rules_path)
    assert "Backups" in {b["label"] for b in s["breakdown"]}


def test_fx_loaders(db):
    load_history(db, "Date,USD,TRY,\n2026-11-02,1.17,41.1,\n2026-10-30,1.16,N/A,\n")
    load_daily(db, "<Cube time='2026-12-04'><Cube currency='USD' rate='1.165'/><Cube currency='TRY' rate='41.2'/></Cube>")
    c = Converter(db, "TRY")
    assert round(float(c.convert(__import__("decimal").Decimal("1"), "EUR", "2026-12-05")), 1) == 41.2
    assert round(float(c.convert(__import__("decimal").Decimal("1.17"), "USD", "2026-11-03")), 1) == 41.1


def test_api(settings):
    settings.auth_password = "pw"
    app = create_app(settings, start_jobs=False)
    with TestClient(app) as c:
        assert c.get("/api/summary").status_code == 401
        auth = {"Authorization": "Basic " + base64.b64encode(b"admin:pw").decode()}
        assert c.get("/healthz").status_code == 200
        raw = make_mail("noreply.billing@hetzner.com", "Hetzner Online GmbH - Invoice 090000000001 (K1)", HETZNER_BODY,
                        pdfs=[("h.pdf", text_pdf(HETZNER_PDF_TEXT))])
        assert c.post("/api/ingest/email", content=raw, headers={"Authorization": "Bearer nope"}).status_code == 401
        r = c.post("/api/ingest/email", content=raw, headers={"Authorization": "Bearer tok"})
        assert r.status_code == 200 and r.json()["status"] == "parsed"
        inv = c.get("/api/invoices", headers=auth).json()
        assert inv[0]["total"] == 13.15
        detail = c.get(f"/api/invoices/{inv[0]['id']}", headers=auth).json()
        assert len(detail["lines"]) == 4 and {d["kind"] for d in detail["documents"]} == {"email", "pdf"}
        pdf_doc = next(d for d in detail["documents"] if d["kind"] == "pdf")
        assert c.get(f"/api/documents/{pdf_doc['id']}", headers=auth).content[:5] == b"%PDF-"
        email_doc = next(d for d in detail["documents"] if d["kind"] == "email")
        assert "invoice amount" in c.get(f"/api/documents/{email_doc['id']}/text", headers=auth).text
        up = c.post("/api/upload", headers=auth, files=[("files", ("cf.eml", make_mail(
            "noreply@notify.cloudflare.com", "Your invoice is available", CLOUDFLARE_BODY), "message/rfc822"))]).json()
        assert up[0]["provider"] == "cloudflare"
        assert c.get("/api/summary", headers=auth).status_code == 200
        assert c.get("/", headers=auth).status_code == 200


def test_transient_alert_is_dropped(db, settings):
    for month in (8, 9):
        raw = make_mail("noreply.billing@hetzner.com", f"Hetzner Online GmbH - Invoice 0900000000{month:02d} (K1)", HETZNER_BODY,
                        when=datetime(2026, month, 19, tzinfo=timezone.utc))
        ingest_email(db, settings.docs_dir, raw, "test")
    conv = Converter(db, "EUR")
    alerts.evaluate(db, settings, conv, today=date(2026, 11, 5))
    assert db.one("SELECT kind FROM alerts")["kind"] == "missing"
    raw = make_mail("noreply.billing@hetzner.com", "Hetzner Online GmbH - Invoice 090000000010 (K1)", HETZNER_BODY,
                    when=datetime(2026, 10, 19, tzinfo=timezone.utc))
    ingest_email(db, settings.docs_dir, raw, "test")
    alerts.evaluate(db, settings, conv, today=date(2026, 11, 5))
    assert db.q("SELECT * FROM alerts") == []


def test_failure_before_invoice_is_one_alert(db, settings):
    fail = make_mail("payment@aws.com", "Action required – Your AWS account is past due",
                     "Past Due Notice\nYour card payment ending in 1234 failed.\nInvoice ID: TAA2026000000001", when=D)
    ingest_email(db, settings.docs_dir, fail, "test")
    conv = Converter(db, "EUR")
    alerts.evaluate(db, settings, conv, today=date(2026, 12, 5))
    _aws_all(db, settings)
    alerts.evaluate(db, settings, conv, today=date(2026, 12, 5))
    rows = db.q("SELECT * FROM alerts")
    assert len(rows) == 1 and rows[0]["resolved_at"] is None


def test_card_expired_clears_after_later_invoice(db, settings):
    exp = make_mail("billing@hetzner.com", "Creditcard expired (K1)", "Your credit card has expired.",
                    when=datetime(2026, 1, 1, tzinfo=timezone.utc))
    ingest_email(db, settings.docs_dir, exp, "test")
    conv = Converter(db, "EUR")
    alerts.evaluate(db, settings, conv, today=date(2026, 1, 2))
    assert db.one("SELECT kind FROM alerts")["kind"] == "card_expired"
    raw = make_mail("noreply.billing@hetzner.com", "Hetzner Online GmbH - Invoice 090000000002 (K1)", HETZNER_BODY,
                    when=datetime(2026, 1, 19, tzinfo=timezone.utc))
    ingest_email(db, settings.docs_dir, raw, "test")
    alerts.evaluate(db, settings, conv, today=date(2026, 1, 20))
    assert db.q("SELECT * FROM alerts") == []
