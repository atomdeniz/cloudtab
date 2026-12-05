import io
import logging

import pdfplumber

log = logging.getLogger(__name__)


def pdf_text(data: bytes) -> str:
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            return "\n".join(page.extract_text() or "" for page in pdf.pages)
    except Exception as e:  # malformed PDFs must not abort ingestion
        log.warning("pdf text extraction failed: %s", e)
        return ""
