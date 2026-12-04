import asyncio
import json

from app import categorizer
from app.db import get_db, init_db
from app.llm import LLMResponse


def _receipt(db, rid, merchant, items, day="2026-11-03"):
    db.execute(
        "INSERT INTO receipts (id, file_path, mime_type, file_hash, status, merchant, purchase_date, total)"
        " VALUES (?, 'x.pdf', 'application/pdf', ?, 'fertig', ?, ?, ?)",
        (rid, f"h{rid}", merchant, day, sum(p for _, p in items)),
    )
    db.executemany(
        "INSERT INTO items (receipt_id, position, name, price) VALUES (?, ?, ?, ?)",
        [(rid, i, n, p) for i, (n, p) in enumerate(items, 1)],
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
        # ein neuer Bon kennt den Artikel sofort
        _receipt(db, 3, "Lidl", [("XYZ SPEZIAL 3", 2.29)])
        assert db.execute("SELECT category FROM items WHERE receipt_id = 3").fetchone()[0] == "sw"


def test_manual_beats_rule():
    init_db()
    with get_db() as db:
        _receipt(db, 1, "REWE", [("MILKA ALPENMILCH", 1.29)])
        assert _cat(db, "MILKA ALPENMILCH")["category"] == "sw"
        categorizer.set_category(db, "MILKA ALPENMILCH", "mk")
        assert tuple(_cat(db, "MILKA ALPENMILCH"))[:2] == ("mk", "manuell")


class FakeLLM:
    name = "fake"

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    async def chat_json(self, system, user, schema=None):
        self.calls.append(user)
        return LLMResponse(json.dumps(self.answer))


def test_llm_idle_batch(monkeypatch):
    monkeypatch.setenv("CATEGORY_LLM", "true")
    from app.config import get_settings
    get_settings.cache_clear()
    init_db()
    with get_db() as db:
        _receipt(db, 1, "REWE", [("QWERT ASDF", 1.0), ("ZZZ ABC", 2.0), ("BANANE", 1.0)])
    llm = FakeLLM({"r": [{"i": 1, "k": "og", "n": "Qwert-Äpfel"}, {"i": 2, "k": "so", "n": "?"}]})
    assert asyncio.run(categorizer.llm_idle_batch(llm)) is True
    assert "QWERT ASDF" in llm.calls[0] and "BANANE" not in llm.calls[0]
    with get_db() as db:
        assert tuple(_cat(db, "QWERT ASDF")) == ("og", "ki", "Qwert-Äpfel")
        assert _cat(db, "ZZZ ABC")["category"] is None  # "so" = weiß nicht -> bleibt offen
    # nichts mehr offen für die KI -> kein zweiter Aufruf
    assert asyncio.run(categorizer.llm_idle_batch(llm)) is False
    assert len(llm.calls) == 1
    with get_db() as db:
        assert categorizer.confirm_suggestions(db, "ki") == 1
        assert _cat(db, "QWERT ASDF")["category_source"] == "manuell"


def test_parse_ki_answer_is_robust():
    assert categorizer.parse_ki_answer('bla {"r":[{"i":1,"k":"OG","n":"x"},{"i":9,"k":"og"},{"i":2,"k":"zz"}]}', 2) == {1: ("og", "x")}
    assert categorizer.parse_ki_answer("kaputt", 2) == {}


def test_startup_recategorizes_when_rules_change():
    init_db()
    with get_db() as db:
        _receipt(db, 1, "REWE", [("BANANE", 1.0)])
        db.execute("UPDATE items SET category = NULL, product_key = NULL")
    categorizer.startup()
    with get_db() as db:
        assert _cat(db, "BANANE")["category"] == "og"
