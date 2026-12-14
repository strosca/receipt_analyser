"""Seiten und Aktionen der Web-Oberfläche."""
from __future__ import annotations

from collections import OrderedDict
from datetime import date
from urllib.parse import urlencode

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse

from . import analytics, categorizer
from . import categories as C
from .auth import SHORTCUT_PREFIX, check_password, create_device, create_shortcut_token, forget_device
from .db import STATUS_LABELS, get_db
from .storage import UploadError, process, receipt_file_path, reprocess_all, save_upload
from .templating import templates

router = APIRouter()

MONTHS = analytics.MONTHS


def render(request: Request, name: str, ctx: dict | None = None, status: int = 200, headers: dict | None = None):
    ctx = dict(ctx or {})
    with get_db() as db:
        ctx.setdefault("open_count", _open_count(db))
    return templates.TemplateResponse(request, name, ctx, status_code=status, headers=headers)


def _open_count(db) -> int:
    return db.execute(
        f"""SELECT COUNT(DISTINCT product_key) FROM items
             WHERE product_key IS NOT NULL AND (category IS NULL OR category_source IN
                   ({','.join('?' * len(categorizer.SUGGESTION_SOURCES))}))""",
        categorizer.SUGGESTION_SOURCES,
    ).fetchone()[0]


def _category_groups() -> list[tuple[str, str, list[tuple[str, str]]]]:
    groups = []
    for main, main_lbl in [*C.MAIN_CATEGORIES.items(), (C.PFAND_MAIN, "Pfand")]:
        groups.append((main, main_lbl, [(code, lbl) for code, (m, lbl) in C.SUBCATEGORIES.items() if m == main]))
    return groups


# --------------------------------------------------------------------------- Login

@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, next: str = "/"):
    return templates.TemplateResponse(request, "login.html", {"next": next, "error": None})


@router.post("/login")
async def login(request: Request, password: str = Form(""), next: str = Form("/")):
    if not check_password(password):
        return templates.TemplateResponse(request, "login.html", {"next": next, "error": "Falsches Passwort"},
                                          status_code=401)
    target = next if next.startswith("/") and not next.startswith("//") else "/"
    response = RedirectResponse(target, status_code=303)
    create_device(request, response)
    return response


@router.post("/logout")
async def logout(request: Request):
    forget_device(request)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie("ra_device", path="/")
    return response


# --------------------------------------------------------------------------- Übersicht

def _parse_day(value: str | None) -> date:
    try:
        return date.fromisoformat(value) if value else date.today()
    except ValueError:
        return date.today()


@router.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, z: str = "monat", d: str | None = None, k: str | None = None,
                    h: str | None = None):
    z = z if z in analytics.PERIODS else "monat"
    k = k if k and (k in C.SUBCATEGORIES or k in C.MAIN_CATEGORIES or k == "offen") else None
    h = (h or "").strip() or None
    anchor = _parse_day(d)
    current = {"z": z, "d": analytics.period_of(z, anchor).start.isoformat(), "k": k, "h": h}

    def link(**changes) -> str:
        params = {**current, **changes}
        return "/?" + urlencode({key: v for key, v in params.items() if v})

    with get_db() as db:
        n_receipts_all = db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0]
        data = analytics.build_dashboard(db, z, anchor, k, h, link=link)
    period = data["period"]
    k_label = k_parent = k_parent_label = None
    if k in C.SUBCATEGORIES:
        k_label, k_parent = C.label_of(k), C.main_of(k)
        k_parent_label = analytics.main_title(k_parent)
    elif k:
        k_label = analytics.main_title(k)
    return render(request, "dashboard.html", {
        "active": "start", **data, "z": z, "k": k, "h": h, "k_label": k_label, "k_parent": k_parent,
        "k_parent_label": k_parent_label, "periods": analytics.PERIODS, "link": link,
        "prev_link": link(d=period.shift(-1).start.isoformat()),
        "next_link": link(d=period.shift(1).start.isoformat()),
        "today_link": link(d=None), "show_today": not data["is_current"], "empty": n_receipts_all == 0,
    })


# --------------------------------------------------------------------------- Bons

