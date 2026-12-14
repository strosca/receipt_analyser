"""Auswertung: Zeiträume (Woche … Jahr) und Summen nach Kategorie, Händler und Artikel.

Die Datenmengen eines Haushalts sind klein (ein paar tausend Positionen pro Jahr), deshalb wird in Python
gerechnet statt in SQL. Das hält die Logik (Händler vereinheitlichen, Filter, Vergleich) einfach.
"""
from __future__ import annotations

import math
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import categories as C

PERIODS = {"woche": "Woche", "monat": "Monat", "quartal": "Quartal", "halbjahr": "Halbjahr", "jahr": "Jahr"}
TREND_LENGTH = {"woche": 12, "monat": 12, "quartal": 8, "halbjahr": 6, "jahr": 5}
MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
          "November", "Dezember"]
MONTHS_SHORT = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]
COUNTED_STATUS = ("fertig", "pruefen")
NO_ITEMS_NAME = "(Bon ohne Positionen)"


# --------------------------------------------------------------------------- Zeiträume

@dataclass(frozen=True)
class Period:
    kind: str
    start: date
    end: date  # exklusiv

    @property
    def days(self) -> int:
        return (self.end - self.start).days

    def shift(self, n: int) -> "Period":
        return period_of(self.kind, _add(self.kind, self.start, n))

    @property
    def label(self) -> str:
        s, k = self.start, self.kind
        if k == "woche":
            last = self.end - timedelta(days=1)
            return f"KW {s.isocalendar().week} · {s:%d.%m.}–{last:%d.%m.%Y}"
        if k == "monat":
            return f"{MONTHS[s.month - 1]} {s.year}"
        if k == "quartal":
            return f"{(s.month - 1) // 3 + 1}. Quartal {s.year}"
        if k == "halbjahr":
            return f"{1 if s.month == 1 else 2}. Halbjahr {s.year}"
        return str(s.year)

    @property
    def short(self) -> str:
        s, k = self.start, self.kind
        if k == "woche":
            return f"KW{s.isocalendar().week}"
        if k == "monat":
            return MONTHS_SHORT[s.month - 1]
        if k == "quartal":
            return f"Q{(s.month - 1) // 3 + 1} {s:%y}"
        if k == "halbjahr":
            return f"H{1 if s.month == 1 else 2} {s:%y}"
        return str(s.year)


