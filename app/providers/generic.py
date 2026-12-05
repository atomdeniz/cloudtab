import re
from datetime import date

from ..mail import Mail
from ..money import find_money
from .base import InvoiceData, ParseResult, Provider, month_of

_TOTAL = re.compile(
    r"(?:amount due|total due|grand total|total amount|amount charged|amount paid|invoice total|total|"
    r"gesamtbetrag|rechnungsbetrag|summe|montant total|ödenecek tutar|toplam)\b[^\n\d€$£₺]{0,30}(.{0,40})",
    re.I,
)
_NUMBER = re.compile(r"(?:invoice|rechnung|receipt|fatura)\s*(?:no\.?|number|nr\.?|#|id)?\s*[:#]?\s*([A-Z0-9][A-Z0-9-]{4,})", re.I)
_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b|\b(\d{1,2})[./](\d{1,2})[./](\d{4})\b")
_INVOICE_HINT = re.compile(r"invoice|receipt|rechnung|fatura|billing statement|your bill", re.I)


class Generic(Provider):
    """Fallback for invoice emails from providers without a dedicated parser."""

    id = "other"
    name = "Other"
    color = "#8a8a8a"
    cadence = "irregular"

    def match(self, mail: Mail) -> bool:
        return bool(_INVOICE_HINT.search(mail.subject) or (mail.pdfs and _INVOICE_HINT.search(mail.text)))

    def parse(self, mail: Mail) -> ParseResult:
        for source in [*(p.text for p in mail.pdfs), mail.text]:
            inv = self._from_text(source, mail.date.date())
            if inv:
                inv.vendor = vendor_from_domain(mail.sender_domain)
                return ParseResult(invoices=[inv])
        return ParseResult()

    def parse_pdf(self, text: str) -> ParseResult | None:
        inv = self._from_text(text, None)
        return ParseResult(invoices=[inv]) if inv else None

    def _from_text(self, text: str, fallback: date | None) -> InvoiceData | None:
        amounts = []
        for m in _TOTAL.finditer(text):
            amounts += find_money(m[1])
        if not amounts:
            return None
        # the largest "total" on a page is the grand total, not a subtotal or tax line
        total, cur = max(amounts, key=lambda a: a[0])
        if total <= 0:
            return None
        no = _NUMBER.search(text)
        issued = _first_date(text) or fallback
        if issued is None:
            return None
        return InvoiceData(
            provider=self.id, total=total, currency=cur, number=no[1] if no else None,
            issued_on=issued, due_on=issued, period=month_of(issued), confidence="low",
        )


def _first_date(text: str) -> date | None:
    for m in _DATE.finditer(text):
        try:
            if m[1]:
                return date(int(m[1]), int(m[2]), int(m[3]))
            return date(int(m[6]), int(m[5]), int(m[4]))
        except ValueError:
            continue
    return None


def vendor_from_domain(domain: str) -> str:
    parts = [p for p in domain.split(".") if p not in {"mail", "email", "billing", "noreply", "notify", "info", "invoice", "invoicing"}]
    core = parts[-2] if len(parts) >= 2 else (parts[0] if parts else domain)
    return core.capitalize()
