import re
from datetime import datetime

from ..mail import Mail
from ..money import first_money
from .base import MONTHS_EN, EventData, InvoiceData, ParseResult, Provider, month_of


class Cloudflare(Provider):
    id = "cloudflare"
    name = "Cloudflare"
    color = "#f38020"
    sender_domains = ("cloudflare.com",)
    # registrar renewals and paid plans don't arrive every month
    cadence = "irregular"

    def parse(self, mail: Mail) -> ParseResult:
        text = mail.text
        if re.search(r"payment (?:failed|was declined|unsuccessful)|unable to (?:charge|process)", mail.subject + text, re.I):
            no = re.search(r"Invoice ID:\s*(\S+)", text)
            return ParseResult(events=[EventData(
                provider=self.id, kind="payment_failed", occurred_at=mail.date,
                message=mail.subject, invoice_number=no[1] if no else None,
            )])
        no = re.search(r"Invoice ID:\s*(IN-\d+|\S+)", text)
        amount = re.search(r"Amount:\s*(.+)", text)
        money = first_money(amount[1]) if amount else None
        if not (no and money):
            return ParseResult()
        due = re.search(r"Due on:\s*(\w+) (\d{1,2}), (\d{4})", text)
        due_on = None
        if due and due[1].lower() in MONTHS_EN:
            due_on = datetime(int(due[3]), MONTHS_EN[due[1].lower()], int(due[2])).date()
        issued = due_on or mail.date.date()
        return ParseResult(invoices=[InvoiceData(
            provider=self.id, number=no[1].rstrip("."), total=money[0], currency=money[1],
            issued_on=issued, due_on=due_on, period=month_of(issued),
        )])
