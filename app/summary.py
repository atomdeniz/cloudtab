import re
import statistics
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import yaml

from .db import Database
from .fx import Converter
from .providers import BY_ID


def periods_back(today: date, n: int) -> list[str]:
    y, m = today.year, today.month
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return out[::-1]


def add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(y, m, day)
        except ValueError:
            continue
    raise ValueError(d)


@dataclass
class Inv:
    id: int
    provider: str
    vendor: str
    number: str | None
    period: str
    issued_on: date | None
    currency: str
    total: Decimal
    base: Decimal | None
    status: str
    confidence: str

    @property
    def key(self) -> str:
        return self.provider


def load_invoices(db: Database, conv: Converter) -> list[Inv]:
    out = []
    for r in db.q("SELECT * FROM invoices ORDER BY COALESCE(issued_on, period || '-01')"):
        issued = date.fromisoformat(r["issued_on"]) if r["issued_on"] else None
        total = Decimal(r["total"])
        out.append(Inv(
            id=r["id"], provider=r["provider"], vendor=r["vendor"], number=r["number"], period=r["period"],
            issued_on=issued, currency=r["currency"], total=total,
            base=conv.convert(total, r["currency"], issued or f"{r['period']}-01"),
            status=r["status"], confidence=r["confidence"]))
    return out


def provider_meta(pid: str) -> dict:
    p = BY_ID.get(pid)
    return {"id": pid, "name": p.name if p else pid, "color": p.color if p else "#888888",
            "cadence": p.cadence if p else "irregular"}


def _f(d: Decimal | None) -> float | None:
    return None if d is None else round(float(d), 2)


def monthly_estimate(invs: list[Inv]) -> Decimal | None:
    vals = [i.base for i in invs[-3:] if i.base is not None]
    return sum(vals) / len(vals) if vals else None


def load_rules(path: Path) -> list[tuple[re.Pattern, str]]:
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text()) or {}
    return [(re.compile(r["match"], re.I), r["category"]) for r in data.get("categories", []) if r.get("match")]


def categorize(desc: str, rules) -> str:
    for rx, cat in rules:
        if rx.search(desc):
            return cat
    return re.sub(r"^\d+x\s+", "", desc).strip()


def build_summary(db: Database, conv: Converter, today: date, rules_path: Path | None = None, months: int = 13) -> dict:
    invs = load_invoices(db, conv)
    periods = periods_back(today, months)
    current = periods[-1]
    by_provider: dict[str, list[Inv]] = {}
    for i in invs:
        by_provider.setdefault(i.key, []).append(i)

    series, estimated = {}, {}
    for key, items in by_provider.items():
        row = [0.0] * len(periods)
        est = [False] * len(periods)
        for i in items:
            if i.period in periods and i.base is not None:
                row[periods.index(i.period)] += float(i.base)
        meta = provider_meta(key)
        if meta["cadence"] == "monthly" and items:
            last_period = max(i.period for i in items)
            guess = monthly_estimate(items)
            # bills arrive after the month ends, so the last two months may not be invoiced yet
            for p in periods[-2:]:
                if p > last_period and guess is not None:
                    idx = periods.index(p)
                    row[idx], est[idx] = float(guess), True
        series[key] = [round(v, 2) for v in row]
        estimated[key] = est

    keys = sorted(series, key=lambda k: -sum(series[k]))
    totals = [round(sum(series[k][j] for k in keys), 2) for j in range(len(periods))]
    closed = periods[:-1][-12:]
    year_total = sum(totals[periods.index(p)] for p in closed)
    year_actual = sum(float(i.base) for i in invs if i.period in closed and i.base is not None)
    cur_idx, last_idx = len(periods) - 1, len(periods) - 2
    first = min((i.period for i in invs), default=None)
    covered = sum(1 for p in closed if first and p >= first)

    recurring = once = Decimal(0)
    for i in invs:
        if i.period in closed and i.base is not None:
            if provider_meta(i.provider)["cadence"] == "monthly":
                recurring += i.base
            else:
                once += i.base

    providers = []
    for key in keys:
        items = by_provider[key]
        last = items[-1]
        providers.append({
            **provider_meta(key),
            "last": invoice_row(last),
            "spark": series[key][:-1][-12:],
            "count": len(items),
            "failed": sum(1 for i in items if i.status == "failed"),
        })

    return {
        "today": today.isoformat(),
        "base_currency": conv.base,
        "periods": periods,
        "providers": providers,
        "series": series,
        "estimated": estimated,
        "totals": totals,
        "kpi": {
            "current": {"period": current, "amount": totals[cur_idx],
                        "estimated": any(estimated[k][cur_idx] for k in keys),
                        "split": [{"provider": k, "amount": series[k][cur_idx]} for k in keys if series[k][cur_idx] > 0]},
            "last": {"period": periods[last_idx], "amount": totals[last_idx],
                     "estimated": any(estimated[k][last_idx] for k in keys),
                     "previous": totals[last_idx - 1] if last_idx > 0 else None},
            "year": {"amount": round(year_total, 2), "actual": round(year_actual, 2),
                     "months": covered,
                     "monthly_avg": round(year_actual / max(covered, 1), 2),
                     "recurring": _f(recurring), "irregular": _f(once)},
        },
        "upcoming": upcoming(by_provider, today),
        "breakdown": breakdown(db, conv, closed, load_rules(rules_path) if rules_path else []),
        "unconverted": [invoice_row(i) for i in invs if i.base is None],
    }


