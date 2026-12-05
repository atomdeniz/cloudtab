import re
from datetime import datetime

from ..mail import Mail
from ..money import first_money, parse_number
from .base import EventData, InvoiceData, Line, ParseResult, Provider, month_of, prev_month

_LINE = re.compile(
    r"^\d+\s+(?:\d+x\s+)?(?P<desc>.+?)\s+(?P<unit>Months?|GB-months|TB|Hours?|Units?|Stück|Monate?)\s+"
    r"(?P<qty>[\d.,]+)\s+€\s?[\d.,]+\s+€\s?(?P<amount>[\d.,]+)",
    re.M,
)
_GROUP = re.compile(r'^(Project ".+"|Storage|Dedicated|Domains?|Webhosting|Server|Robot)\s*$', re.M)
_PERIOD = re.compile(r"^.+?\s(\d{2})/(\d{4})\s+€", re.M)


def parse_invoice_pdf(text: str) -> InvoiceData | None:
    if "Hetzner" not in text:
        return None
    no = re.search(r"Invoice no\.?:\s*(\d+)", text)
    total = re.search(r"^Total\s+€\s?([\d.,]+)\s+€\s?([\d.,]+)\s+€\s?([\d.,]+)", text, re.M)
    if not (no and total):
        return None
    issued = re.search(r"Invoice date:\s*(\d{2})/(\d{2})/(\d{4})", text)
    issued_on = datetime(int(issued[3]), int(issued[2]), int(issued[1])).date() if issued else None
    period = _PERIOD.search(text)
    lines, group = [], ""
    for raw in text.splitlines():
        g = _GROUP.match(raw)
        if g:
            group = g[1].strip()
            continue
        m = _LINE.match(raw)
        if m:
            lines.append(Line(
                description=m["desc"].strip(), amount=parse_number(m["amount"], "."), group=group,
                quantity=parse_number(m["qty"], "."), unit=m["unit"],
            ))
    return InvoiceData(
        provider="hetzner", number=no[1], currency="EUR",
        subtotal=parse_number(total[1], "."), tax=parse_number(total[2], "."), total=parse_number(total[3], "."),
        issued_on=issued_on, due_on=issued_on,
        period=f"{period[2]}-{period[1]}" if period else (prev_month(month_of(issued_on)) if issued_on else ""),
        account=(re.search(r"Customer ID:\s*(\S+)", text) or [None, ""])[1],
        lines=lines,
    )


class Hetzner(Provider):
    id = "hetzner"
    name = "Hetzner"
    color = "#d50c2d"
    sender_domains = ("hetzner.com", "hetzner.de", "hetzner.cloud")

    def parse(self, mail: Mail) -> ParseResult:
        subject = mail.subject.lower()
        if "credit" in subject and "expired" in subject or "creditcard" in subject:
            return ParseResult(events=[EventData(
                provider=self.id, kind="card_expired", occurred_at=mail.date,
                message="Credit card on file expired",
            )])
        if re.search(r"payment (failed|reminder)|zahlungserinnerung|mahnung|could not be (debited|charged)", subject + mail.text, re.I):
            no = re.search(r"\b(\d{12})\b", mail.subject + mail.text)
            return ParseResult(events=[EventData(
                provider=self.id, kind="payment_failed", occurred_at=mail.date,
                message=mail.subject, invoice_number=no[1] if no else None,
            )])
        if "invoice" not in subject and "rechnung" not in subject:
            return ParseResult()
        for pdf in mail.pdfs:
            inv = parse_invoice_pdf(pdf.text)
            if inv:
                return ParseResult(invoices=[inv])
        no = re.search(r"(?:Invoice|Rechnung)\s+(\d+)", mail.subject)
        amount = first_money(re.search(r"invoice amount of (.+)", mail.text, re.I)[1]) if re.search(
            r"invoice amount of", mail.text, re.I) else None
        if not (no and amount):
            return ParseResult()
        return ParseResult(invoices=[InvoiceData(
            provider=self.id, number=no[1], total=amount[0], currency=amount[1],
            issued_on=mail.date.date(), due_on=mail.date.date(),
            period=prev_month(month_of(mail.date)),
        )])

    def parse_pdf(self, text: str) -> ParseResult | None:
        inv = parse_invoice_pdf(text)
        return ParseResult(invoices=[inv]) if inv else None
