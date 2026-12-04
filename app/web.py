"""Seiten und Aktionen der Web-Oberfläche (alle nur nach Anmeldung)."""
from datetime import date
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

from . import analytics, categorizer
from . import categories as C
from .auth import require_login
from .config import get_settings
from .db import STATUS_LABELS, get_db
from .storage import UploadError, receipt_file_path, save_upload
from .templating import templates

router = APIRouter(dependencies=[Depends(require_login)])


def _worker(request: Request):
    return request.app.state.worker


@router.get("/", response_class=HTMLResponse)
async def upload_page(request: Request):
    return templates.TemplateResponse(request, "upload.html", {"active": "upload"})


@router.post("/upload")
async def upload(request: Request, file: UploadFile):
    try:
        saved = save_upload(file.file, file.filename)
    except UploadError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    if not saved.duplicate:
        _worker(request).notify()
    return {"ok": True, "id": saved.receipt_id, "duplicate": saved.duplicate}


@router.get("/partials/recent", response_class=HTMLResponse)
async def recent_partial(request: Request):
    with get_db() as db:
        rows = db.execute(
            """SELECT id, original_name, status, status_detail, merchant, purchase_date, total, created_at
                 FROM receipts ORDER BY id DESC LIMIT 10"""
        ).fetchall()
    return templates.TemplateResponse(
        request, "partials/receipt_rows.html", {"receipts": rows, "labels": STATUS_LABELS}
    )


