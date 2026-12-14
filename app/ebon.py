"""Kassenbon-PDF (eBon) einlesen: Text per pdftotext, dann Zeile für Zeile auswerten.

Erwartetes Format (REWE-eBon, andere Händler mit gleichem Aufbau gehen auch):

    REWE Markt GmbH                         <- Kopf: Händler, Adresse
                                     EUR
    JOGHURT MILD0,1%              1,78 B    <- Artikel  Preis  Steuerkennzeichen
              2 Stk x    0,89               <- Mengenzeile gehört zum Artikel darüber
    BANANE CHIQUITA               1,87 B
         1,246 kg x    1,50 EUR/kg          <- Gewichtszeile ebenso
    APFEL BRAEBURN                0,83 B
         Handeingabe E-Bon   0,277 kg       <- an der Waage gewogen: nur das Gewicht
    PFAND 0,25 EURO               0,25 A *  <- * = kein Bonus, egal
    LEERGUT                      -0,75 A
    ----------------------------------------
    SUMME                    EUR    17,80
    Geg. VISA                EUR    17,80
    A=  19,0%   4,18   0,80   4,98          <- Steuertabelle: A/B -> 19 %/7 %
    27.11.2026   18:45      Bon-Nr.:1234

Es gibt keine KI und keine Texterkennung: Steht der Text im PDF, ist er exakt. Zur Sicherheit wird
geprüft, ob die Positionen die SUMME ergeben und ob die Steuertabelle dazu passt.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

AMOUNT = r"-?\d{1,4}(?:\.\d{3})*,\d{2}-?"
ITEM_LINE = re.compile(rf"^(?P<name>\S.*?)\s+(?P<price>{AMOUNT})\s+(?P<tax>[A-Z])(?:\s*\*+)?\s*$")
QTY_LINE = re.compile(
    r"^\s*(?P<qty>\d+(?:,\d+)?)\s*(?P<unit>Stk|St|kg|g|l)\.?\s*[xX×]\s*(?P<unit_price>\d+,\d{2})"
    r"(?:\s*EUR\s*/\s*(?:kg|l|Stk))?\s*(?P<total>" + AMOUNT + r")?\s*(?:[A-Z](?:\s*\*+)?)?\s*$",
    re.I,
)
# Waage an der Kasse: "Handeingabe E-Bon   0,794 kg" (Preis steht schon in der Artikelzeile darüber)
WEIGHT_LINE = re.compile(r"^\s*(?:[^\d\s][^\d]*?\s+)?(?P<kg>\d+,\d{1,3})\s*kg\s*$", re.I)
TOTAL_LINE = re.compile(rf"^\s*SUMME\b.*?(?P<amount>{AMOUNT})\s*$", re.I)
PAID_LINE = re.compile(rf"^\s*Geg(?:eben|\.)\s+(?P<method>.+?)\s+(?:EUR\s+)?(?P<amount>{AMOUNT})\s*$", re.I)
TAX_ROW = re.compile(
    rf"^\s*(?P<code>[A-Z])\s*=\s*(?P<rate>\d{{1,2}},\d)\s*%\s+(?P<net>{AMOUNT})\s+(?P<tax>{AMOUNT})\s+(?P<gross>{AMOUNT})\s*$"
)
DATE_TIME = re.compile(r"\b(?P<d>\d{2})\.(?P<m>\d{2})\.(?P<y>\d{4})\b(?:\s+(?P<t>\d{2}:\d{2}))?")
BON_NR = re.compile(r"Bon-?Nr\.?:?\s*(\d+)", re.I)
SEPARATOR = re.compile(r"^\s*[-=*_]{8,}\s*$")
PLZ_LINE = re.compile(r"^\d{5}\s+\S")
HEADER_NOISE = re.compile(r"(Telefon|Tel\.|UID|USt|Steuer-?Nr|www\.|@|^EUR$)", re.I)

PAYMENT_NAMES = [
    (re.compile(r"girocard|EC[- ]?(Karte|Cash)|Maestro|V\s?PAY|Debit", re.I), "Girocard"),
    (re.compile(r"VISA|Master|Kredit|AMEX|American", re.I), "Kreditkarte"),
    (re.compile(r"PayPal", re.I), "PayPal"),
    (re.compile(r"Bar", re.I), "Bar"),
]


class EbonError(Exception):
    """PDF lässt sich nicht als Kassenbon lesen."""


@dataclass
class Item:
    name: str
    price: float
    tax: str | None = None  # Steuerkennzeichen vom Bon (A, B …)
    vat: float | None = None  # Steuersatz in Prozent laut Steuertabelle (19.0, 7.0)
    qty: str | None = None  # "2 Stk x 0,89" bzw. "1,246 kg x 1,50 €/kg"


@dataclass
class Ebon:
    merchant: str | None = None
    branch: str | None = None
    date: str | None = None  # JJJJ-MM-TT
    time: str | None = None  # HH:MM
    bon_nr: str | None = None
    total: float | None = None
    paid: float | None = None
    payment: str | None = None
    items: list[Item] = field(default_factory=list)
    vat_rates: dict[str, float] = field(default_factory=dict)
    vat_gross: dict[str, float] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    unparsed: list[str] = field(default_factory=list)

    @property
    def items_sum(self) -> float:
        return round(sum(i.price for i in self.items), 2)

    @property
    def ok(self) -> bool:
        return not self.problems


def amount(text: str) -> float:
    """'1.234,56' -> 1234.56, '0,50-' -> -0.5"""
    t = text.strip()
    neg = t.startswith("-") or t.endswith("-")
    value = float(t.strip("-").replace(".", "").replace(",", "."))
    return round(-value if neg else value, 2)


def _fmt(v: float) -> str:
    return f"{v:.2f}".replace(".", ",") + " €"


def pdf_text(path: Path) -> str:
    """Text aus dem PDF in Original-Anordnung (Spalten bleiben erhalten)."""
    try:
        res = subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"],
            capture_output=True, timeout=30, check=False,
        )
    except FileNotFoundError as exc:  # pragma: no cover – im Container immer vorhanden
        raise EbonError("pdftotext fehlt (Paket poppler-utils).") from exc
    if res.returncode != 0:
        raise EbonError("PDF lässt sich nicht lesen: " + res.stderr.decode(errors="replace").strip()[:200])
    return res.stdout.decode("utf-8", errors="replace").replace("\f", "\n")


def _header(lines: list[str], ebon: Ebon) -> None:
    head = [re.sub(r"\s{2,}", " ", l.strip()) for l in lines]
    for line in head:
        if line and not HEADER_NOISE.search(line) and not re.search(r"\d", line):
            ebon.merchant = line
            break
    for i, line in enumerate(head):
        if PLZ_LINE.match(line):
            prev = head[i - 1] if i > 0 else ""
            ebon.branch = f"{prev}, {line}" if re.search(r"[A-Za-zäöüß]{3}.*\d", prev) else line
            break


def parse_text(text: str) -> Ebon:
    lines = [l.rstrip() for l in text.splitlines()]
    ebon = Ebon()

    # Kopf = alles vor der ersten Artikelzeile
    first_item = next((i for i, l in enumerate(lines) if ITEM_LINE.match(l)), None)
    if first_item is None:
        raise EbonError("Keine Artikelzeilen gefunden – ist das ein Kassenbon-PDF?")
    _header(lines[:first_item], ebon)

    # Artikel bis zur SUMME
    i = first_item
    while i < len(lines):
        line = lines[i]
        if TOTAL_LINE.match(line):
            break
        i += 1
        if not line.strip() or SEPARATOR.match(line):
            continue
        q = QTY_LINE.match(line)
        if q and ebon.items:
            item = ebon.items[-1]
            unit = q.group("unit")
            per = " €/" + unit.lower() if unit.lower() in ("kg", "g", "l") else ""
            item.qty = f"{q.group('qty')} {unit} x {q.group('unit_price')}{per or ' €'}"
            if q.group("total"):
                # Variante: Artikelzeile zeigt den Einzelpreis, Mengenzeile den Gesamtpreis
                item.price = amount(q.group("total"))
            continue
        w = WEIGHT_LINE.match(line)
        if w and ebon.items:
            item = ebon.items[-1]
            kg = float(w.group("kg").replace(",", "."))
            per_kg = f" à {item.price / kg:.2f} €/kg".replace(".", ",") if kg > 0 and item.price > 0 else ""
            item.qty = f"{w.group('kg')} kg{per_kg}"
            continue
        m = ITEM_LINE.match(line)
        if m:
            ebon.items.append(Item(name=re.sub(r"\s{2,}", " ", m.group("name").strip()),
                                   price=amount(m.group("price")), tax=m.group("tax")))
            continue
        ebon.unparsed.append(line.strip())

    # Fuß: Summe, Zahlung, Steuertabelle, Datum
    for line in lines[i:]:
        if ebon.total is None and (m := TOTAL_LINE.match(line)):
            ebon.total = amount(m.group("amount"))
        elif ebon.paid is None and (m := PAID_LINE.match(line)):
            ebon.paid = amount(m.group("amount"))
            method = m.group("method").strip()
            ebon.payment = next((name for pat, name in PAYMENT_NAMES if pat.search(method)), method)
        elif m := TAX_ROW.match(line):
            ebon.vat_rates[m.group("code")] = float(m.group("rate").replace(",", "."))
            ebon.vat_gross[m.group("code")] = amount(m.group("gross"))
        if ebon.date is None and (m := DATE_TIME.search(line)):
            ebon.date = f"{m.group('y')}-{m.group('m')}-{m.group('d')}"
            ebon.time = m.group("t")
        if ebon.bon_nr is None and (m := BON_NR.search(line)):
            ebon.bon_nr = m.group(1)

    for item in ebon.items:
        item.vat = ebon.vat_rates.get(item.tax or "")
        if item.vat is None and item.tax in ("A", "B") and not ebon.vat_rates:
            item.vat = 19.0 if item.tax == "A" else 7.0  # übliche Belegung, falls die Tabelle fehlt

    _check(ebon)
    return ebon


def _check(ebon: Ebon) -> None:
    p = ebon.problems
    if ebon.total is None:
        p.append("Keine SUMME gefunden.")
    elif abs(ebon.items_sum - ebon.total) > 0.005:
        p.append(f"Positionen ergeben {_fmt(ebon.items_sum)}, SUMME ist {_fmt(ebon.total)}.")
    if ebon.vat_gross:
        for code, gross in ebon.vat_gross.items():
            s = round(sum(i.price for i in ebon.items if i.tax == code), 2)
            if abs(s - gross) > 0.005:
                p.append(f"Steuer {code}: Positionen {_fmt(s)}, laut Steuertabelle {_fmt(gross)}.")
    if not ebon.date:
        p.append("Kein Datum gefunden.")
    if ebon.unparsed:
        p.append("Nicht erkannte Zeilen: " + " | ".join(ebon.unparsed[:5]))


def parse_pdf(path: Path) -> tuple[Ebon, str]:
    text = pdf_text(path)
    if len(text.strip()) < 20:
        raise EbonError("Das PDF enthält keinen Text (eingescannt?). Bitte den eBon als PDF hochladen.")
    return parse_text(text), text
