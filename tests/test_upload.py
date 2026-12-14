from app.db import get_db

from .helpers import PDF_DEC, PDF_NOV, logged_in_client, upload


def test_upload_reads_and_categorizes_immediately():
    c = logged_in_client()
    r = upload(c, PDF_NOV)
    d = r.json()
    assert r.status_code == 200 and d["ok"] and d["status"] == "fertig"
    assert (d["merchant"], d["total"], d["date"]) == ("REWE", 17.8, "2026-11-27")
    with get_db() as db:
        rows = {r["name"]: (r["category"], r["vat"]) for r in db.execute("SELECT * FROM items")}
    assert rows["9 WEIZEN BROETCH"] == ("bb", 7.0)
    assert rows["ORANGE+KOFFEIN"] == ("ws", 19.0)
    assert rows["PFAND 0,25 EURO"][0] == "pf"
    assert all(cat for cat, _ in rows.values())  # alles vom Foto-Bon wird erkannt

    # gleiche Datei nochmal -> Duplikat, kein zweiter Bon
    d2 = upload(c, PDF_NOV).json()
    assert d2["duplicate"] and d2["id"] == d["id"]


def test_rejects_non_pdf():
    c = logged_in_client()
    r = c.post("/upload", files={"file": ("bon.jpg", b"\xff\xd8\xff\xe0" + b"\0" * 50, "image/jpeg")})
    assert r.status_code == 400 and "PDF" in r.json()["error"]
    r = c.post("/upload", files={"file": ("leer.pdf", b"", "application/pdf")})
    assert r.status_code == 400


def test_broken_pdf_becomes_error_receipt():
    c = logged_in_client()
    d = c.post("/upload", files={"file": ("kaputt.pdf", b"%PDF-1.4\nkaputt", "application/pdf")}).json()
    assert d["ok"] and d["status"] == "fehler"
    assert "Fehler" in c.get("/bons").text or "kaputt" in c.get("/bons").text


def test_reprocess_keeps_manual_assignments():
    c = logged_in_client()
    rid = upload(c, PDF_DEC).json()["id"]
    c.post("/zuordnen", data={"key": "BANANE CHIQUITA", "code": "sw", "name": "Bananen"})
    assert c.post(f"/bons/{rid}/neu", follow_redirects=False).status_code == 303
    assert c.post("/mehr/neu-einlesen", follow_redirects=False).status_code == 303
    with get_db() as db:
        row = db.execute("SELECT category, display_name FROM items WHERE name = 'BANANE CHIQUITA'").fetchone()
    assert tuple(row) == ("sw", "Bananen")


def test_delete():
    c = logged_in_client()
    rid = upload(c, PDF_DEC).json()["id"]
    assert c.post(f"/bons/{rid}/loeschen", follow_redirects=False).status_code == 303
    assert c.get(f"/bons/{rid}").status_code == 404


def test_legacy_queue_is_processed_on_start(tmp_path):
    """Bons aus der alten KI-Warteschlange werden beim Start direkt gelesen."""
    import shutil
    from app.config import get_settings
    from app.db import init_db
    init_db()
    s = get_settings()
    (s.upload_dir / "2026-11").mkdir(parents=True, exist_ok=True)
    shutil.copy(PDF_NOV, s.upload_dir / "2026-11" / "alt.pdf")
    with get_db() as db:
        db.execute("INSERT INTO receipts (file_path, mime_type, file_hash, status) VALUES "
                   "('2026-11/alt.pdf', 'application/pdf', 'abc', 'warteschlange')")
    logged_in_client()
    with get_db() as db:
        assert db.execute("SELECT status, total FROM receipts").fetchone()[:] == ("fertig", 17.8)


def test_upgrade_from_ai_version_keeps_what_cannot_be_read():
    """Einmalig nach dem Update: lesbare eBons werden neu eingelesen, alte KI-Ergebnisse sonst behalten."""
    import shutil
    from app.config import get_settings
    from app.db import init_db
    init_db()
    s = get_settings()
    (s.upload_dir / "old").mkdir(parents=True, exist_ok=True)
    shutil.copy(PDF_NOV, s.upload_dir / "old" / "ebon.pdf")
    (s.upload_dir / "old" / "amazon.pdf").write_bytes(b"%PDF-1.4 keine Textebene")
    with get_db() as db:
        for rid, path in ((1, "old/ebon.pdf"), (2, "old/amazon.pdf")):
            db.execute("INSERT INTO receipts (id, file_path, mime_type, file_hash, status, merchant, total, purchase_date)"
                       " VALUES (?, ?, 'application/pdf', ?, 'fertig', 'Alt', 9.99, '2026-10-01')", (rid, path, f"h{rid}"))
            db.execute("INSERT INTO items (receipt_id, position, name, price) VALUES (?, 1, 'ALT', 9.99)", (rid,))
    logged_in_client()
    with get_db() as db:
        r1 = db.execute("SELECT status, total, (SELECT COUNT(*) FROM items WHERE receipt_id = 1) FROM receipts WHERE id = 1").fetchone()
        r2 = db.execute("SELECT status, total, merchant FROM receipts WHERE id = 2").fetchone()
        assert tuple(r1) == ("fertig", 17.8, 11)
        assert tuple(r2) == ("fertig", 9.99, "Alt")
        assert db.execute("SELECT COUNT(*) FROM items WHERE vat IS NOT NULL").fetchone()[0] == 11
