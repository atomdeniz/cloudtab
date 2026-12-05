import email
import email.policy
import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parseaddr, parsedate_to_datetime

from .pdf import pdf_text


@dataclass
class Attachment:
    filename: str
    content: bytes
    text: str = ""


@dataclass
class Mail:
    message_id: str
    sender: str
    subject: str
    date: datetime
    text: str
    pdfs: list[Attachment] = field(default_factory=list)

    @property
    def sender_domain(self) -> str:
        return self.sender.rsplit("@", 1)[-1].lower()

    @property
    def all_text(self) -> str:
        return "\n".join([self.subject, self.text, *(p.text for p in self.pdfs)])


def html_to_text(s: str) -> str:
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d)>", "\n", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t ]+", " ", s)
    return re.sub(r"\n\s*\n+", "\n", s).strip()


def parse_mail(raw: bytes) -> Mail:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    plain, rich, pdfs = [], [], []
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        name = part.get_filename() or ""
        if ctype == "application/pdf" or name.lower().endswith(".pdf"):
            data = part.get_payload(decode=True) or b""
            pdfs.append(Attachment(name or "attachment.pdf", data, pdf_text(data)))
        elif part.get_content_disposition() == "attachment":
            continue
        elif ctype == "text/plain":
            plain.append(part.get_content())
        elif ctype == "text/html":
            rich.append(html_to_text(part.get_content()))
    try:
        date = parsedate_to_datetime(msg["Date"]) if msg["Date"] else datetime.now(timezone.utc)
    except (TypeError, ValueError):
        date = datetime.now(timezone.utc)
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)
    return Mail(
        message_id=(msg["Message-ID"] or "").strip(),
        sender=parseaddr(str(msg["From"] or ""))[1].lower(),
        subject=str(msg["Subject"] or "").strip(),
        date=date,
        text="\n".join(plain) if plain else "\n".join(rich),
        pdfs=pdfs,
    )
