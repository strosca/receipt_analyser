from app.db import get_db

from .helpers import PDF_DEC, PDF_NOV, logged_in_client, upload


def test_empty_start_page():
    c = logged_in_client()
    page = c.get("/").text
    assert "Ersten Bon hinzufügen" in page
    assert c.get("/bons").status_code == 200
    assert "Alles zugeordnet" in c.get("/zuordnen").text


def test_pages_with_data():
    c = logged_in_client()
    rid = upload(c, PDF_NOV).json()["id"]
    upload(c, PDF_DEC)
    for url in ["/", "/?z=woche&d=2026-11-27", "/?z=monat&d=2026-11-01&k=lebensmittel&h=REWE", "/?z=jahr&k=mk",
                "/?z=quatsch&d=kaputt", "/bons", "/bons?status=pruefen", f"/bons/{rid}", f"/bons/{rid}/datei",
                "/zuordnen", "/zuordnen?ansicht=auto", "/zuordnen?ansicht=fertig", "/zuordnen?q=milch", "/mehr"]:
        assert c.get(url).status_code == 200, url
    page = c.get("/?z=monat&d=2026-11-01").text
    assert "November 2026" in page and "Lebensmittel" in page
    detail = c.get(f"/bons/{rid}").text
    assert "La Mia Grande Margherita" in detail and "LAMIAGRANDEMARGH" in detail and "17,80 €" in detail
    assert "Musterstrasse 12" in detail
    bons = c.get("/bons").text
    assert "Dezember 2026" in bons and "November 2026" in bons


def test_assign_flow():
    c = logged_in_client()
    upload(c, PDF_NOV)
    with get_db() as db:
        db.execute("INSERT INTO receipts (id, file_path, mime_type, file_hash, status, merchant, purchase_date, total)"
                   " VALUES (99, 'x.pdf', 'application/pdf', 'h99', 'fertig', 'REWE', '2026-11-28', 3.0)")
        db.execute("INSERT INTO items (receipt_id, position, name, price, vat, product_key)"
                   " VALUES (99, 1, 'QWERTZ SPEZIAL', 3.0, 7.0, 'QWERTZ SPEZIAL')")
    page = c.get("/zuordnen").text
    assert "QWERTZ SPEZIAL" in page and 'value="vr"' in page  # 7 % -> Lebensmittel-Chips
    r = c.post("/zuordnen", data={"key": "QWERTZ SPEZIAL", "code": "sn", "name": "Spezial-Nüsse", "view": "offen"},
               headers={"HX-Request": "true"})
    assert r.status_code == 200 and "is-done" in r.text and 'id="open-badge"' in r.text
    with get_db() as db:
        assert tuple(db.execute("SELECT category, category_source, display_name FROM items WHERE receipt_id = 99")
                     .fetchone()) == ("sn", "manuell", "Spezial-Nüsse")
    assert "Alles zugeordnet" in c.get("/zuordnen").text
    assert c.post("/zuordnen", data={"key": "QWERTZ SPEZIAL", "code": "nope"}).status_code == 400


def test_item_category_change_on_receipt():
    c = logged_in_client()
    rid = upload(c, PDF_NOV).json()["id"]
    with get_db() as db:
        item_id = db.execute("SELECT id FROM items WHERE name = 'MONTEMEGA'").fetchone()[0]
    r = c.post(f"/positionen/{item_id}/kategorie", data={"code": "sw"}, headers={"HX-Request": "true"})
    assert r.headers.get("HX-Refresh") == "true"
    with get_db() as db:
        assert db.execute("SELECT category_source FROM items WHERE id = ?", (item_id,)).fetchone()[0] == "manuell"
    assert c.get(f"/bons/{rid}").status_code == 200
