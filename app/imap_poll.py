import imaplib
import logging
from datetime import date, timedelta

from .config import Settings
from .db import Database
from .ingest import ingest_email

log = logging.getLogger(__name__)


def poll(db: Database, s: Settings) -> int:
    """Read-only scan of the configured folder; never marks mail as seen."""
    since = (date.today() - timedelta(days=s.imap_lookback_days)).strftime("%d-%b-%Y")
    new = 0
    try:
        with imaplib.IMAP4_SSL(s.imap_host, s.imap_port, timeout=60) as imap:
            imap.login(s.imap_user, s.imap_password)
            typ, _ = imap.select(_quote(s.imap_folder), readonly=True)
            if typ != "OK":
                raise RuntimeError(f"cannot open folder {s.imap_folder!r}")
            typ, data = imap.uid("SEARCH", None, "SINCE", since)
            if typ != "OK":
                raise RuntimeError("IMAP search failed")
            for uid in data[0].split():
                typ, msg = imap.uid("FETCH", uid, "(BODY.PEEK[])")
                if typ != "OK" or not msg or not isinstance(msg[0], tuple):
                    continue
                res = ingest_email(db, s.docs_dir, msg[0][1], via="imap")
                new += not res.duplicate
        db.source_ok("imap", f"{new} new")
    except Exception as e:
        log.warning("imap poll failed: %s", e)
        db.source_error("imap", str(e))
    return new


def _quote(folder: str) -> str:
    return folder if folder.startswith('"') else '"' + folder.replace('"', r"\"") + '"'
