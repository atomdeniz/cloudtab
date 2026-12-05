from datetime import datetime, timezone
from email.message import EmailMessage
from decimal import Decimal

import pytest

from app.mail import parse_mail
from app.money import find_money, parse_number
from app.providers import parse_mail as route, parse_pdf
from tests.conftest import (AWS_INVOICE_BODY, AWS_PAST_DUE_BODY, AWS_PDF_TEXT, AWS_STATEMENT_BODY, CLOUDFLARE_BODY,
                            HETZNER_BODY, HETZNER_PDF_TEXT, make_mail, text_pdf)


@pytest.mark.parametrize("s,want", [
    ("13.15", "13.15"), ("1,234.56", "1234.56"), ("1.234,56", "1234.56"), ("18,83", "18.83"),
    ("1 234,56", "1234.56"), ("0.5000", "0.5000"), ("1,000", "1000"), ("10", "10"),
])
def test_parse_number(s, want):
    assert parse_number(s) == Decimal(want)


def test_find_money():
    assert find_money("€ 13.15 and $10.46, ₺22.60 or 22,60TL and 5 USD") == [
        (Decimal("13.15"), "EUR"), (Decimal("10.46"), "USD"), (Decimal("22.60"), "TRY"),
        (Decimal("22.60"), "TRY"), (Decimal("5"), "USD")]


def test_hetzner_pdf_lines():
    _, res = parse_pdf(HETZNER_PDF_TEXT)
    inv = res.invoices[0]
    assert (inv.provider, inv.number, inv.period, inv.total, inv.currency) == ("hetzner", "090000000001", "2026-10", Decimal("13.15"), "EUR")
    assert [(ln.group, ln.description, ln.amount) for ln in inv.lines] == [
        ('Project "default"', "Primary IPv4", Decimal("0.50")),
        ('Project "default"', "Volume", Decimal("1.46")),
        ('Project "default"', "CAX21 Cloud Server", Decimal("7.99")),
        ("Storage", "BX11 Storage Box", Decimal("3.20")),
    ]
    assert inv.lines[1].quantity == Decimal("25.581")


def test_hetzner_email_with_pdf_attachment():
    raw = make_mail("noreply.billing@hetzner.com", "Hetzner Online GmbH - Invoice 090000000001 (K0000000001)",
                    HETZNER_BODY, pdfs=[("Hetzner_2026-11-19_090000000001.pdf", text_pdf(HETZNER_PDF_TEXT))])
    p, res = route(parse_mail(raw))
    assert p.id == "hetzner"
    assert len(res.invoices[0].lines) == 4


def test_hetzner_email_body_only():
    raw = make_mail("noreply.billing@hetzner.com", "Hetzner Online GmbH - Invoice 090000000001 (K0000000001)", HETZNER_BODY)
    _, res = route(parse_mail(raw))
    inv = res.invoices[0]
    assert (inv.number, inv.total, inv.period) == ("090000000001", Decimal("13.15"), "2026-10")


def test_hetzner_card_expired():
    raw = make_mail("billing@hetzner.com", "Creditcard expired (K0000000001)", "Your credit card has expired.")
    _, res = route(parse_mail(raw))
    assert res.events[0].kind == "card_expired"


def test_aws_statement_email():
    raw = make_mail("invoicing@aws.com", "Amazon Web Services Billing Statement Available [Account: 000000000001]", AWS_STATEMENT_BODY)
    _, res = route(parse_mail(raw))
    inv = res.invoices[0]
    assert (inv.provider, inv.number, inv.period, inv.total, inv.currency, inv.account) == (
        "aws", None, "2026-11", Decimal("22.60"), "TRY", "000000000001")


def test_aws_invoice_pdf():
    raw = make_mail("invoicing@aws.com", "Amazon Web Services Invoice Available [Account: 000000000001] [Invoice ID: TAA2026000000001]",
                    AWS_INVOICE_BODY, pdfs=[("TAA2026000000001-VATInvoice.pdf", text_pdf(AWS_PDF_TEXT))])
    _, res = route(parse_mail(raw))
    inv = res.invoices[0]
    assert (inv.number, inv.period, inv.total, inv.tax, inv.subtotal, inv.currency) == (
        "TAA2026000000001", "2026-11", Decimal("22.60"), Decimal("3.77"), Decimal("18.83"), "TRY")


def test_aws_past_due():
    raw = make_mail("payment@aws.com", "We have not received payment for November-2026", AWS_PAST_DUE_BODY)
    _, res = route(parse_mail(raw))
    ev = res.events[0]
    assert (ev.kind, ev.invoice_number, ev.period, ev.amount) == ("past_due", "TAA2026000000001", "2026-11", Decimal("22.60"))


def test_cloudflare_invoice():
    raw = make_mail("noreply@notify.cloudflare.com", "Your invoice is available", CLOUDFLARE_BODY,
                    when=datetime(2026, 10, 14, 4, 22, tzinfo=timezone.utc))
    _, res = route(parse_mail(raw))
    inv = res.invoices[0]
    assert (inv.number, inv.total, inv.currency, inv.period, str(inv.due_on)) == (
        "IN-10000001", Decimal("10.46"), "USD", "2026-10", "2026-10-14")


def test_cloudflare_html_only():
    html = "<p>Invoice ID: IN-10000002</p><p>Due on: November 3, 2026</p><p>Amount: <b>$5.00</b></p>"
    m = EmailMessage()
    m["From"], m["Subject"] = "noreply@notify.cloudflare.com", "Your invoice is available"
    m.set_content(html, subtype="html")
    _, res = route(parse_mail(bytes(m)))
    assert res.invoices[0].total == Decimal("5.00")


def test_generic_fallback():
    body = "Thanks for your payment.\nReceipt #2931-4410\nDate: 2026-11-02\nAmount paid: $12.00\n"
    raw = make_mail("billing@vultr.com", "Your Vultr receipt", body)
    p, res = route(parse_mail(raw))
    inv = res.invoices[0]
    assert (p.id, inv.vendor, inv.total, inv.currency, inv.period, inv.confidence) == (
        "other", "Vultr", Decimal("12.00"), "USD", "2026-11", "low")


def test_unrelated_mail_ignored():
    raw = make_mail("friend@example.com", "lunch?", "see you at 12")
    p, res = route(parse_mail(raw))
    assert p is None and not res
