import json
import logging
from datetime import date, datetime, timedelta, timezone

from .config import Settings
from .db import Database, now
from .fx import Converter
from .summary import add_months, load_invoices, median_or_none, provider_meta

log = logging.getLogger(__name__)

TEXT = {
    "en": {
        "payment_failed": "{name}: payment failed",
        "past_due": "{name}: invoice past due",
        "card_expired": "{name}: card on file expired",
        "missing": "{name}: invoice for {period} hasn't arrived",
        "spike": "{name}: {period} cost {amount} ({ratio}× usual)",
        "stale": "No data from {source} since {since}",
    },
    "tr": {
        "payment_failed": "{name}: ödeme alınamadı",
        "past_due": "{name}: fatura ödenmedi, vadesi geçti",
        "card_expired": "{name}: kayıtlı kartın süresi doldu",
        "missing": "{name}: {period} faturası gelmedi",
        "spike": "{name}: {period} tutarı {amount} (normalin {ratio} katı)",
        "stale": "{source} kaynağından {since} tarihinden beri veri yok",
    },
}


def render(kind: str, params: dict, lang: str) -> str:
    return TEXT.get(lang, TEXT["en"])[kind].format(**params)


def _candidates(db: Database, s: Settings, conv: Converter, today: date) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for ev in db.q("SELECT * FROM events WHERE resolved_at IS NULL AND kind IN ('payment_failed', 'past_due', 'card_expired')"):
        if ev["kind"] == "card_expired" and _billed_since(db, ev["provider"], ev["occurred_at"]):
            continue
        # a later past-due notice for the same invoice supersedes the first failure
        ref = ev["invoice_number"] or (f"inv{ev['invoice_id']}" if ev["invoice_id"] else f"ev{ev['id']}")
        key = f"payment:{ev['provider']}:{ref}"
        out[key] = {"kind": ev["kind"], "severity": "warning" if ev["kind"] == "card_expired" else "critical",
                    "provider": ev["provider"], "params": {"name": provider_meta(ev["provider"])["name"]},
                    "event_id": ev["id"]}

    invs = load_invoices(db, conv)
    by_p: dict[str, list] = {}
    for i in invs:
        by_p.setdefault(i.provider, []).append(i)
    for pid, items in by_p.items():
        meta = provider_meta(pid)
        if meta["cadence"] != "monthly":
            continue
        dated = [i for i in items if i.issued_on]
        if len(dated) >= 2:
            expected = add_months(dated[-1].issued_on, 1)
            if today > expected + timedelta(days=s.missing_grace_days):
                nxt = add_months(date.fromisoformat(dated[-1].period + "-01"), 1)
                period = f"{nxt.year:04d}-{nxt.month:02d}"
                out[f"missing:{pid}:{period}"] = {"kind": "missing", "severity": "warning", "provider": pid,
                                                   "params": {"name": meta["name"], "period": period}}
        by_period: dict[str, float] = {}
        for i in items:
            if i.base is not None:
                by_period[i.period] = by_period.get(i.period, 0.0) + float(i.base)
        ordered = sorted(by_period)
        if len(ordered) >= 3:
            last = ordered[-1]
            med = median_or_none([by_period[p] for p in ordered[-7:-1]])
            amount = by_period[last]
            if med and amount > med * s.spike_ratio and amount - med >= s.spike_min_delta:
                out[f"spike:{pid}:{last}"] = {
                    "kind": "spike", "severity": "warning", "provider": pid,
                    "params": {"name": meta["name"], "period": last, "amount": f"{amount:.2f} {conv.base}",
                               "ratio": f"{amount / med:.1f}"}}

    if s.imap_enabled:
        src = db.one("SELECT * FROM sources WHERE name = 'imap'")
        last_ok = src["last_ok_at"] if src else None
        if src and (last_ok is None or datetime.fromisoformat(last_ok) < datetime.now(timezone.utc) - timedelta(hours=s.stale_source_hours)):
            out["stale:imap"] = {"kind": "stale", "severity": "warning", "provider": None,
                                 "params": {"source": "IMAP", "since": (last_ok or "never")[:10]}}
    return out


