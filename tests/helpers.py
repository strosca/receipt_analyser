from pathlib import Path

from fastapi.testclient import TestClient

FIXTURES = Path(__file__).parent / "fixtures"
PDF_NOV = FIXTURES / "rewe_2026-11-27.pdf"
PDF_DEC = FIXTURES / "rewe_2026-12-05.pdf"


def client():
    from app.main import create_app
    c = TestClient(create_app())
    c.__enter__()
    return c


def logged_in_client():
    c = client()
    r = c.post("/login", data={"password": "geheim"}, follow_redirects=False)
    assert r.status_code == 303
    return c


def upload(c, path: Path):
    with open(path, "rb") as f:
        return c.post("/upload", files={"file": (path.name, f, "application/pdf")})