@router.get("/bons", response_class=HTMLResponse)
async def receipts_page(request: Request, status: str | None = None):
    status = status if status in STATUS_LABELS else None
    sql = """SELECT r.id, r.original_name, r.status, r.status_detail, r.review_notes, r.merchant, r.purchase_date,
                    r.purchase_time, r.total, r.created_at,
                    (SELECT COUNT(*) FROM items i WHERE i.receipt_id = r.id) AS item_count,
                    (SELECT COUNT(*) FROM items i WHERE i.receipt_id = r.id AND i.category IS NULL) AS open_items
               FROM receipts r"""
    params: tuple = ()
    if status:
        sql += " WHERE r.status = ?"
        params = (status,)
    sql += " ORDER BY COALESCE(r.purchase_date, substr(r.created_at, 1, 10)) DESC, r.purchase_time DESC, r.id DESC LIMIT 500"
    with get_db() as db:
        rows = db.execute(sql, params).fetchall()
        counts = dict(db.execute("SELECT status, COUNT(*) FROM receipts GROUP BY status").fetchall())
    groups: OrderedDict[str, dict] = OrderedDict()
    for r in rows:
        day = r["purchase_date"] or r["created_at"][:10]
        label = f"{MONTHS[int(day[5:7]) - 1]} {day[:4]}"
        g = groups.setdefault(label, {"rows": [], "total": 0.0})
        g["rows"].append(r)
        g["total"] += r["total"] or 0
    return render(request, "receipts.html", {
        "active": "bons", "groups": groups, "counts": counts, "labels": STATUS_LABELS, "status": status,
    })


@router.post("/upload")
async def upload(file: UploadFile):
    try:
        saved = save_upload(file.file, file.filename)
    except UploadError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    return {
        "ok": True, "id": saved.receipt_id, "duplicate": saved.duplicate, "status": saved.status,
        "merchant": C.merchant_group(saved.merchant) if saved.merchant else None, "total": saved.total,
        "date": saved.date, "message": saved.message,
    }


@router.post("/api/upload", response_class=PlainTextResponse)
async def upload_shortcut(file: UploadFile):
    """Upload vom iOS-Kurzbefehl. Antwortet mit einer Zeile Text für die Mitteilung auf dem iPhone."""
    try:
        saved = save_upload(file.file, file.filename)
    except UploadError as exc:
        return PlainTextResponse(f"✗ {exc}", status_code=400)
    with get_db() as db:
        n_items, n_open = db.execute(
            "SELECT COUNT(*), SUM(category IS NULL) FROM items WHERE receipt_id = ?", (saved.receipt_id,)
        ).fetchone()
    from .templating import datum, euro
    what = " · ".join(x for x in [
        C.merchant_group(saved.merchant) if saved.merchant else None,
        datum(saved.date) if saved.date else None,
        euro(saved.total) if saved.total is not None else None,
    ] if x)
    if saved.duplicate:
        return f"Schon vorhanden: {what}"
    if saved.status == "fehler":
        return PlainTextResponse(f"✗ Nicht lesbar: {saved.message or file.filename}", status_code=422)
    line = f"✓ {what} · {n_items} Artikel"
    if n_open:
        line += f" · {n_open} zum Zuordnen"
    if saved.status == "pruefen":
        line = f"⚠ {what} – bitte prüfen: {saved.message}"
    return line


