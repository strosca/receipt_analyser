"""Kategorien in der Datenbank: zuordnen, lernen, KI im Leerlauf fragen.

Rangfolge pro Position:
  1. manuell   – du hast diesen Bon-Text einmal zugeordnet (gilt für immer, für alle Bons)
  2. regel     – Schlagwort/Marke im Namen (categories.py)
  3. rabatt    – Rabatt/Coupon: gehört zur Position davor
  4. ki        – Vorschlag der lokalen KI (im Leerlauf, zum Bestätigen)
  5. haendler  – Laden ist eindeutig (Tankstelle, Apotheke, dm …)
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3

from . import categories as C
from .config import get_settings
from .db import get_db

log = logging.getLogger(__name__)

SOURCE_LABELS = {
    "manuell": "von dir",
    "regel": "automatisch",
    "rabatt": "Rabatt",
    "ki": "KI-Vorschlag",
    "haendler": "nach Laden",
}


def rules_fingerprint() -> str:
    """Ändern sich Regeln oder Abkürzungen (Update), werden alle Positionen neu eingeordnet."""
    data = json.dumps([C._RULE_TEXT, C.ABBREVIATIONS, [(p.pattern, c) for p, c in C.MERCHANT_DEFAULTS]], sort_keys=True)
    return hashlib.sha1(data.encode()).hexdigest()[:12]


def _learned(db: sqlite3.Connection, keys: set[str]) -> dict[str, sqlite3.Row]:
    if not keys:
        return {}
    rows = db.execute(
        f"SELECT * FROM products WHERE key IN ({','.join('?' * len(keys))})", tuple(keys)
    ).fetchall()
    return {r["key"]: r for r in rows}


def categorize_receipt(db: sqlite3.Connection, receipt_id: int) -> None:
    """Ordnet alle Positionen eines Bons ein (schnell, ohne KI)."""
    r = db.execute("SELECT merchant FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
    if not r:
        return
    items = db.execute(
        "SELECT id, name, price FROM items WHERE receipt_id = ? ORDER BY position", (receipt_id,)
    ).fetchall()
    keys = {C.product_key(i["name"]) for i in items}
    learned = _learned(db, keys)
    previous: str | None = None
    updates = []
    for i in items:
        key = C.product_key(i["name"])
        auto = C.categorize_name(i["name"], i["price"], r["merchant"], previous)
        code, source, disp = auto.code, auto.source, auto.display
        p = learned.get(key)
        if p is not None and p["display_name"]:
            disp = p["display_name"]
        if p is not None and p["source"] == "manuell" and p["category"]:
            code, source = p["category"], "manuell"
        elif source in ("regel", "rabatt"):
            pass
        elif p is not None and p["source"] == "ki" and p["category"]:
            code, source = p["category"], "ki"
        updates.append((key, disp, code, source, i["id"]))
        if code != "pf" and source != "rabatt":
            previous = code
    db.executemany(
        "UPDATE items SET product_key = ?, display_name = ?, category = ?, category_source = ? WHERE id = ?", updates
    )


def recategorize(db: sqlite3.Connection, only_missing: bool = False) -> int:
    sql = "SELECT DISTINCT receipt_id FROM items"
    if only_missing:
        sql += " WHERE product_key IS NULL"
    ids = [row[0] for row in db.execute(sql).fetchall()]
    for rid in ids:
        categorize_receipt(db, rid)
    return len(ids)


def startup() -> None:
    """Beim Start: neue Regeln anwenden bzw. noch nie eingeordnete Positionen einordnen."""
    fp = rules_fingerprint()
    with get_db() as db:
        row = db.execute("SELECT value FROM meta WHERE key = 'rules'").fetchone()
        full = not row or row[0] != fp
        n = recategorize(db, only_missing=not full)
        db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('rules', ?)", (fp,))
    if n:
        log.info("Kategorien: %d Bons %s eingeordnet", n, "neu" if full else "nachträglich")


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
    _reapply(db, [key])


def confirm_suggestions(db: sqlite3.Connection, source: str) -> int:
    """Alle KI- bzw. Laden-Vorschläge auf einmal als richtig übernehmen."""
    rows = db.execute(
        """SELECT product_key, MAX(category) AS category, MAX(display_name) AS display_name FROM items
            WHERE category_source = ? AND category IS NOT NULL GROUP BY product_key""",
        (source,),
    ).fetchall()
    for r in rows:
        db.execute(
            """INSERT INTO products (key, category, display_name, source) VALUES (?, ?, ?, 'manuell')
               ON CONFLICT(key) DO UPDATE SET category = excluded.category, source = 'manuell',
                   display_name = COALESCE(products.display_name, excluded.display_name), updated_at = datetime('now')""",
            (r["product_key"], r["category"], r["display_name"]),
        )
    _reapply(db, [r["product_key"] for r in rows])
    return len(rows)


def _reapply(db: sqlite3.Connection, keys: list[str]) -> None:
    for start in range(0, len(keys), 500):
        chunk = keys[start : start + 500]
        ids = db.execute(
            f"SELECT DISTINCT receipt_id FROM items WHERE product_key IN ({','.join('?' * len(chunk))})", chunk
        ).fetchall()
        for (rid,) in ids:
            categorize_receipt(db, rid)


# --------------------------------------------------------------------------- KI im Leerlauf

KI_SYSTEM = """Du ordnest Artikel von deutschen Kassenbons Kategorien zu. Die Namen sind oft abgekürzt
(z. B. "KNOBLAUCHBAG." = Knoblauchbaguette, "JG.SCHB." = jung, Scheiben, "TK" = Tiefkühl).

