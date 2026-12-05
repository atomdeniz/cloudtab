from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from ..mail import Mail

PAYMENT_PROBLEM = {"payment_failed", "past_due", "card_expired"}


@dataclass
class Line:
    description: str
    amount: Decimal
    group: str = ""
    quantity: Decimal | None = None
    unit: str = ""
    period: str = ""


@dataclass
class InvoiceData:
    provider: str
    total: Decimal
    currency: str
    period: str  # usage month, YYYY-MM
    number: str | None = None
    account: str = ""
    issued_on: date | None = None
    due_on: date | None = None
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    lines: list[Line] = field(default_factory=list)
    confidence: str = "high"
    vendor: str = ""


@dataclass
class EventData:
    provider: str
    kind: str
    occurred_at: datetime
    message: str
    invoice_number: str | None = None
    period: str | None = None
    amount: Decimal | None = None
    currency: str | None = None


@dataclass
class ParseResult:
    invoices: list[InvoiceData] = field(default_factory=list)
    events: list[EventData] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.invoices or self.events)


class Provider:
    id = ""
    name = ""
    color = "#888888"
    sender_domains: tuple[str, ...] = ()
    # "monthly" providers get a missing-invoice alert when an invoice is overdue
    cadence = "monthly"

    def match(self, mail: Mail) -> bool:
        d = mail.sender_domain
        return any(d == s or d.endswith("." + s) for s in self.sender_domains)

    def parse(self, mail: Mail) -> ParseResult:
        raise NotImplementedError

    def parse_pdf(self, text: str) -> ParseResult | None:
        return None


def month_of(d: date | datetime) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def prev_month(period: str) -> str:
    y, m = map(int, period.split("-"))
    return f"{y - 1:04d}-12" if m == 1 else f"{y:04d}-{m - 1:02d}"


MONTHS_EN = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"], 1)}
