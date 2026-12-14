from app.auth import device_name
from app.db import get_db

from .helpers import client, logged_in_client


def test_redirects_to_login_and_wrong_password():
    c = client()
    r = c.get("/bons", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?next=/bons"
    assert c.post("/login", data={"password": "falsch"}).status_code == 401
    assert c.get("/health").status_code == 200
    assert c.get("/manifest.webmanifest").status_code == 200
    # HTMX-Anfragen bekommen eine Umleitung für die ganze Seite
    r = c.post("/zuordnen", data={"key": "X"}, headers={"HX-Request": "true"})
    assert r.status_code == 401 and r.headers["HX-Redirect"] == "/login"


def test_device_is_remembered_long_term():
    c = client()
    r = c.post("/login", data={"password": "geheim", "next": "/zuordnen"}, follow_redirects=False)
    assert r.headers["location"] == "/zuordnen"
    cookie = r.headers["set-cookie"]
    assert "ra_device=" in cookie and "HttpOnly" in cookie and "Max-Age=34560000" in cookie
    token = c.cookies.get("ra_device")
    # Ein neuer Browser-Start (neuer Client, nur das Cookie) ist sofort angemeldet
    c2 = client()
    c2.cookies.set("ra_device", token)
    assert c2.get("/bons").status_code == 200
    with get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM devices").fetchone()[0] == 1
        # nur der Hash steht in der DB
        assert db.execute("SELECT token_hash FROM devices").fetchone()[0] != token


def test_open_redirect_is_blocked():
    c = client()
    r = c.post("/login", data={"password": "geheim", "next": "//evil.example"}, follow_redirects=False)
    assert r.headers["location"] == "/"


def test_revoke_and_logout():
    c = logged_in_client()
    other = logged_in_client()
    with get_db() as db:
        ids = [r[0] for r in db.execute("SELECT id FROM devices ORDER BY id")]
    assert len(ids) == 2
    page = c.get("/mehr").text
    assert "dieses Gerät" in page and "built-in" not in page
    c.post(f"/geraete/{ids[1]}/abmelden")
    assert other.get("/bons", follow_redirects=False).status_code == 303
    assert c.get("/bons").status_code == 200
    c.post("/logout")
    assert c.get("/bons", follow_redirects=False).status_code == 303


def test_device_names():
    iphone = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
    assert device_name(iphone) == "iPhone · Home-Bildschirm"
    assert device_name(iphone.replace("Mobile/", "Version/18.0 Mobile/") + " Safari/604.1") == "iPhone · Safari"
    assert device_name("Mozilla/5.0 (Windows NT 10.0) Chrome/130.0 Safari/537.36") == "Windows · Chrome"


def test_shortcut_token_uploads_with_bearer_only():
    import re
    from .helpers import PDF_DEC
    c = logged_in_client()
    assert "Schlüssel erzeugen" in c.get("/kurzbefehl").text
    page = c.post("/kurzbefehl").text
    token = re.search(r'value="Bearer ([^"]+)"', page).group(1)
    assert "http://testserver/api/upload" in page

    phone = client()  # Kurzbefehl: kein Cookie, nur Header
    with open(PDF_DEC, "rb") as f:
        r = phone.post("/api/upload", files={"file": ("bon.pdf", f, "application/pdf")},
                       headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and r.text.startswith("✓ REWE · 05.12.2026 · 11,71 €"), r.text
    with open(PDF_DEC, "rb") as f:
        r = phone.post("/api/upload", files={"file": ("bon.pdf", f, "application/pdf")},
                       headers={"Authorization": f"Bearer {token}"})
    assert r.text.startswith("Schon vorhanden")
    r = phone.post("/api/upload", files={"file": ("x.txt", b"hallo", "text/plain")},
                   headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 400 and "PDF" in r.text

    # Schlüssel gilt nur fürs Hochladen, nicht für die Seiten
    assert phone.get("/bons", headers={"Authorization": f"Bearer {token}"}, follow_redirects=False).status_code == 303
    assert phone.post("/api/upload", files={"file": ("b.pdf", b"%PDF", "application/pdf")}).status_code == 401
    assert phone.post("/api/upload", files={"file": ("b.pdf", b"%PDF", "application/pdf")},
                      headers={"Authorization": f"Basic {token}"}).status_code == 401

    # steht als Gerät in der Liste und lässt sich abmelden
    with get_db() as db:
        sid = db.execute("SELECT id FROM devices WHERE name LIKE 'Kurzbefehl%'").fetchone()[0]
    assert "Kurzbefehl · Teilen-Menü" in c.get("/mehr").text
    c.post(f"/geraete/{sid}/abmelden")
    r = phone.post("/api/upload", files={"file": ("b.pdf", b"%PDF", "application/pdf")},
                   headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401