def _billed_since(db: Database, provider: str, since: str) -> bool:
    """A later invoice that went through without a failure means the card was updated."""
    day = (datetime.fromisoformat(since) + timedelta(days=7)).date().isoformat()
    return bool(db.one("SELECT 1 FROM invoices WHERE provider = ? AND issued_on > ? AND status != 'failed'", (provider, day)))


def evaluate(db: Database, s: Settings, conv: Converter, today: date | None = None) -> list[int]:
    """Open alerts whose condition holds, auto-resolve those that no longer do. Returns new alert ids."""
    today = today or date.today()
    found = _candidates(db, s, conv, today)
    opened = []
    with db.tx() as c:
        for key, a in found.items():
            if c.execute("SELECT 1 FROM alerts WHERE key = ?", (key,)).fetchone():
                continue
            cur = c.execute(
                "INSERT INTO alerts (key, kind, severity, provider, title, detail, opened_at) VALUES (?,?,?,?,?,?,?)",
                (key, a["kind"], a["severity"], a["provider"], render(a["kind"], a["params"], s.language),
                 json.dumps({**a["params"], "event_id": a.get("event_id")}), now()))
            opened.append(cur.lastrowid)
        for row in c.execute("SELECT id, key, notified_at FROM alerts WHERE resolved_at IS NULL").fetchall():
            if row["key"] in found:
                continue
            # never-notified alerts that cleared themselves (e.g. mid-backfill) leave no trace
            if row["notified_at"] is None:
                c.execute("DELETE FROM alerts WHERE id = ?", (row["id"],))
            else:
                c.execute("UPDATE alerts SET resolved_at = ? WHERE id = ?", (now(), row["id"]))
    return opened


def dismiss(db: Database, alert_id: int):
    row = db.one("SELECT * FROM alerts WHERE id = ?", (alert_id,))
    if not row:
        return
    detail = json.loads(row["detail"] or "{}")
    with db.tx() as c:
        c.execute("UPDATE alerts SET resolved_at = ? WHERE id = ?", (now(), alert_id))
        if detail.get("event_id"):
            ev = c.execute("SELECT * FROM events WHERE id = ?", (detail["event_id"],)).fetchone()
            c.execute("UPDATE events SET resolved_at = ? WHERE id = ? OR (invoice_id IS NOT NULL AND invoice_id = ?)",
                      (now(), detail["event_id"], ev["invoice_id"] if ev else None))
            if ev and ev["invoice_id"]:
                c.execute("UPDATE invoices SET status = 'paid' WHERE id = ? AND status = 'failed'", (ev["invoice_id"],))


IMMEDIATE = {"payment_failed", "past_due", "card_expired"}


def notify_pending(db: Database, s: Settings, sender=None, settle_minutes: int = 15) -> int:
    """Payment problems go out at once; derived alerts wait until they have survived a while."""
    urls = [u.strip() for u in s.notify_urls.split(",") if u.strip()]
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=settle_minutes)).isoformat(timespec="seconds")
    pending = [a for a in db.q("SELECT * FROM alerts WHERE notified_at IS NULL AND resolved_at IS NULL")
               if a["kind"] in IMMEDIATE or a["opened_at"] <= cutoff]
    if not pending:
        return 0
    if not urls and sender is None:
        return 0
    if sender is None:
        import apprise
        ap = apprise.Apprise()
        for u in urls:
            ap.add(u)
        sender = lambda title, body: ap.notify(title=title, body=body)  # noqa: E731
    sent = 0
    for a in pending:
        icon = "🔴" if a["severity"] == "critical" else "🟡"
        if sender(f"{icon} cloudtab", a["title"]):
            with db.tx() as c:
                c.execute("UPDATE alerts SET notified_at = ? WHERE id = ?", (now(), a["id"]))
            sent += 1
    return sent