def _add(kind: str, d: date, n: int) -> date:
    if kind == "woche":
        return d + timedelta(weeks=n)
    months = {"monat": 1, "quartal": 3, "halbjahr": 6, "jahr": 12}[kind] * n
    m = d.month - 1 + months
    return date(d.year + m // 12, m % 12 + 1, 1)


def period_of(kind: str, d: date) -> Period:
    if kind not in PERIODS:
        kind = "monat"
    if kind == "woche":
        start = d - timedelta(days=d.weekday())
        return Period(kind, start, start + timedelta(days=7))
    size = {"monat": 1, "quartal": 3, "halbjahr": 6, "jahr": 12}[kind]
    start = date(d.year, (d.month - 1) // size * size + 1, 1)
    return Period(kind, start, _add(kind, start, 1))


# --------------------------------------------------------------------------- Daten

_PIECES = re.compile(r"^\s*(\d+)\s*(?:Stk|St)\b", re.I)
_KG = re.compile(r"^\s*(\d+(?:,\d+)?)\s*kg\b", re.I)


@dataclass
class Row:
    day: date
    receipt_id: int
    merchant: str
    name: str
    key: str
    code: str | None
    price: float
    qty: str | None = None  # "2 Stk x 0,89 €" / "0,794 kg à 2,49 €/kg" vom Bon

    @property
    def pieces(self) -> int:
        """Stückzahl: "2 Stk x 0,89" = 2, gewogene Ware = 0 (zählt als kg), Rabatte = 0."""
        if self.price <= 0 or self.kg:
            return 0
        m = _PIECES.match(self.qty or "")
        return int(m.group(1)) if m else 1

    @property
    def kg(self) -> float:
        m = _KG.match(self.qty or "")
        return float(m.group(1).replace(",", ".")) if m and self.price > 0 else 0.0

    @property
    def main(self) -> str:
        return C.main_of(self.code) if self.code else "offen"


def load_rows(db: sqlite3.Connection, start: date, end: date) -> list[Row]:
    rows = db.execute(
        f"""SELECT r.id, r.purchase_date, r.merchant, r.total, i.name, i.display_name, i.product_key,
                   i.category, i.price, i.qty
              FROM receipts r LEFT JOIN items i ON i.receipt_id = r.id
             WHERE r.status IN ({','.join('?' * len(COUNTED_STATUS))})
               AND r.purchase_date >= ? AND r.purchase_date < ?""",
        (*COUNTED_STATUS, start.isoformat(), end.isoformat()),
    ).fetchall()
    out = []
    for r in rows:
        try:
            day = date.fromisoformat(r["purchase_date"][:10])
        except ValueError:
            continue
        merchant = C.merchant_group(r["merchant"])
        if r["name"] is None:  # Bon ohne Positionen: Gesamtsumme zählt trotzdem
            if r["total"]:
                out.append(Row(day, r["id"], merchant, NO_ITEMS_NAME, NO_ITEMS_NAME,
                               C.merchant_default(r["merchant"]), float(r["total"])))
            continue
        out.append(Row(day, r["id"], merchant, r["display_name"] or r["name"], r["product_key"] or r["name"],
                       r["category"], float(r["price"]), r["qty"]))
    return out


# --------------------------------------------------------------------------- Auswertung

@dataclass
class Bar:
    key: str
    label: str
    color: str  # Hauptkategorie (bestimmt die Farbe)
    amount: float
    share: float = 0.0  # Anteil an der Gesamtsumme
    width: float = 0.0  # Balkenbreite relativ zum größten Wert (0–100)
    prev: float | None = None
    delta: float | None = None  # in Prozent
    href: str | None = None
    parts: list[tuple[str, str, float, float]] = field(default_factory=list)  # (main, Label, Betrag, Anteil%)
    count: int = 0  # Stück (bei Artikeln) bzw. Einkäufe (bei Händlern)
    kg: float = 0.0  # gewogene Menge (Obst, Gemüse an der Waage)
    extra: str = ""

    @property
    def amount_text(self) -> str:
        """'3×', '1,07 kg' oder '2× · 0,5 kg'"""
        kg = f"{self.kg:.2f}".rstrip("0").rstrip(".").replace(".", ",") + " kg" if self.kg else ""
        if self.count and kg:
            return f"{self.count}× · {kg}"
        return kg or f"{self.count}×"


@dataclass
class TrendCol:
    period: Period
    total: float
    parts: list[tuple[str, str, float]]  # (main, Label, Betrag) in fester Reihenfolge
    height: float = 0.0  # Prozent der Diagrammhöhe
    current: bool = False
    tooltip: str = ""


def _main_order() -> list[str]:
    return [*C.MAIN_CATEGORIES.keys(), "offen"]


def main_title(main: str) -> str:
    return "Nicht zugeordnet" if main == "offen" else C.main_label(main)


def _filter(rows: list[Row], cat: str | None, merchant: str | None) -> list[Row]:
    out = []
    for r in rows:
        if r.code == "pf":
            continue
        if merchant and r.merchant != merchant:
            continue
        if cat:
            if cat in C.SUBCATEGORIES and r.code != cat:
                continue
            if cat not in C.SUBCATEGORIES and r.main != cat:
                continue
        out.append(r)
    return out


def _pct(now: float, before: float | None) -> float | None:
    if before is None or abs(before) < 0.005:
        return None
    return (now - before) / abs(before) * 100


def _nice_scale(v: float) -> tuple[float, list[float]]:
    """Runde Obergrenze und Hilfslinien: 437 € -> 500 € mit Linien bei 100, 200 … 500."""
    if v <= 0:
        return 100.0, [25.0, 50.0, 75.0, 100.0]
    for step in (5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 2500, 5000, 10000, 20000, 50000, 100000):
        if v <= step * 5:
            top = math.ceil(v / step) * step
            return float(top), [float(step * i) for i in range(1, int(top / step) + 1)]
    return v, [v]


def _fmt(v: float) -> str:
    s = f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} €"


def build_dashboard(db: sqlite3.Connection, kind: str, anchor: date, cat: str | None, merchant: str | None,
                    today: date | None = None, link=None) -> dict:
    """Alles, was die Auswertungsseite braucht. link(**params) baut URLs mit geänderten Filtern."""
    today = today or date.today()
    link = link or (lambda **kw: "")
    period = period_of(kind, anchor)
    kind = period.kind
    n_trend = TREND_LENGTH[kind]
    first = period.shift(-(n_trend - 1))
    prev = period.shift(-1)
    all_rows = load_rows(db, min(first.start, prev.start), period.end)

    is_current = period.start <= today < period.end
    # Laufender Zeitraum: mit dem gleichen Abschnitt der Vorperiode vergleichen (fair statt "halber Monat vs. ganzer")
    elapsed = (today - period.start).days + 1 if is_current else period.days
    prev_end = min(prev.end, prev.start + timedelta(days=elapsed))

    rows_all_cat = [r for r in all_rows if period.start <= r.day < period.end]
    rows = _filter(rows_all_cat, cat, merchant)
    prev_rows = _filter([r for r in all_rows if prev.start <= r.day < prev_end], cat, merchant)

    total = round(sum(r.price for r in rows), 2)
    prev_total = round(sum(r.price for r in prev_rows), 2)
    receipts = {r.receipt_id for r in rows}
    weeks = max(elapsed / 7, 1 / 7)

    # ---- Verlauf
    trend: list[TrendCol] = []
    order = _main_order()
    for i in range(n_trend):
        p = first.shift(i)
        sums: dict[str, float] = defaultdict(float)
        for r in _filter([r for r in all_rows if p.start <= r.day < p.end], cat, merchant):
            sums[r.main] += r.price
        parts = [(m, main_title(m), round(sums[m], 2)) for m in order if sums.get(m, 0) > 0.004]
        col = TrendCol(p, round(sum(sums.values()), 2), parts, current=p == period)
        col.tooltip = f"{p.label}: {_fmt(col.total)}" + "".join(f"\n{lbl}: {_fmt(a)}" for _, lbl, a in parts)
        trend.append(col)
    trend_max, trend_ticks = _nice_scale(max((c.total for c in trend), default=0))
    for c in trend:
        c.height = max(0.0, c.total / trend_max * 100)

    # ---- Wofür: Haupt-, Unterkategorien oder Artikel (je nach Filter)
    def grouped(rs: list[Row], level: str) -> dict[str, float]:
        g: dict[str, float] = defaultdict(float)
        for r in rs:
            g[r.main if level == "main" else (r.code or "offen") if level == "sub" else r.key] += r.price
        return g

    if cat is None:
        level = "main"
    elif cat in C.SUBCATEGORIES:
        level = "product"
    else:
        level = "sub"
    now_g, prev_g = grouped(rows, level), grouped(prev_rows, level)
    cat_bars: list[Bar] = []
    names: dict[str, str] = {}
    counts: dict[str, int] = defaultdict(int)
    kgs: dict[str, float] = defaultdict(float)
    for r in rows:
        names.setdefault(r.key, r.name)
        k = r.key if level == "product" else (r.main if level == "main" else (r.code or "offen"))
        counts[k] += r.pieces
        kgs[k] += r.kg
    for key, amount in now_g.items():
        if level == "main":
            label, color = main_title(key), key
            href = link(k=key)
        elif level == "sub":
            label = C.label_of(key) if key != "offen" else "Nicht zugeordnet"
            color = C.main_of(key) if key != "offen" else "offen"
            href = link(k=key) if key != "offen" else "/zuordnen"
        else:
            label, color, href = names.get(key, key), C.main_of(cat), None
        cat_bars.append(Bar(key, label, color, round(amount, 2), prev=round(prev_g.get(key, 0.0), 2),
                            href=href, count=counts.get(key, 0), kg=round(kgs.get(key, 0.0), 3)))
    cat_bars.sort(key=lambda b: -b.amount)
    if level == "product":
        cat_bars = cat_bars[:25]

    # ---- Wo: Händler, jeweils aufgeteilt nach Hauptkategorie
    merch: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    merch_receipts: dict[str, set] = defaultdict(set)
    for r in rows:
        merch[r.merchant][r.main] += r.price
        merch_receipts[r.merchant].add(r.receipt_id)
    prev_merch: dict[str, float] = defaultdict(float)
    for r in prev_rows:
        prev_merch[r.merchant] += r.price
    merch_bars = []
    for name, parts in merch.items():
        amount = round(sum(parts.values()), 2)
        b = Bar(name, name, "lebensmittel", amount, prev=round(prev_merch.get(name, 0.0), 2),
                href=link(h=name), count=len(merch_receipts[name]))
        positive = sum(v for v in parts.values() if v > 0) or 1
        b.parts = [(m, main_title(m), round(parts[m], 2), parts[m] / positive * 100)
                   for m in order if parts.get(m, 0) > 0.004]
        merch_bars.append(b)
    merch_bars.sort(key=lambda b: -b.amount)

    for bars in (cat_bars, merch_bars):
        top = max((b.amount for b in bars), default=0) or 1
        for b in bars:
            b.share = b.amount / total * 100 if total else 0
            b.width = max(0.0, b.amount / top * 100)
            b.delta = _pct(b.amount, b.prev) if b.prev else None

    # ---- Top-Artikel (nur wenn nicht schon die Artikelliste gezeigt wird)
    products: list[Bar] = []
    if level != "product":
        pg: dict[str, list[Row]] = defaultdict(list)
        for r in rows:
            if r.price > 0 and r.key != NO_ITEMS_NAME:
                pg[r.key].append(r)
        for key, rs in pg.items():
            amount = round(sum(r.price for r in rs), 2)
            code = rs[-1].code
            products.append(Bar(key, rs[-1].name, rs[-1].main, amount, count=sum(r.pieces for r in rs),
                                kg=round(sum(r.kg for r in rs), 3),
                                extra=C.short_of(code) if code else "Nicht zugeordnet"))
        products.sort(key=lambda b: (-b.amount, -b.count))
        products = products[:15]

    # ---- Hinweise
    pfand = round(sum(r.price for r in rows_all_cat if r.code == "pf" and (not merchant or r.merchant == merchant)), 2)
    unassigned = round(sum(r.price for r in rows if r.code is None and r.key != NO_ITEMS_NAME), 2)
    review = db.execute(
        "SELECT COUNT(*) FROM receipts WHERE status = 'pruefen' AND purchase_date >= ? AND purchase_date < ?",
        (period.start.isoformat(), period.end.isoformat()),
    ).fetchone()[0]
    undated = db.execute(
        "SELECT COUNT(*) FROM receipts WHERE status IN ('fertig','pruefen') AND purchase_date IS NULL"
    ).fetchone()[0]

    legend = [(m, main_title(m)) for m in order if any(p[0] == m for c in trend for p in c.parts)]

    return {
        "period": period,
        "prev": prev,
        "is_current": is_current,
        "compare_note": (f"ggü. {prev.label} bis {(prev_end - timedelta(days=1)):%d.%m.}" if is_current
                         else f"ggü. {prev.label}"),
        "total": total,
        "prev_total": prev_total,
        "delta": _pct(total, prev_total),
        "per_week": total / weeks,
        "n_receipts": len(receipts),
        "avg_receipt": total / len(receipts) if receipts else None,
        "trend": trend,
        "trend_ticks": trend_ticks,
        "trend_max": trend_max,
        "legend": legend,
        "level": level,
        "cat_bars": cat_bars,
        "merch_bars": merch_bars,
        "products": products,
        "pfand": pfand,
        "unassigned": unassigned,
        "review": review,
        "undated": undated,
    }