def invoice_row(i: Inv) -> dict:
    return {"id": i.id, "provider": i.provider, "vendor": i.vendor, "number": i.number, "period": i.period,
            "issued_on": i.issued_on.isoformat() if i.issued_on else None, "currency": i.currency,
            "total": _f(i.total), "base": _f(i.base), "status": i.status, "confidence": i.confidence}


def upcoming(by_provider: dict[str, list[Inv]], today: date, horizon: int = 60) -> list[dict]:
    out = []
    for key, items in by_provider.items():
        meta = provider_meta(key)
        dated = [i for i in items if i.issued_on]
        if not dated:
            continue
        last = dated[-1]
        if meta["cadence"] == "monthly":
            steps = 1
            while add_months(last.issued_on, steps) < today - timedelta(days=3):
                steps += 1
            nxt = add_months(last.issued_on, steps)
            per = add_months(date.fromisoformat(last.period + "-01"), steps)
            est = monthly_estimate(items)
            out.append({"provider": key, "date": nxt.isoformat(), "kind": "monthly", "period": f"{per.year:04d}-{per.month:02d}",
                        "amount": _f(est), "estimated": True,
                        "failed_before": any(i.status == "failed" for i in items[-2:])})
        else:
            for i in dated:
                renew = add_months(i.issued_on, 12)
                if today <= renew <= today + timedelta(days=horizon * 6):
                    out.append({"provider": key, "date": renew.isoformat(), "kind": "yearly",
                                "amount": _f(i.base), "estimated": True, "invoice_id": i.id,
                                "vendor": i.vendor, "failed_before": False})
    return sorted(out, key=lambda u: u["date"])


def breakdown(db: Database, conv: Converter, periods: list[str], rules) -> list[dict]:
    if not periods:
        return []
    marks = ",".join("?" * len(periods))
    agg: dict[tuple[str, str], Decimal] = {}
    covered = set()
    for r in db.q(f"SELECT l.description, l.amount, i.id, i.provider, i.currency, i.issued_on, i.period, i.subtotal, i.total"
                  f" FROM lines l JOIN invoices i ON i.id = l.invoice_id WHERE i.period IN ({marks})", periods):
        amount = Decimal(r["amount"])
        # line items are often net of tax; scale them so the breakdown adds up to what was paid
        if r["subtotal"] and Decimal(r["subtotal"]) > 0:
            amount = amount * Decimal(r["total"]) / Decimal(r["subtotal"])
        base = conv.convert(amount, r["currency"], r["issued_on"] or f"{r['period']}-01")
        if base is None:
            continue
        k = (categorize(r["description"], rules), r["provider"])
        agg[k] = agg.get(k, Decimal(0)) + base
        covered.add(r["id"])
    for r in db.q(f"SELECT * FROM invoices WHERE period IN ({marks})", periods):
        if r["id"] in covered:
            continue
        base = conv.convert(Decimal(r["total"]), r["currency"], r["issued_on"] or f"{r['period']}-01")
        if base is None:
            continue
        k = (categorize(r["vendor"], rules) if r["vendor"] else "", r["provider"])
        agg[k] = agg.get(k, Decimal(0)) + base
    total = sum(agg.values()) or Decimal(1)
    # an empty label means invoices without line items; the UI names them per provider
    rows = [{"label": k[0], "provider": k[1], "amount": _f(v), "share": round(float(v / total) * 100, 1)}
            for k, v in agg.items() if v > 0]
    return sorted(rows, key=lambda r: -r["amount"])


def median_or_none(vals: list[float]) -> float | None:
    vals = [v for v in vals if v > 0]
    return statistics.median(vals) if vals else None
