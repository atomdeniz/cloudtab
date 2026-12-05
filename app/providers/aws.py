import re
from datetime import datetime

from ..mail import Mail
from ..money import find_money, parse_number
from .base import MONTHS_EN, EventData, InvoiceData, Line, ParseResult, Provider


def _period_from(text: str) -> str | None:
    m = re.search(r"bills\?year=(\d{4})&(?:amp;)?month=(\d{1,2})", text)
    if m:
        return f"{m[1]}-{int(m[2]):02d}"
    m = re.search(r"billing period (\w+) \d+ - \w+ \d+, (\d{4})", text, re.I)
    if m and m[1].lower() in MONTHS_EN:
        return f"{m[2]}-{MONTHS_EN[m[1].lower()]:02d}"
    m = re.search(r"(?:Statement Period|Ekstre Dönemi):\s*(\w+)-(\d{4})", text)
    if m and m[1].lower() in MONTHS_EN:
        return f"{m[2]}-{MONTHS_EN[m[1].lower()]:02d}"
    m = re.search(r"Invoice Period\)?:\s*(\d{1,2})\s*/\s*(\d{4})", text)
    if m:
        return f"{m[2]}-{int(m[1]):02d}"
    return None


def _account(text: str) -> str:
    m = re.search(r"\[(?:Account|Hesap):\s*(\d{12})\]|Account (?:number|ID)\)?:\s*(\d{12})", text)
    return (m[1] or m[2]) if m else ""


def parse_vat_invoice(text: str) -> InvoiceData | None:
    """Text of an AWS (e-Arşiv / VAT) invoice PDF."""
    no = re.search(r"Invoice No\)?:\s*([A-Z0-9-]+)", text) or re.search(r"Invoice Number:?\s*([A-Z0-9-]+)", text)
    payable = re.search(r"(?:Payable Amount|Total Amount Due|TOTAL AMOUNT)\)?[^\d\n]*([\d.,]+)\s?(TL|USD|EUR|\$|€)?", text, re.I)
    if not (no and payable):
        return None
    cur = {"TL": "TRY", "$": "USD", "€": "EUR"}.get(payable[2] or "", payable[2] or "USD")
    issued = re.search(r"Invoice Date\)?:\s*(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{4})", text)
    issued_on = datetime(int(issued[3]), int(issued[2]), int(issued[1])).date() if issued else None
    vat = re.search(r"Calculated VAT\)?\s*([\d.,]+)", text)
    base = re.search(r"Total Amount without\s*\n?\s*([\d.,]+)", text)
    lines = [Line(description=m[1].strip(), amount=parse_number(m[2]))
             for m in re.finditer(r"^\d+\s+\d+\s+(AWS [^\d\n]+?)\s+([\d.,]+)(?:TL|USD|EUR)", text, re.M)]
    return InvoiceData(
        provider="aws", number=no[1], total=parse_number(payable[1]), currency=cur,
        tax=parse_number(vat[1]) if vat else None, subtotal=parse_number(base[1]) if base else None,
        issued_on=issued_on, due_on=issued_on, period=_period_from(text) or "", account=_account(text), lines=lines,
    )


class AWS(Provider):
    id = "aws"
    name = "AWS"
    color = "#ff9900"
    sender_domains = ("aws.com", "amazonaws.com", "aws.amazon.com")

    def parse(self, mail: Mail) -> ParseResult:
        text = mail.subject + "\n" + mail.text
        account = _account(text)
        if re.search(r"past due|not received payment|payment (?:failed|declined)|ödeme alamadık|vadesi geçmiş", text, re.I):
            no = re.search(r"(?:Invoice Number|Fatura Numarası):\s*([A-Z0-9]+)", text)
            amt = re.search(r"Amount:\s*([\d.,]+)\s*([A-Z]{3})", text)
            kind = "past_due" if re.search(r"not received payment|ödeme alamadık", text, re.I) else "payment_failed"
            return ParseResult(events=[EventData(
                provider=self.id, kind=kind, occurred_at=mail.date, message=mail.subject.split("|")[-1].strip(),
                invoice_number=no[1] if no else _invoice_id(text), period=_period_from(text),
                amount=parse_number(amt[1]) if amt else None, currency=amt[2] if amt else None,
            )])
        if re.search(r"payment (?:received|successful)|ödemeniz alındı", text, re.I):
            return ParseResult(events=[EventData(
                provider=self.id, kind="paid", occurred_at=mail.date, message="Payment received",
                invoice_number=_invoice_id(text), period=_period_from(text),
            )])
        for pdf in mail.pdfs:
            if "VATInvoice" in pdf.filename or "Invoice" in pdf.filename:
                inv = parse_vat_invoice(pdf.text)
                if inv:
                    inv.period = inv.period or _period_from(text) or ""
                    inv.account = inv.account or account
                    return ParseResult(invoices=[inv])
        if "billing statement" in mail.subject.lower():
            total = re.search(r"Total in [A-Z]{3}:\s*(.+?)\*?\s", mail.text)
            money = find_money(total[1]) if total else []
            period = _period_from(text)
            if money and period:
                return ParseResult(invoices=[InvoiceData(
                    provider=self.id, total=money[0][0], currency=money[0][1], period=period,
                    account=account, issued_on=mail.date.date(), due_on=mail.date.date(),
                )])
        return ParseResult()

    def parse_pdf(self, text: str) -> ParseResult | None:
        if "AWS" not in text and "Amazon Web Services" not in text:
            return None
        inv = parse_vat_invoice(text)
        return ParseResult(invoices=[inv]) if inv else None


def _invoice_id(text: str) -> str | None:
    m = re.search(r"Invoice ID:\s*([A-Z0-9]+)", text)
    return m[1] if m else None
