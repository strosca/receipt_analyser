from pathlib import Path

from fastapi.templating import Jinja2Templates

import hashlib

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
STATIC_DIR = Path(__file__).parent / "static"


def static_url(path: str) -> str:
    """/static/style.css?v=<Prüfsumme>: Nach einem Update lädt der Browser (auch die iPhone-Web-App)
    die neue Datei, statt eine alte aus dem Zwischenspeicher zu nehmen."""
    try:
        v = hashlib.sha1((STATIC_DIR / path).read_bytes()).hexdigest()[:10]
    except OSError:
        return f"/static/{path}"
    return f"/static/{path}?v={v}"


templates.env.globals["static_url"] = static_url


def euro(value) -> str:
    """1234.5 -> '1.234,50 €'"""
    if value is None:
        return "–"
    s = f"{float(value):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} €"


def datum(value) -> str:
    """'2024-11-03' -> '03.11.2024'"""
    if not value:
        return "–"
    try:
        y, m, d = str(value)[:10].split("-")
        return f"{d}.{m}.{y}"
    except ValueError:
        return str(value)


def euro_short(value) -> str:
    """Für Achsen und Beschriftungen: 1234.5 -> '1.235 €', 12.4 -> '12 €'"""
    if value is None:
        return "–"
    return f"{float(value):,.0f}".replace(",", ".") + " €"


templates.env.filters["euro"] = euro
templates.env.filters["euro_short"] = euro_short
templates.env.filters["datum"] = datum
