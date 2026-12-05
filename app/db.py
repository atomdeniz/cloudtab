import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .providers.base import EventData, InvoiceData

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY,
  sha256 TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL,
  filename TEXT NOT NULL,
  message_id TEXT,
  sender TEXT,
  subject TEXT,
  received_at TEXT NOT NULL,
  via TEXT NOT NULL,
  provider TEXT,
  status TEXT NOT NULL,
  parent_id INTEGER REFERENCES documents(id)
);
CREATE TABLE IF NOT EXISTS invoices (
  id INTEGER PRIMARY KEY,
  provider TEXT NOT NULL,
  vendor TEXT NOT NULL DEFAULT '',
  account TEXT NOT NULL DEFAULT '',
  number TEXT,
  period TEXT NOT NULL,
  issued_on TEXT,
  due_on TEXT,
  currency TEXT NOT NULL,
  total TEXT NOT NULL,
  subtotal TEXT,
  tax TEXT,
  status TEXT NOT NULL DEFAULT 'charged',
  confidence TEXT NOT NULL DEFAULT 'high',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS invoices_number ON invoices(provider, number) WHERE number IS NOT NULL;
CREATE TABLE IF NOT EXISTS invoice_documents (
  invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
  document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  PRIMARY KEY (invoice_id, document_id)
);
CREATE TABLE IF NOT EXISTS lines (
  id INTEGER PRIMARY KEY,
  invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
  grp TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL,
  quantity TEXT,
  unit TEXT NOT NULL DEFAULT '',
  amount TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  provider TEXT NOT NULL,
  kind TEXT NOT NULL,
  occurred_at TEXT NOT NULL,
  message TEXT NOT NULL,
  invoice_number TEXT,
  period TEXT,
  amount TEXT,
  currency TEXT,
  invoice_id INTEGER REFERENCES invoices(id) ON DELETE SET NULL,
  document_id INTEGER REFERENCES documents(id) ON DELETE SET NULL,
  resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY,
  key TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL,
  severity TEXT NOT NULL,
  provider TEXT,
  title TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  opened_at TEXT NOT NULL,
  resolved_at TEXT,
  notified_at TEXT
);
CREATE TABLE IF NOT EXISTS sources (
  name TEXT PRIMARY KEY,
  last_ok_at TEXT,
  last_error TEXT,
  last_error_at TEXT,
  detail TEXT
);
CREATE TABLE IF NOT EXISTS fx (
  day TEXT NOT NULL,
  currency TEXT NOT NULL,
  per_eur TEXT NOT NULL,
  PRIMARY KEY (day, currency)
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _s(v) -> str | None:
    return None if v is None else str(v)


class Database:
    def __init__(self, path: Path | str):
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        self.lock = threading.RLock()

    @contextmanager
    def tx(self):
        with self.lock:
            try:
                yield self.conn
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def q(self, sql: str, args=()) -> list[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(sql, args).fetchall()

    def one(self, sql: str, args=()) -> sqlite3.Row | None:
        rows = self.q(sql, args)
        return rows[0] if rows else None

    # documents

    def document_by_sha(self, sha: str):
        return self.one("SELECT * FROM documents WHERE sha256 = ?", (sha,))

    def add_document(self, *, sha256, kind, filename, via, received_at, message_id=None, sender=None,
                     subject=None, parent_id=None) -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO documents (sha256, kind, filename, message_id, sender, subject, received_at, via, status, parent_id)"
                " VALUES (?,?,?,?,?,?,?,?, 'pending', ?)",
                (sha256, kind, filename, message_id, sender, subject, received_at, via, parent_id))
            return cur.lastrowid

    def set_document_status(self, doc_id: int, status: str, provider: str | None):
        with self.tx() as c:
            c.execute("UPDATE documents SET status = ?, provider = ? WHERE id = ? OR parent_id = ?",
                      (status, provider, doc_id, doc_id))

    # invoices

    def _find_invoice(self, c, inv: InvoiceData):
        if inv.number:
            row = c.execute("SELECT * FROM invoices WHERE provider = ? AND number = ?", (inv.provider, inv.number)).fetchone()
            if row:
                return row
            return c.execute(
                "SELECT * FROM invoices WHERE provider = ? AND account = ? AND period = ? AND number IS NULL",
                (inv.provider, inv.account, inv.period)).fetchone()
        if inv.provider == "other":
            return c.execute(
                "SELECT * FROM invoices WHERE provider = 'other' AND vendor = ? AND period = ? AND total = ?",
                (inv.vendor, inv.period, str(inv.total))).fetchone()
        return c.execute(
            "SELECT * FROM invoices WHERE provider = ? AND account IN (?, '') AND period = ? ORDER BY number IS NULL LIMIT 1",
            (inv.provider, inv.account, inv.period)).fetchone()

    def upsert_invoice(self, inv: InvoiceData, document_id: int | None) -> int:
        with self.tx() as c:
            row = self._find_invoice(c, inv)
            if row is None:
                cur = c.execute(
                    "INSERT INTO invoices (provider, vendor, account, number, period, issued_on, due_on, currency, total,"
                    " subtotal, tax, confidence, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (inv.provider, inv.vendor, inv.account, inv.number, inv.period, _s(inv.issued_on), _s(inv.due_on),
                     inv.currency, str(inv.total), _s(inv.subtotal), _s(inv.tax), inv.confidence, now(), now()))
                inv_id = cur.lastrowid
            else:
                inv_id = row["id"]
                # an invoice PDF (has lines) is more authoritative than a notification email
                take_total = bool(inv.lines) or not c.execute(
                    "SELECT 1 FROM lines WHERE invoice_id = ?", (inv_id,)).fetchone()
                c.execute(
                    "UPDATE invoices SET number = COALESCE(?, number), account = CASE WHEN ? != '' THEN ? ELSE account END,"
                    " period = COALESCE(NULLIF(?, ''), period), issued_on = COALESCE(?, issued_on),"
                    " due_on = COALESCE(?, due_on), currency = CASE WHEN ? THEN ? ELSE currency END,"
                    " total = CASE WHEN ? THEN ? ELSE total END, subtotal = COALESCE(?, subtotal), tax = COALESCE(?, tax),"
                    " updated_at = ? WHERE id = ?",
                    (inv.number, inv.account, inv.account, inv.period, _s(inv.issued_on), _s(inv.due_on),
                     take_total, inv.currency, take_total, str(inv.total), _s(inv.subtotal), _s(inv.tax), now(), inv_id))
            if inv.lines:
                c.execute("DELETE FROM lines WHERE invoice_id = ?", (inv_id,))
                c.executemany(
                    "INSERT INTO lines (invoice_id, grp, description, quantity, unit, amount) VALUES (?,?,?,?,?,?)",
                    [(inv_id, ln.group, ln.description, _s(ln.quantity), ln.unit, str(ln.amount)) for ln in inv.lines])
            if document_id:
                c.execute("INSERT OR IGNORE INTO invoice_documents VALUES (?, ?)", (inv_id, document_id))
            inv_row = c.execute("SELECT number, period FROM invoices WHERE id = ?", (inv_id,)).fetchone()
            # events can arrive before their invoice, e.g. a past-due notice before the PDF
            c.execute(
                "UPDATE events SET invoice_id = ? WHERE invoice_id IS NULL AND provider = ? AND"
                " (invoice_number = ? OR (invoice_number IS NULL AND period = ?))",
                (inv_id, inv.provider, inv_row["number"], inv_row["period"]))
            if c.execute("SELECT 1 FROM events WHERE invoice_id = ? AND kind IN ('payment_failed', 'past_due')"
                         " AND resolved_at IS NULL", (inv_id,)).fetchone():
                c.execute("UPDATE invoices SET status = 'failed' WHERE id = ? AND status != 'paid'", (inv_id,))
            return inv_id

    def invoice_for_event(self, ev: EventData) -> int | None:
        if ev.invoice_number:
            row = self.one("SELECT id FROM invoices WHERE provider = ? AND number = ?", (ev.provider, ev.invoice_number))
            if row:
                return row["id"]
        if ev.period:
            row = self.one("SELECT id FROM invoices WHERE provider = ? AND period = ? ORDER BY id DESC", (ev.provider, ev.period))
            if row:
                return row["id"]
        return None

    def add_event(self, ev: EventData, document_id: int | None) -> int:
        inv_id = self.invoice_for_event(ev)
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO events (provider, kind, occurred_at, message, invoice_number, period, amount, currency,"
                " invoice_id, document_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (ev.provider, ev.kind, ev.occurred_at.isoformat(timespec="seconds"), ev.message, ev.invoice_number,
                 ev.period, _s(ev.amount), ev.currency, inv_id, document_id))
            if inv_id and ev.kind in {"payment_failed", "past_due"}:
                c.execute("UPDATE invoices SET status = 'failed', updated_at = ? WHERE id = ? AND status != 'paid'", (now(), inv_id))
            if inv_id and ev.kind == "paid":
                c.execute("UPDATE invoices SET status = 'paid', updated_at = ? WHERE id = ?", (now(), inv_id))
                c.execute("UPDATE events SET resolved_at = ? WHERE invoice_id = ? AND resolved_at IS NULL", (now(), inv_id))
            return cur.lastrowid

    def mark_paid(self, invoice_id: int):
        with self.tx() as c:
            c.execute("UPDATE invoices SET status = 'paid', updated_at = ? WHERE id = ?", (now(), invoice_id))
            c.execute("UPDATE events SET resolved_at = ? WHERE invoice_id = ? AND resolved_at IS NULL", (now(), invoice_id))

    def resolve_event(self, event_id: int):
        with self.tx() as c:
            c.execute("UPDATE events SET resolved_at = ? WHERE id = ?", (now(), event_id))

    # sources

    def source_ok(self, name: str, detail: str = ""):
        with self.tx() as c:
            c.execute("INSERT INTO sources (name, last_ok_at, detail) VALUES (?,?,?) ON CONFLICT(name) DO UPDATE SET"
                      " last_ok_at = excluded.last_ok_at, detail = excluded.detail, last_error = NULL", (name, now(), detail))

    def source_error(self, name: str, error: str):
        with self.tx() as c:
            c.execute("INSERT INTO sources (name, last_error, last_error_at) VALUES (?,?,?) ON CONFLICT(name) DO UPDATE SET"
                      " last_error = excluded.last_error, last_error_at = excluded.last_error_at", (name, error[:500], now()))
