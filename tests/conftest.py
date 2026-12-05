from email.message import EmailMessage
from email.utils import format_datetime
from datetime import datetime, timezone

import pytest

from app.config import Settings
from app.db import Database

HETZNER_PDF_TEXT = """Hetzner Online GmbH • Industriestr. 25 • 91710 Gunzenhausen • Germany
Ms. Jane Example Tel.: +49 9831 505-0
Customer ID: K0000000001
Invoice no.: 090000000001
Invoice date: 19/11/2026
Invoice 090000000001
Overview
Service Period Total (excl. VAT) Tax Total
Project "default" 10/2026 € 9.95 € 0.00A8 € 9.95
Storage 10/2026 € 3.20 € 0.00A8 € 3.20
Total € 13.15 € 0.00 € 13.15
Pos Product Unit Quantity Unit Price Total (excl. VAT) Tax Total
Project "default"
1 1x Primary IPv4 Months 1 € 0.5000 € 0.50 € 0.00A8 € 0.50
2 1x Volume GB-months 25.581 € 0.0572 € 1.46 € 0.00A8 € 1.46
3 1x CAX21 Cloud Server Months 1 € 7.9900 € 7.99 € 0.00A8 € 7.99
Subtotal (excl. VAT) € 9.95 € 0.00 € 9.95
Storage
4 1x BX11 Storage Box Months 1 € 3.2000 € 3.20 € 0.00A8 € 3.20
Subtotal (excl. VAT) € 3.20 € 0.00 € 3.20
"""

AWS_PDF_TEXT = """AWS Turkey Pazarlama Teknoloji ve Danışmanlık Hizmetleri Limited Şirketi
Hesap Kimliği (Account ID):
000000000001
Fatura No (Invoice No): TAA2026000000001
Fatura Dönemi (Invoice Period): 11 / 2026
Fatura Tarihi (Invoice Date): 30 / 11 / 2026
1 1 AWS Service Charges 18,83TL 20% 3,77TL 22,60TL
Toplam Tutarı (Total Amount without
18,83TL
Discounts)
Hesaplanan KDV (Calculated VAT) 3,77TL
Ödenecek Tutar (Payable Amount) 22,60TL
"""


def make_mail(sender: str, subject: str, body: str, when=datetime(2026, 11, 19, 0, 13, tzinfo=timezone.utc),
              pdfs: list[tuple[str, bytes]] = (), html: str | None = None, msgid: str | None = None) -> bytes:
    m = EmailMessage()
    m["From"] = sender
    m["To"] = "me@example.com"
    m["Subject"] = subject
    m["Date"] = format_datetime(when)
    m["Message-ID"] = msgid or f"<{abs(hash((sender, subject, body)))}@test>"
    m.set_content(body)
    if html:
        m.add_alternative(html, subtype="html")
    for name, data in pdfs:
        m.add_attachment(data, maintype="application", subtype="pdf", filename=name)
    return bytes(m)


def text_pdf(text: str) -> bytes:
    """Minimal single-page PDF whose extracted text is `text`, one line per text op."""
    lines = text.splitlines()
    ops = ["BT", "/F1 7 Tf", "9 TL", "20 820 Td"]
    for ln in lines:
        esc = ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops.append(f"({esc}) Tj T*")
    ops.append("ET")
    stream = "\n".join(ops).encode("cp1252", "replace")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


HETZNER_BODY = """Dear Ms Jane Example,

Enclosed you will find your current invoice 090000000001 in PDF format.

The open invoice amount of € 13.15 will soon be debited from your credit
card.
"""

AWS_STATEMENT_BODY = """Greetings from Amazon Web Services, This e-mail confirms that your latest billing statement,
for the account ending in ****0001, is available on the AWS web site. Your account will be charged the following:
Total in TRY: ₺22.60* The credit card ending in 1234 is currently your default payment method.
You can see a complete break down of all charges on the Billing & Cost Management page located here:
https://console.aws.amazon.com/billing/home#/bills?year=2026&month=11 To protect your privacy
"""

AWS_INVOICE_BODY = """Greetings from Amazon Web Services, We are writing to notify you that your AWS Account has
Electronic Invoice(s) available. This is for usage of AWS services for billing period November 1 - November 30, 2026.
"""

AWS_PAST_DUE_BODY = """Past Due Notice

We have not received payment for November-2026

Account number: 000000000001
Statement Period: November-2026
Invoice Number: TAA2026000000001
Amount: 22.60 TRY
"""

CLOUDFLARE_BODY = """Your invoice is ready

Invoice details:

- Invoice ID: IN-10000001
- Due on: October 14, 2026
- Amount: $10.46
"""


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path, base_currency="EUR", auth_password="", ingest_token="tok",
                    fx_enabled=False, imap_host="", notify_urls="", rules_path=tmp_path / "rules.yml",
                    _env_file=None)


@pytest.fixture
def db(settings):
    settings.docs_dir.mkdir(parents=True, exist_ok=True)
    return Database(settings.db_path)


@pytest.fixture
def rates(db):
    with db.tx() as c:
        c.executemany("INSERT INTO fx VALUES (?,?,?)", [
            ("2026-10-01", "USD", "1.16"), ("2026-10-01", "TRY", "40.0"),
            ("2026-11-01", "USD", "1.17"), ("2026-11-01", "TRY", "41.0"),
        ])
