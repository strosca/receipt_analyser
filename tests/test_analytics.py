from datetime import date

from app import analytics as A
from app import categorizer
from app.db import get_db, init_db

from .helpers import logged_in_client
from .test_categorizer import _receipt


def test_periods():
    assert A.period_of("woche", date(2026, 12, 4)).start == date(2026, 11, 30)
    q = A.period_of("quartal", date(2026, 11, 15))
    assert (q.start, q.end, q.label) == (date(2026, 10, 1), date(2027, 1, 1), "4. Quartal 2026")
    assert A.period_of("halbjahr", date(2026, 3, 1)).label == "1. Halbjahr 2026"
    assert A.period_of("monat", date(2026, 1, 20)).shift(-1).label == "Dezember 2025"
    assert A.period_of("jahr", date(2026, 6, 1)).shift(1).start == date(2027, 1, 1)


def _data():
    init_db()
    with get_db() as db:
        _receipt(db, 1, "REWE Markt GmbH", [("BANANE", 2.0), ("MILKA", 1.0), ("PFAND", 0.25)], "2026-11-03")
        _receipt(db, 2, "dm-drogerie markt", [("Balea Duschgel", 1.0)], "2026-11-20")
        _receipt(db, 3, "REWE", [("BANANE", 4.0)], "2026-10-10")
        db.execute("INSERT INTO receipts (id, file_path, mime_type, file_hash, status, merchant, purchase_date, total)"
                   " VALUES (4, 'x', 'application/pdf', 'h4', 'fertig', 'Bäckerei Mayer', '2026-11-05', 3.5)")


def test_dashboard_numbers():
    _data()
    with get_db() as db:
        d = A.build_dashboard(db, "monat", date(2026, 11, 10), None, None, today=date(2026, 12, 4))
    assert d["total"] == 7.5  # ohne Pfand, mit Bon ohne Positionen
    assert d["prev_total"] == 4.0 and round(d["delta"]) == 88
    assert d["pfand"] == 0.25 and d["n_receipts"] == 3
    cats = {b.key: b.amount for b in d["cat_bars"]}
    assert cats == {"lebensmittel": 5.5, "suess": 1.0, "drogerie": 1.0}  # Bäckerei-Bon ohne Positionen -> Backwaren
    merch = {b.key: b.amount for b in d["merch_bars"]}
    assert merch == {"REWE": 3.0, "dm": 1.0, "Bäckerei Mayer": 3.5}
    assert [c.total for c in d["trend"]][-2:] == [4.0, 7.5]


def test_dashboard_filters():
    _data()
    with get_db() as db:
        d = A.build_dashboard(db, "monat", date(2026, 11, 10), "lebensmittel", "REWE", today=date(2026, 12, 4))
        assert d["total"] == 2.0 and d["level"] == "sub" and d["cat_bars"][0].key == "og"
        d = A.build_dashboard(db, "monat", date(2026, 11, 10), "og", None, today=date(2026, 12, 4))
        assert d["level"] == "product" and d["cat_bars"][0].label == "Banane"


def test_running_period_compares_same_days():
    _data()
    with get_db() as db:
        # 10.11.: Vergleich nur mit 1.–10.10. (da lag der Oktober-Einkauf am 10.)
        d = A.build_dashboard(db, "monat", date(2026, 11, 10), None, None, today=date(2026, 11, 10))
    assert d["is_current"] and d["prev_total"] == 4.0 and d["compare_note"].endswith("10.10.")


def test_pages():
    c = logged_in_client()
    _data()
    with get_db() as db:
        _receipt(db, 5, "REWE", [("QWERT ASDF", 1.0)], "2026-11-06")
    for url in ["/auswertung", "/auswertung?z=woche", "/auswertung?z=quartal&d=2026-11-01&k=lebensmittel&h=REWE",
                "/auswertung?z=jahr&k=og", "/auswertung?z=quatsch&d=kaputt", "/kategorien", "/kategorien?ansicht=alle&q=banane"]:
        assert c.get(url).status_code == 200, url
    page = c.get("/auswertung?z=monat&d=2026-11-01").text
    assert "November 2026" in page and "Lebensmittel" in page and "REWE" in page
    assert "QWERT ASDF" in c.get("/kategorien").text
    r = c.post("/kategorien/zuordnen", data={"key": "QWERT ASDF", "code": "og", "name": "Quitten"},
               headers={"HX-Request": "true"})
    assert r.status_code == 200 and "Gespeichert" in r.text
    with get_db() as db:
        item_id = db.execute("SELECT id FROM items WHERE name = 'BANANE' LIMIT 1").fetchone()[0]
    assert c.post(f"/positionen/{item_id}/kategorie", data={"code": "sw"}, follow_redirects=False).status_code == 303
    with get_db() as db:
        assert {r[0] for r in db.execute("SELECT category FROM items WHERE name='BANANE'")} == {"sw"}
    assert "Quitten" in c.get("/bons/5").text