@router.get("/bons/{receipt_id}/datei")
async def receipt_file(receipt_id: int):
    with get_db() as db:
        row = db.execute("SELECT file_path, mime_type FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    path = receipt_file_path(row["file_path"])
    if not path.exists():
        raise HTTPException(404, "Datei fehlt")
    return FileResponse(path, media_type=row["mime_type"])


# --------------------------------------------------------------------------- Bon-Liste

def _list_receipts(status: str | None):
    sql = """SELECT r.id, r.original_name, r.status, r.status_detail, r.merchant, r.purchase_date, r.total,
                    r.created_at, (SELECT COUNT(*) FROM items i WHERE i.receipt_id = r.id) AS item_count
               FROM receipts r"""
    params: tuple = ()
    if status:
        sql += " WHERE r.status = ?"
        params = (status,)
    sql += " ORDER BY r.id DESC LIMIT 300"
    with get_db() as db:
        rows = db.execute(sql, params).fetchall()
        counts = dict(db.execute("SELECT status, COUNT(*) FROM receipts GROUP BY status").fetchall())
    return rows, counts


@router.get("/bons", response_class=HTMLResponse)
async def receipts_page(request: Request, status: str | None = None):
    status = status if status in STATUS_LABELS else None
    rows, counts = _list_receipts(status)
    return templates.TemplateResponse(
        request,
        "receipts.html",
        {"active": "bons", "receipts": rows, "counts": counts, "labels": STATUS_LABELS, "status": status},
    )


@router.get("/partials/bons", response_class=HTMLResponse)
async def receipts_partial(request: Request, status: str | None = None):
    status = status if status in STATUS_LABELS else None
    rows, _ = _list_receipts(status)
    return templates.TemplateResponse(
        request, "partials/receipt_rows.html", {"receipts": rows, "labels": STATUS_LABELS}
    )


# --------------------------------------------------------------------------- Bon-Detail

def _load_receipt(receipt_id: int):
    with get_db() as db:
        r = db.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
        if not r:
            raise HTTPException(404, "Bon nicht gefunden")
        items = db.execute(
            "SELECT * FROM items WHERE receipt_id = ? ORDER BY position", (receipt_id,)
        ).fetchall()
    return r, items


@router.get("/bons/{receipt_id}", response_class=HTMLResponse)
async def receipt_detail(request: Request, receipt_id: int):
    r, items = _load_receipt(receipt_id)
    items_sum = round(sum(i["price"] for i in items), 2)
    return templates.TemplateResponse(
        request,
        "receipt_detail.html",
        {
            "active": "bons",
            "r": r,
            "items": items,
            "items_sum": items_sum,
            "labels": STATUS_LABELS,
            "review_notes": (r["review_notes"] or "").splitlines(),
            "busy": r["status"] in ("warteschlange", "verarbeitung"),
            **_category_ctx(),
        },
    )


@router.post("/bons/{receipt_id}/neu")
async def reprocess(request: Request, receipt_id: int):
    with get_db() as db:
        cur = db.execute(
            """UPDATE receipts SET status = 'warteschlange', status_detail = 'Erneut eingereiht',
                   updated_at = datetime('now')
               WHERE id = ? AND status != 'verarbeitung'""",
            (receipt_id,),
        )
    if cur.rowcount:
        _worker(request).notify()
    return RedirectResponse(f"/bons/{receipt_id}", status_code=303)


@router.post("/bons/{receipt_id}/loeschen")
async def delete_receipt(receipt_id: int):
    with get_db() as db:
        row = db.execute("SELECT file_path, status FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
        if not row:
            raise HTTPException(404)
        if row["status"] == "verarbeitung":
            raise HTTPException(409, "Bon wird gerade verarbeitet")
        db.execute("DELETE FROM receipts WHERE id = ?", (receipt_id,))
    receipt_file_path(row["file_path"]).unlink(missing_ok=True)
    return RedirectResponse("/bons", status_code=303)


# --------------------------------------------------------------------------- Auswertung

def _parse_day(value: str | None) -> date:
    try:
        return date.fromisoformat(value) if value else date.today()
    except ValueError:
        return date.today()


@router.get("/auswertung", response_class=HTMLResponse)
async def dashboard(request: Request, z: str = "monat", d: str | None = None, k: str | None = None,
                    h: str | None = None):
    z = z if z in analytics.PERIODS else "monat"
    k = k if k and (k in C.SUBCATEGORIES or k in C.MAIN_CATEGORIES or k == "offen") else None
    h = (h or "").strip() or None
    anchor = _parse_day(d)
    current = {"z": z, "d": analytics.period_of(z, anchor).start.isoformat(), "k": k, "h": h}

    def link(**changes) -> str:
        params = {**current, **changes}
        return "/auswertung?" + urlencode({key: v for key, v in params.items() if v})

    with get_db() as db:
        data = analytics.build_dashboard(db, z, anchor, k, h, link=link)
    period = data["period"]
    if k in C.SUBCATEGORIES:
        k_label, k_parent = C.label_of(k), C.main_of(k)
        k_parent_label = analytics.main_title(k_parent)
    elif k:
        k_label, k_parent = analytics.main_title(k), None
    else:
        k_label = k_parent = None
    if not k or k not in C.SUBCATEGORIES:
        k_parent_label = None
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "active": "auswertung", **data, "z": z, "k": k, "h": h, "k_label": k_label, "k_parent": k_parent,
            "k_parent_label": k_parent_label,
            "periods": analytics.PERIODS, "link": link,
            "prev_link": link(d=period.shift(-1).start.isoformat()),
            "next_link": link(d=period.shift(1).start.isoformat()),
            "today_link": link(d=None),
            "show_today": not data["is_current"],
        },
    )


# --------------------------------------------------------------------------- Artikel zuordnen

CATEGORY_VIEWS = {
    "offen": ("Offen", "i.category IS NULL"),
    "ki": ("KI-Vorschläge", "i.category_source = 'ki'"),
    "laden": ("Nach Laden geraten", "i.category_source = 'haendler'"),
    "alle": ("Alle Artikel", "1 = 1"),
}