Kategorien (Code = Bedeutung):
{cats}

Antworte NUR mit JSON: {{"r":[{{"i":1,"k":"bb","n":"Knoblauchbaguette"}}]}}
- "i": Nummer des Artikels
- "k": Code der passenden Kategorie. Nur wenn du es wirklich nicht erkennen kannst: "so".
- "n": ausgeschriebener, gut lesbarer Artikelname auf Deutsch (Abkürzungen aufgelöst, normale Groß-/Kleinschreibung,
  Mengenangaben wie 500g behalten). Erfinde keine Marken."""

KI_USER = "Artikel (Laden: Bezeichnung auf dem Bon):\n{lines}"


def _ki_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "r": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "i": {"type": "integer"},
                        "k": {"type": "string", "enum": [c for c in C.SUBCATEGORIES if c != "pf"]},
                        "n": {"type": "string"},
                    },
                    "required": ["i", "k", "n"],
                },
            }
        },
        "required": ["r"],
    }


def pending_for_llm(db: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    """Artikel ohne Kategorie, die die KI noch nicht gesehen hat – die häufigsten zuerst."""
    return db.execute(
        """SELECT i.product_key AS key, MIN(i.name) AS name, MIN(r.merchant) AS merchant, COUNT(*) AS n
             FROM items i JOIN receipts r ON r.id = i.receipt_id
            WHERE i.category IS NULL AND i.product_key IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM products p WHERE p.key = i.product_key)
            GROUP BY i.product_key ORDER BY n DESC, MAX(r.purchase_date) DESC LIMIT ?""",
        (limit,),
    ).fetchall()


def count_pending_for_llm() -> int:
    with get_db() as db:
        return db.execute(
            """SELECT COUNT(DISTINCT product_key) FROM items
                WHERE category IS NULL AND product_key IS NOT NULL
                  AND product_key NOT IN (SELECT key FROM products)"""
        ).fetchone()[0]


def parse_ki_answer(content: str, n: int) -> dict[int, tuple[str, str]]:
    """{"r":[{"i":1,"k":"bb","n":"…"}]} -> {1: ("bb", "…")}. Ungültiges wird stillschweigend verworfen."""
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        start, end = content.find("{"), content.rfind("}")
        if start < 0 or end <= start:
            return {}
        try:
            data = json.loads(content[start : end + 1])
        except json.JSONDecodeError:
            return {}
    out: dict[int, tuple[str, str]] = {}
    for e in (data.get("r") if isinstance(data, dict) else None) or []:
        if not isinstance(e, dict):
            continue
        try:
            idx = int(e.get("i"))
        except (TypeError, ValueError):
            continue
        code = str(e.get("k") or "").strip().lower()
        name = str(e.get("n") or "").strip()
        if 1 <= idx <= n and code in C.SUBCATEGORIES and code != "pf":
            out[idx] = (code, name[:80])
    return out


_retry_after = 0.0  # nach einem KI-Fehler erst später wieder versuchen


async def llm_idle_batch(llm=None) -> bool:
    """Eine Runde: bis zu CATEGORY_BATCH unbekannte Artikel an die KI. True, wenn etwas getan wurde."""
    global _retry_after
    import time

    settings = get_settings()
    if not settings.category_llm or time.monotonic() < _retry_after:
        return False

    from .llm import get_llm, llm_lock

    with get_db() as db:
        pending = pending_for_llm(db, settings.category_batch)
    if not pending:
        return False
    cats = "\n".join(f"{code} = {C.main_label(main)}: {label}" for code, (main, label) in C.SUBCATEGORIES.items()
                     if code != "pf")
    lines = "\n".join(f"{n}. {p['merchant'] or '?'}: {p['name']}" for n, p in enumerate(pending, 1))
    llm = llm or get_llm()
    async with llm_lock:
        log.info("Kategorien: frage KI zu %d Artikeln", len(pending))
        try:
            resp = await llm.chat_json(KI_SYSTEM.format(cats=cats), KI_USER.format(lines=lines), _ki_schema())
        except Exception as exc:  # noqa: BLE001 – Leerlauf-Aufgabe darf nie den Worker stören
            log.warning("Kategorien: KI nicht verfügbar (%s), nächster Versuch in 15 Minuten", exc)
            _retry_after = time.monotonic() + 15 * 60
            return False
    answer = parse_ki_answer(resp.content, len(pending))
    with get_db() as db:
        for n, p in enumerate(pending, 1):
            code, name = answer.get(n, (None, ""))
            if code == "so":
                code = None  # "weiß nicht" -> bleibt offen für dich, wird aber nicht erneut gefragt
            db.execute(
                "INSERT OR IGNORE INTO products (key, category, display_name, source) VALUES (?, ?, ?, 'ki')",
                (p["key"], code, name or None),
            )
        _reapply(db, [p["key"] for p in pending])
    log.info("Kategorien: KI hat %d von %d Artikeln zugeordnet", sum(1 for c, _ in answer.values() if c != "so"), len(pending))
    return True
