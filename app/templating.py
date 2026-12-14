import hashlib
from pathlib import Path

from fastapi.templating import Jinja2Templates

from . import categories as C

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
STATIC_DIR = Path(__file__).parent / "static"


def static_url(path: str) -> str:
    """/static/app.css?v=<Prüfsumme>: Nach einem Update lädt der Browser (auch die iPhone-Web-App)
    die neue Datei, statt eine alte aus dem Zwischenspeicher zu nehmen."""
    try:
        v = hashlib.sha1((STATIC_DIR / path).read_bytes()).hexdigest()[:10]
    except OSError:
        return f"/static/{path}"
    return f"/static/{path}?v={v}"


def euro(value) -> str:
    """1234.5 -> '1.234,50 €'"""
    if value is None:
        return "–"
    s = f"{float(value):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s.replace('-', '−')} €"


def euro_short(value) -> str:
    """Für Achsen: 1234.5 -> '1.235 €'"""
    if value is None:
        return "–"
    return f"{float(value):,.0f}".replace(",", ".") + " €"


WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def datum(value, weekday: bool = False) -> str:
    """'2026-11-03' -> '03.11.2026' (bzw. 'Di, 03.11.2026')"""
    if not value:
        return "–"
    try:
        from datetime import date
        d = date.fromisoformat(str(value)[:10])
    except ValueError:
        return str(value)
    return (f"{WEEKDAYS[d.weekday()]}, " if weekday else "") + d.strftime("%d.%m.%Y")


def vat_label(value) -> str:
    if value is None:
        return ""
    return f"{value:.0f} %"


templates.env.globals.update(
    static_url=static_url, short_of=C.short_of, label_of=C.label_of, main_of=C.main_of,
    main_label=C.main_label, MAIN_CATEGORIES=C.MAIN_CATEGORIES,
)
templates.env.filters.update(merchant=C.merchant_group, euro=euro, euro_short=euro_short, datum=datum, vat=vat_label)
