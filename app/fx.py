import csv
import io
import logging
import re
import zipfile
from datetime import date
from decimal import Decimal

import httpx

from .db import Database

log = logging.getLogger(__name__)

ECB_DAILY = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
ECB_HIST = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip"


def _store(db: Database, rows: list[tuple[str, str, str]]):
    with db.tx() as c:
        c.executemany("INSERT OR REPLACE INTO fx (day, currency, per_eur) VALUES (?,?,?)", rows)


def load_history(db: Database, csv_text: str, since: str = "2015-01-01"):
    rows = []
    for rec in csv.DictReader(io.StringIO(csv_text)):
        day = (rec.pop("Date", "") or "").strip()
        if not day or day < since:
            continue
        for cur, val in rec.items():
            cur, val = (cur or "").strip(), (val or "").strip()
            if cur and val and val != "N/A":
                rows.append((day, cur, val))
    _store(db, rows)
    return len(rows)


def load_daily(db: Database, xml: str) -> int:
    day = re.search(r"time=['\"](\d{4}-\d{2}-\d{2})['\"]", xml)
    if not day:
        return 0
    rows = [(day[1], c, r) for c, r in re.findall(r"currency=['\"](\w{3})['\"]\s+rate=['\"]([\d.]+)['\"]", xml)]
    _store(db, rows)
    return len(rows)


def refresh(db: Database, client: httpx.Client | None = None):
    client = client or httpx.Client(timeout=30, follow_redirects=True)
    try:
        if not db.one("SELECT 1 FROM fx LIMIT 1"):
            r = client.get(ECB_HIST)
            r.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                n = load_history(db, z.read(z.namelist()[0]).decode())
        else:
            r = client.get(ECB_DAILY)
            r.raise_for_status()
            n = load_daily(db, r.text)
        db.source_ok("fx", f"{n} rates")
    except Exception as e:
        log.warning("fx refresh failed: %s", e)
        db.source_error("fx", str(e))


class Converter:
    """Converts with the ECB rate of the invoice day (or the closest earlier one)."""

    def __init__(self, db: Database, base: str):
        self.db, self.base = db, base.upper()
        self._cache: dict[tuple[str, str], Decimal | None] = {}

    def per_eur(self, currency: str, day: str) -> Decimal | None:
        if currency == "EUR":
            return Decimal(1)
        key = (currency, day)
        if key not in self._cache:
            row = self.db.one("SELECT per_eur FROM fx WHERE currency = ? AND day <= ? ORDER BY day DESC LIMIT 1", (currency, day)) \
                or self.db.one("SELECT per_eur FROM fx WHERE currency = ? ORDER BY day ASC LIMIT 1", (currency,))
            self._cache[key] = Decimal(row["per_eur"]) if row else None
        return self._cache[key]

    def convert(self, amount: Decimal, currency: str, day: str | date | None) -> Decimal | None:
        currency = currency.upper()
        if currency == self.base:
            return amount
        day = str(day or date.today())
        src, dst = self.per_eur(currency, day), self.per_eur(self.base, day)
        if src is None or dst is None:
            return None
        return amount / src * dst
