"""Kategorien in der Datenbank: zuordnen, lernen, Vorschläge aus ähnlichen Artikeln.

Rangfolge pro Position:
  1. manuell   – du hast genau diesen Bon-Text einmal zugeordnet (gilt für immer, für alle Bons)
  2. regel     – Schlagwort/Marke/Abkürzung im Namen, passend zum Steuersatz (categories.py)
  3. rabatt    – Rabatt/Preisvorteil: gehört zur Position davor
  4. aehnlich  – Vorschlag: ähnlicher Bon-Text, den du schon zugeordnet hast ("LAMIAGRANDESALAM" ~ "LAMIAGRANDEMARGH")
  5. ki        – alter KI-Vorschlag aus früheren Versionen (wird nicht mehr erzeugt)
  6. haendler  – Laden ist eindeutig (Tankstelle, Apotheke, dm …)

Vorschläge (aehnlich, ki, haendler) zählen in der Auswertung schon mit, stehen aber unter „Zuordnen“ zum Bestätigen.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import sqlite3
from collections import defaultdict

from . import categories as C
from .db import get_db

log = logging.getLogger(__name__)

SOURCE_LABELS = {
    "manuell": "von dir",
    "regel": "automatisch",
    "rabatt": "Rabatt",
    "aehnlich": "Vorschlag",
    "ki": "Vorschlag",
    "haendler": "nach Laden",
}
SUGGESTION_SOURCES = ("aehnlich", "ki", "haendler")
SIMILAR_MIN = 0.5  # ab dieser Ähnlichkeit wird ein Vorschlag gemacht


def rules_fingerprint() -> str:
    """Ändern sich Regeln oder Abkürzungen (Update), werden alle Positionen neu eingeordnet."""
    data = json.dumps([C._RULE_TEXT, C.ABBREVIATIONS, sorted(C.NOT_AT_7), sorted(C.NOT_AT_19), "v3"], sort_keys=True)
    return hashlib.sha1(data.encode()).hexdigest()[:12]


# --------------------------------------------------------------------------- Lernen aus deinen Zuordnungen

def _grams(key: str) -> frozenset[str]:
    text = " " + " ".join(t for t in C.expand_tokens(key) if not C._SIZE_TOKEN.match(t)) + " "
    return frozenset(text[i : i + 3] for i in range(len(text) - 2))


class SimilarIndex:
    """Buchstaben-Dreiergruppen aller von dir zugeordneten Bon-Texte. Klein genug, um es im Speicher zu halten."""

    def __init__(self, rows: list[tuple[str, str]]):
        self.keys: list[str] = []
        self.codes: list[str] = []
        self.grams: list[frozenset[str]] = []
        self.index: dict[str, list[int]] = defaultdict(list)
        for key, code in rows:
            g = _grams(key)
            if not g:
                continue
            n = len(self.keys)
            self.keys.append(key)
            self.codes.append(code)
            self.grams.append(g)
            for gram in g:
                self.index[gram].append(n)

    def similar(self, key: str, vat: float | None = None, limit: int = 3) -> list[tuple[str, float, str]]:
        """[(Kategorie, Ähnlichkeit 0–1, ähnlicher Bon-Text)], je Kategorie der beste Treffer."""
        g = _grams(key)
        if not g:
            return []
        hits: dict[int, int] = defaultdict(int)
        for gram in g:
            for n in self.index.get(gram, ()):
                hits[n] += 1
        best: dict[str, tuple[float, str]] = {}
        for n, common in hits.items():
            if self.keys[n] == key:
                continue
            sim = common / math.sqrt(len(g) * len(self.grams[n]))
            code = self.codes[n]
            if not C.tax_fits(code, vat):
                continue
            if code not in best or sim > best[code][0]:
                best[code] = (sim, self.keys[n])
        ranked = sorted(((c, s, k) for c, (s, k) in best.items()), key=lambda x: -x[1])
        return ranked[:limit]


_index: SimilarIndex | None = None


def similar_index(db: sqlite3.Connection) -> SimilarIndex:
    global _index
    if _index is None:
        rows = db.execute(
            "SELECT key, category FROM products WHERE source = 'manuell' AND category IS NOT NULL AND category != 'pf'"
        ).fetchall()
        _index = SimilarIndex([(r[0], r[1]) for r in rows])
    return _index


def _invalidate_index() -> None:
    global _index
    _index = None


# --------------------------------------------------------------------------- Einordnen

def _learned(db: sqlite3.Connection, keys: set[str]) -> dict[str, sqlite3.Row]:
    if not keys:
        return {}
    keys_l = list(keys)
    out: dict[str, sqlite3.Row] = {}
    for start in range(0, len(keys_l), 500):
        chunk = keys_l[start : start + 500]
        for r in db.execute(f"SELECT * FROM products WHERE key IN ({','.join('?' * len(chunk))})", chunk):
            out[r["key"]] = r
    return out


def categorize_receipt(db: sqlite3.Connection, receipt_id: int) -> None:
    """Ordnet alle Positionen eines Bons ein (schnell, ohne Netzwerk)."""
    r = db.execute("SELECT merchant FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
    if not r:
        return
    items = db.execute(
        "SELECT id, name, price, vat FROM items WHERE receipt_id = ? ORDER BY position", (receipt_id,)
    ).fetchall()
    learned = _learned(db, {C.product_key(i["name"]) for i in items})
    index = similar_index(db)
    previous: str | None = None
    updates = []
    for i in items:
        key = C.product_key(i["name"])
        auto = C.categorize_name(i["name"], i["price"], r["merchant"], previous, i["vat"])
        code, source, disp = auto.code, auto.source, auto.display
        p = learned.get(key)
        if p is not None and p["display_name"]:
            disp = p["display_name"]
        if p is not None and p["source"] == "manuell" and p["category"]:
            code, source = p["category"], "manuell"
        elif source == "rabatt" or (source == "regel" and auto.weight >= 2):
            pass
        else:
            sim = index.similar(key, i["vat"], limit=1)
            if sim and sim[0][1] >= SIMILAR_MIN:
                code, source = sim[0][0], "aehnlich"
            elif source == "regel":
                pass  # schwacher Treffer (nur Obst/Geschmack) ist besser als nichts
            elif p is not None and p["source"] == "ki" and p["category"]:
                code, source = p["category"], "ki"
        updates.append((key, disp, code, source, i["id"]))
        if code != "pf" and source != "rabatt":
            previous = code
    db.executemany(
        "UPDATE items SET product_key = ?, display_name = ?, category = ?, category_source = ? WHERE id = ?", updates
    )


def recategorize(db: sqlite3.Connection, where: str = "1 = 1") -> int:
    ids = [row[0] for row in db.execute(f"SELECT DISTINCT receipt_id FROM items WHERE {where}").fetchall()]
    for rid in ids:
        categorize_receipt(db, rid)
    return len(ids)


def startup() -> None:
    """Beim Start: neue Regeln anwenden bzw. noch nie eingeordnete Positionen einordnen."""
    fp = rules_fingerprint()
    with get_db() as db:
        row = db.execute("SELECT value FROM meta WHERE key = 'rules'").fetchone()
        full = not row or row[0] != fp
        n = recategorize(db, "1 = 1" if full else "product_key IS NULL")
        db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('rules', ?)", (fp,))
    if n:
        log.info("Kategorien: %d Bons %s eingeordnet", n, "neu" if full else "nachträglich")


def _refresh_after_learning(db: sqlite3.Connection, keys: list[str]) -> None:
    """Gelernte Artikel überall übernehmen, und offene/vorgeschlagene Artikel mit dem neuen Wissen neu bewerten."""
    _invalidate_index()
    for start in range(0, len(keys), 500):
        chunk = keys[start : start + 500]
        ids = db.execute(
            f"SELECT DISTINCT receipt_id FROM items WHERE product_key IN ({','.join('?' * len(chunk))})", chunk
        ).fetchall()
        for (rid,) in ids:
            categorize_receipt(db, rid)
    recategorize(db, "category IS NULL OR category_source IN ('aehnlich', 'ki', 'haendler')")


def set_category(db: sqlite3.Connection, key: str, code: str | None, display: str | None = None) -> None:
    """Deine Zuordnung speichern und auf ALLE Bons mit diesem Artikel anwenden."""
    if code is not None and code not in C.SUBCATEGORIES:
        raise ValueError(f"Unbekannte Kategorie {code!r}")
    old = db.execute("SELECT display_name FROM products WHERE key = ?", (key,)).fetchone()
    display = (display or "").strip() or (old["display_name"] if old else None)
    db.execute(
        """INSERT INTO products (key, category, display_name, source, updated_at)
           VALUES (?, ?, ?, 'manuell', datetime('now'))
           ON CONFLICT(key) DO UPDATE SET category = excluded.category, display_name = excluded.display_name,
               source = 'manuell', updated_at = datetime('now')""",
        (key, code, display),
    )
    _refresh_after_learning(db, [key])


def confirm_suggestions(db: sqlite3.Connection, keys: list[str] | None = None) -> int:
    """Vorschläge als richtig übernehmen (alle oder nur die angegebenen Artikel)."""
    rows = db.execute(
        f"""SELECT product_key, MAX(category) AS category, MAX(display_name) AS display_name FROM items
             WHERE category_source IN ({','.join('?' * len(SUGGESTION_SOURCES))}) AND category IS NOT NULL
             GROUP BY product_key""",
        SUGGESTION_SOURCES,
    ).fetchall()
    if keys is not None:
        wanted = set(keys)
        rows = [r for r in rows if r["product_key"] in wanted]
    for r in rows:
        db.execute(
            """INSERT INTO products (key, category, display_name, source) VALUES (?, ?, ?, 'manuell')
               ON CONFLICT(key) DO UPDATE SET category = excluded.category, source = 'manuell',
                   display_name = COALESCE(products.display_name, excluded.display_name), updated_at = datetime('now')""",
            (r["product_key"], r["category"], r["display_name"]),
        )
    _refresh_after_learning(db, [r["product_key"] for r in rows])
    return len(rows)


def choices_for(db: sqlite3.Connection, key: str, name: str, vat: float | None, current: str | None) -> list[str]:
    """Kategorien für die Ein-Tipp-Auswahl: aktueller Vorschlag, Ähnliche, Regeln, typische je Steuersatz."""
    similar = [c for c, s, _ in similar_index(db).similar(key, vat, limit=3) if s >= 0.3]
    return C.quick_choices(name, vat, [current, *similar] if current else similar)