@router.get("/bons/{receipt_id}/datei")
async def receipt_file(receipt_id: int):
    with get_db() as db:
        row = db.execute("SELECT file_path, mime_type, original_name FROM receipts WHERE id = ?",
                         (receipt_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    path = receipt_file_path(row["file_path"])
    if not path.exists():
        raise HTTPException(404, "Datei fehlt")
    return FileResponse(path, media_type=row["mime_type"], content_disposition_type="inline",
                        filename=row["original_name"] or path.name)


@router.get("/bons/{receipt_id}", response_class=HTMLResponse)
async def receipt_detail(request: Request, receipt_id: int):
    with get_db() as db:
        r = db.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
        if not r:
            raise HTTPException(404, "Bon nicht gefunden")
        items = db.execute("SELECT * FROM items WHERE receipt_id = ? ORDER BY position", (receipt_id,)).fetchall()
    spend = [i for i in items if i["category"] != "pf"]
    pfand = round(sum(i["price"] for i in items if i["category"] == "pf"), 2)
    return render(request, "receipt_detail.html", {
        "active": "bons", "r": r, "items": items, "labels": STATUS_LABELS,
        "items_sum": round(sum(i["price"] for i in items), 2), "spend": round(sum(i["price"] for i in spend), 2),
        "pfand": pfand, "review_notes": (r["review_notes"] or "").splitlines(),
        "groups": _category_groups(), "source_labels": categorizer.SOURCE_LABELS,
    })


@router.post("/bons/{receipt_id}/neu")
async def reprocess(receipt_id: int):
    with get_db() as db:
        if not db.execute("SELECT 1 FROM receipts WHERE id = ?", (receipt_id,)).fetchone():
            raise HTTPException(404)
        process(db, receipt_id)
    return RedirectResponse(f"/bons/{receipt_id}", status_code=303)


@router.post("/bons/{receipt_id}/loeschen")
async def delete_receipt(receipt_id: int):
    with get_db() as db:
        row = db.execute("SELECT file_path FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
        if not row:
            raise HTTPException(404)
        db.execute("DELETE FROM receipts WHERE id = ?", (receipt_id,))
    receipt_file_path(row["file_path"]).unlink(missing_ok=True)
    return RedirectResponse("/bons", status_code=303)


@router.post("/positionen/{item_id}/kategorie", response_class=HTMLResponse)
async def item_category(request: Request, item_id: int, code: str = Form("")):
    code = code or None
    if code is not None and code not in C.SUBCATEGORIES:
        raise HTTPException(400, "Unbekannte Kategorie")
    with get_db() as db:
        row = db.execute("SELECT receipt_id, product_key, name FROM items WHERE id = ?", (item_id,)).fetchone()
        if not row:
            raise HTTPException(404)
        key = row["product_key"] or C.product_key(row["name"])
        db.execute("UPDATE items SET product_key = ? WHERE id = ? AND product_key IS NULL", (key, item_id))
        categorizer.set_category(db, key, code)
    if request.headers.get("HX-Request"):
        return HTMLResponse("", headers={"HX-Refresh": "true"})
    return RedirectResponse(f"/bons/{row['receipt_id']}", status_code=303)


# --------------------------------------------------------------------------- Zuordnen

VIEWS = OrderedDict([
    ("offen", ("Offen", "i.category IS NULL")),
    ("vorschlaege", ("Vorschläge", "i.category_source IN ('aehnlich', 'ki', 'haendler')")),
    ("auto", ("Automatisch", "i.category_source IN ('regel', 'rabatt') AND i.category != 'pf'")),
    ("fertig", ("Von dir", "i.category_source = 'manuell'")),
])


def _rows(db, view: str | None, q: str | None, key: str | None = None, limit: int = 150):
    where = ["i.product_key IS NOT NULL"]
    params: list = []
    if key is not None:
        where.append("i.product_key = ?")
        params.append(key)
    elif view:
        where.append(VIEWS[view][1])
    if q:
        where.append("(i.product_key LIKE ? OR i.display_name LIKE ? OR i.name LIKE ?)")
        params += [f"%{C.normalize(q)}%", f"%{q}%", f"%{q}%"]
    rows = db.execute(
        f"""SELECT i.product_key AS key, MAX(i.name) AS name, MAX(i.display_name) AS display_name,
                   MAX(i.category) AS category, MAX(i.category_source) AS source, COUNT(*) AS n,
                   ROUND(SUM(i.price), 2) AS amount, MAX(i.price) AS price, MAX(i.vat) AS vat,
                   MAX(r.purchase_date) AS last_date, MAX(i.receipt_id) AS receipt_id
              FROM items i JOIN receipts r ON r.id = i.receipt_id
             WHERE {' AND '.join(where)}
             GROUP BY i.product_key ORDER BY n DESC, last_date DESC LIMIT ?""",
        (*params, limit),
    ).fetchall()
    out = []
    index = categorizer.similar_index(db)
    for r in rows:
        d = dict(r)
        d["choices"] = categorizer.choices_for(db, r["key"], r["name"], r["vat"], r["category"])
        if r["source"] == "aehnlich":
            sim = index.similar(r["key"], r["vat"], limit=1)
            d["because"] = sim[0][2] if sim else None
        out.append(d)
    return out


@router.get("/zuordnen", response_class=HTMLResponse)
async def assign_page(request: Request, ansicht: str = "offen", q: str | None = None):
    ansicht = ansicht if ansicht in VIEWS else "offen"
    q = (q or "").strip() or None
    with get_db() as db:
        rows = _rows(db, None if q else ansicht, q)
        counts = {v: db.execute(
            f"SELECT COUNT(DISTINCT i.product_key) FROM items i WHERE i.product_key IS NOT NULL AND {cond}"
        ).fetchone()[0] for v, (_, cond) in VIEWS.items()}
    return render(request, "assign.html", {
        "active": "zuordnen", "rows": rows, "counts": counts, "views": VIEWS, "view": ansicht, "q": q or "",
        "groups": _category_groups(), "source_labels": categorizer.SOURCE_LABELS,
    })


@router.post("/zuordnen", response_class=HTMLResponse)
async def assign(request: Request, key: str = Form(...), code: str = Form(""), name: str = Form(""),
                 view: str = Form("offen")):
    code = code or None
    if code is not None and code not in C.SUBCATEGORIES:
        raise HTTPException(400, "Unbekannte Kategorie")
    with get_db() as db:
        categorizer.set_category(db, key, code, name)
        row = next(iter(_rows(db, None, None, key=key)), None)
        open_count = _open_count(db)
    if not request.headers.get("HX-Request"):
        return RedirectResponse(f"/zuordnen?ansicht={view}", status_code=303)
    return templates.TemplateResponse(request, "partials/assign_card.html", {
        "row": row, "saved": True, "view": view, "groups": _category_groups(),
        "source_labels": categorizer.SOURCE_LABELS, "open_count": open_count, "oob_badge": True,
    })


@router.post("/zuordnen/bestaetigen")
async def confirm_all(request: Request, key: str = Form("")):
    with get_db() as db:
        n = categorizer.confirm_suggestions(db, [key] if key else None)
    return RedirectResponse(f"/zuordnen?ansicht=vorschlaege&ok={n}", status_code=303)


# --------------------------------------------------------------------------- Mehr

@router.get("/mehr", response_class=HTMLResponse)
async def more_page(request: Request, info: str | None = None):
    with get_db() as db:
        devices = db.execute("SELECT * FROM devices ORDER BY last_seen DESC").fetchall()
        stats = {
            "receipts": db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0],
            "positions": db.execute("SELECT COUNT(*) FROM items").fetchone()[0],
            "learned": db.execute("SELECT COUNT(*) FROM products WHERE source = 'manuell'").fetchone()[0],
            "auto": db.execute("SELECT COUNT(*) FROM items WHERE category_source IN ('regel','rabatt')").fetchone()[0],
        }
    return render(request, "more.html", {
        "active": "mehr", "devices": devices, "me": request.state.device["id"], "stats": stats, "info": info,
        "shortcut_prefix": SHORTCUT_PREFIX,
    })


@router.get("/kurzbefehl", response_class=HTMLResponse)
async def shortcut_page(request: Request):
    return render(request, "shortcut.html", {"active": "mehr", "token": None, "url": _upload_url(request)})


@router.post("/kurzbefehl", response_class=HTMLResponse)
async def shortcut_create(request: Request):
    token = create_shortcut_token(request)
    return render(request, "shortcut.html", {"active": "mehr", "token": token, "url": _upload_url(request)})


def _upload_url(request: Request) -> str:
    return str(request.base_url).rstrip("/") + "/api/upload"


@router.post("/geraete/{device_id}/abmelden")
async def revoke_device(request: Request, device_id: int):
    with get_db() as db:
        db.execute("DELETE FROM devices WHERE id = ?", (device_id,))
    if device_id == request.state.device["id"]:
        return RedirectResponse("/login", status_code=303)
    return RedirectResponse("/mehr", status_code=303)


@router.post("/mehr/neu-einlesen")
async def reprocess_everything():
    n = reprocess_all()
    return RedirectResponse(f"/mehr?info=Neu+eingelesen:+{n}+Bons", status_code=303)