def _category_rows(view: str, q: str | None, limit: int = 200):
    where = [CATEGORY_VIEWS[view][1], "i.product_key IS NOT NULL"]
    params: list = []
    if q:
        where.append("(i.product_key LIKE ? OR i.display_name LIKE ? OR i.name LIKE ?)")
        params += [f"%{C.normalize(q)}%", f"%{q}%", f"%{q}%"]
    with get_db() as db:
        rows = db.execute(
            f"""SELECT i.product_key AS key, MAX(i.name) AS name, MAX(i.display_name) AS display_name,
                       MAX(i.category) AS category, MAX(i.category_source) AS source, COUNT(*) AS n,
                       ROUND(SUM(i.price), 2) AS amount, GROUP_CONCAT(DISTINCT r.merchant) AS merchants,
                       MAX(i.receipt_id) AS receipt_id
                  FROM items i JOIN receipts r ON r.id = i.receipt_id
                 WHERE {' AND '.join(where)}
                 GROUP BY i.product_key ORDER BY n DESC, amount DESC LIMIT ?""",
            (*params, limit),
        ).fetchall()
        counts = {
            v: db.execute(
                f"SELECT COUNT(DISTINCT i.product_key) FROM items i WHERE {cond} AND i.product_key IS NOT NULL"
            ).fetchone()[0]
            for v, (_, cond) in CATEGORY_VIEWS.items()
        }
    return rows, counts


def _category_ctx() -> dict:
    groups = []
    for main, main_lbl in [*C.MAIN_CATEGORIES.items(), (C.PFAND_MAIN, "Pfand")]:
        groups.append((main_lbl, [(code, lbl) for code, (m, lbl) in C.SUBCATEGORIES.items() if m == main]))
    return {"category_groups": groups, "source_labels": categorizer.SOURCE_LABELS, "label_of": C.label_of,
            "main_of": C.main_of}


@router.get("/kategorien", response_class=HTMLResponse)
async def categories_page(request: Request, ansicht: str = "offen", q: str | None = None):
    ansicht = ansicht if ansicht in CATEGORY_VIEWS else "offen"
    rows, counts = _category_rows(ansicht, (q or "").strip() or None)
    return templates.TemplateResponse(
        request,
        "categories.html",
        {
            "active": "kategorien", "rows": rows, "counts": counts, "views": CATEGORY_VIEWS, "view": ansicht,
            "q": q or "", "pending_llm": categorizer.count_pending_for_llm(),
            "llm_enabled": get_settings().category_llm, **_category_ctx(),
        },
    )


@router.post("/kategorien/zuordnen", response_class=HTMLResponse)
async def assign_category(request: Request, key: str = Form(...), code: str = Form(""), name: str = Form("")):
    code = code or None
    if code is not None and code not in C.SUBCATEGORIES:
        raise HTTPException(400, "Unbekannte Kategorie")
    with get_db() as db:
        categorizer.set_category(db, key, code, name)
    if request.headers.get("HX-Request"):
        rows, _ = _category_rows("alle", None, limit=100000)
        row = next((r for r in rows if r["key"] == key), None)
        return templates.TemplateResponse(request, "partials/category_row.html",
                                          {"row": row, "saved": True, **_category_ctx()})
    return RedirectResponse("/kategorien", status_code=303)


@router.post("/kategorien/bestaetigen")
async def confirm_category_suggestions(quelle: str = Form(...)):
    source = {"ki": "ki", "laden": "haendler"}.get(quelle)
    if not source:
        raise HTTPException(400)
    with get_db() as db:
        categorizer.confirm_suggestions(db, source)
    return RedirectResponse(f"/kategorien?ansicht={quelle}", status_code=303)


@router.post("/positionen/{item_id}/kategorie", response_class=HTMLResponse)
async def item_category(request: Request, item_id: int, code: str = Form("")):
    code = code or None
    if code is not None and code not in C.SUBCATEGORIES:
        raise HTTPException(400, "Unbekannte Kategorie")
    with get_db() as db:
        row = db.execute("SELECT product_key, name FROM items WHERE id = ?", (item_id,)).fetchone()
        if not row:
            raise HTTPException(404)
        key = row["product_key"] or C.product_key(row["name"])
        db.execute("UPDATE items SET product_key = ? WHERE id = ? AND product_key IS NULL", (key, item_id))
        categorizer.set_category(db, key, code)
        receipt_id = db.execute("SELECT receipt_id FROM items WHERE id = ?", (item_id,)).fetchone()[0]
    if request.headers.get("HX-Request"):
        return HTMLResponse("", headers={"HX-Refresh": "true"})
    return RedirectResponse(f"/bons/{receipt_id}", status_code=303)
