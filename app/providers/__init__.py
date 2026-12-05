from ..mail import Mail
from .aws import AWS
from .base import EventData, InvoiceData, Line, ParseResult, Provider
from .cloudflare import Cloudflare
from .generic import Generic
from .hetzner import Hetzner

PROVIDERS: list[Provider] = [Hetzner(), AWS(), Cloudflare()]
GENERIC = Generic()
BY_ID: dict[str, Provider] = {p.id: p for p in [*PROVIDERS, GENERIC]}


def parse_mail(mail: Mail) -> tuple[Provider | None, ParseResult]:
    for p in PROVIDERS:
        if p.match(mail):
            return p, p.parse(mail)
    if GENERIC.match(mail):
        return GENERIC, GENERIC.parse(mail)
    return None, ParseResult()


def parse_pdf(text: str) -> tuple[Provider | None, ParseResult]:
    for p in [*PROVIDERS, GENERIC]:
        result = p.parse_pdf(text)
        if result:
            return p, result
    return None, ParseResult()


__all__ = ["PROVIDERS", "GENERIC", "BY_ID", "parse_mail", "parse_pdf",
           "EventData", "InvoiceData", "Line", "ParseResult", "Provider"]
