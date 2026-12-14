from app import categorizer
from app.db import get_db, init_db


def _receipt(db, rid, merchant, items, day="2026-11-03"):
    """items: (Name, Preis) oder (Name, Preis, Steuersatz)"""
    db.execute(
        "INSERT INTO receipts (id, file_path, mime_type, file_hash, status, merchant, purchase_date, total)"
        " VALUES (?, 'x.pdf', 'application/pdf', ?, 'fertig', ?, ?, ?)",
        (rid, f"h{rid}", merchant, day, sum(i[1] for i in items)),
    )
    db.executemany(
        "INSERT INTO items (receipt_id, position, name, price, vat) VALUES (?, ?, ?, ?, ?)",
        [(rid, n, i[0], i[1], i[2] if len(i) > 2 else None) for n, i in enumerate(items, 1)],
    )
    categorizer.categorize_receipt(db, rid)


def _cat(db, name):
    return db.execute("SELECT category, category_source, display_name FROM items WHERE name = ?", (name,)).fetchone()


def test_manual_assignment_applies_to_all_receipts():
    init_db()
    with get_db() as db:
        _receipt(db, 1, "REWE", [("XYZ SPEZIAL 3", 2.49), ("RABATT", -0.5)])
        _receipt(db, 2, "REWE", [("XYZ SPEZIAL 3", 2.49)])
        assert _cat(db, "XYZ SPEZIAL 3")["category"] is None
        categorizer.set_category(db, "XYZ SPEZIAL 3", "sw", "Spezial-Riegel")
        rows = db.execute("SELECT category, category_source, display_name FROM items WHERE name='XYZ SPEZIAL 3'").fetchall()
        assert {tuple(r) for r in rows} == {("sw", "manuell", "Spezial-Riegel")}
        assert tuple(_cat(db, "RABATT"))[:2] == ("sw", "rabatt")  # Rabatt folgt der Position davor
        _receipt(db, 3, "REWE", [("XYZ SPEZIAL 3", 2.29)])  # neuer Bon kennt den Artikel sofort
        assert db.execute("SELECT category FROM items WHERE receipt_id = 3").fetchone()[0] == "sw"


def test_manual_beats_rule():
    init_db()
    with get_db() as db:
        _receipt(db, 1, "REWE", [("MILKA ALPENMILCH", 1.29)])
        assert _cat(db, "MILKA ALPENMILCH")["category"] == "sw"
        categorizer.set_category(db, "MILKA ALPENMILCH", "mk")
        assert tuple(_cat(db, "MILKA ALPENMILCH"))[:2] == ("mk", "manuell")


def test_similar_items_get_suggestions_and_can_be_confirmed():
    init_db()
    with get_db() as db:
        _receipt(db, 1, "REWE", [("QWERTZPANNA KLASS", 2.0, 7.0), ("QWERTZPANNA SPEZ", 2.2, 7.0),
                                 ("ASDF ZUBEHOER", 3.0, 19.0)])
        assert _cat(db, "QWERTZPANNA SPEZ")["category"] is None
        categorizer.set_category(db, "QWERTZPANNA KLASS", "tk")
        # ähnlicher Bon-Text bekommt sofort einen Vorschlag, unähnlicher nicht
        assert tuple(_cat(db, "QWERTZPANNA SPEZ"))[:2] == ("tk", "aehnlich")
        assert _cat(db, "ASDF ZUBEHOER")["category"] is None
        assert categorizer.confirm_suggestions(db) == 1
        assert tuple(_cat(db, "QWERTZPANNA SPEZ"))[:2] == ("tk", "manuell")


def test_similar_respects_vat():
    init_db()
    with get_db() as db:
        _receipt(db, 1, "REWE", [("QWERTZ ORIGINAL", 1.0, 7.0), ("QWERTZ ORIGINAL ZERO", 1.0, 19.0)])
        categorizer.set_category(db, "QWERTZ ORIGINAL", "sw")
        # Süßes passt nicht zu 19 % -> kein Vorschlag
        assert _cat(db, "QWERTZ ORIGINAL ZERO")["category"] is None
        choices = categorizer.choices_for(db, "QWERTZ ORIGINAL ZERO", "QWERTZ ORIGINAL ZERO", 19.0, None)
        assert "sw" not in choices and choices[0] == "ws"


def test_startup_recategorizes_when_rules_change():
    init_db()
    with get_db() as db:
        _receipt(db, 1, "REWE", [("BANANE", 1.0)])
        db.execute("UPDATE items SET category = NULL, product_key = NULL")
    categorizer.startup()
    with get_db() as db:
        assert _cat(db, "BANANE")["category"] == "og"
