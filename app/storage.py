"""PDF speichern, sofort einlesen und in der Datenbank ablegen. Kein Warteschlangen-Betrieb nötig:
ein eBon ist in Millisekunden gelesen."""
from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

from .categorizer import categorize_receipt
from .config import get_settings
from .db import LEGACY_PENDING, STATUS_DONE, STATUS_ERROR, STATUS_REVIEW, get_db
from .ebon import Ebon, EbonError, parse_pdf

log = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 20 * 1024 * 1024


class UploadError(Exception):
    pass


@dataclass
class SavedUpload:
    receipt_id: int
    duplicate: bool
    status: str
    merchant: str | None = None
    total: float | None = None
    date: str | None = None
    message: str | None = None


def receipt_file_path(file_path: str) -> Path:
    return get_settings().upload_dir / file_path


def _store(db: sqlite3.Connection, receipt_id: int, ebon: Ebon, text: str) -> str:
    status = STATUS_DONE if ebon.ok else STATUS_REVIEW
    db.execute(
        """UPDATE receipts SET merchant = ?, branch = ?, purchase_date = ?, purchase_time = ?, bon_nr = ?, total = ?,
               payment_method = ?, raw_text = ?, text_source = 'pdf', llm_raw = NULL, review_notes = ?,
               status = ?, status_detail = ?, processed_at = datetime('now'), updated_at = datetime('now')
           WHERE id = ?""",
        (ebon.merchant, ebon.branch, ebon.date, ebon.time, ebon.bon_nr, ebon.total, ebon.payment, text,
         "\n".join(ebon.problems) or None, status, f"{len(ebon.items)} Positionen", receipt_id),
    )
    db.execute("DELETE FROM items WHERE receipt_id = ?", (receipt_id,))
    db.executemany(
        "INSERT INTO items (receipt_id, position, name, price, vat, qty) VALUES (?, ?, ?, ?, ?, ?)",
        [(receipt_id, n, i.name, i.price, i.vat, i.qty) for n, i in enumerate(ebon.items, 1)],
    )
    categorize_receipt(db, receipt_id)
    return status


def _fail(db: sqlite3.Connection, receipt_id: int, message: str) -> str:
    db.execute(
        "UPDATE receipts SET status = ?, status_detail = ?, updated_at = datetime('now') WHERE id = ?",
        (STATUS_ERROR, message[:500], receipt_id),
    )
    return STATUS_ERROR


def process(db: sqlite3.Connection, receipt_id: int, keep_existing: bool = False) -> SavedUpload | None:
    """PDF eines Bons (neu) einlesen. Fehler landen am Bon, nicht als Exception.

    keep_existing: Bons, die schon Positionen haben (z. B. aus der alten KI-Version), nur ersetzen, wenn das neue
    Einlesen fehlerfrei klappt. Sonst bleibt alles, wie es war (Rückgabe None).
    """
    r = db.execute("SELECT file_path, mime_type FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
    if keep_existing and db.execute("SELECT 1 FROM items WHERE receipt_id = ? LIMIT 1", (receipt_id,)).fetchone():
        try:
            ebon, _ = parse_pdf(receipt_file_path(r["file_path"]))
        except (EbonError, OSError):
            return None
        if not ebon.ok:
            return None
    if r["mime_type"] != "application/pdf":
        status = _fail(db, receipt_id, "Kein PDF – Fotos werden nicht mehr ausgewertet.")
        return SavedUpload(receipt_id, False, status, message="Kein PDF")
    try:
        ebon, text = parse_pdf(receipt_file_path(r["file_path"]))
    except EbonError as exc:
        return SavedUpload(receipt_id, False, _fail(db, receipt_id, str(exc)), message=str(exc))
    status = _store(db, receipt_id, ebon, text)
    dup = None
    if ebon.date and ebon.total is not None:
        dup = db.execute(
            """SELECT id FROM receipts WHERE id != ? AND purchase_date = ? AND total = ?
                 AND COALESCE(purchase_time, '') = COALESCE(?, '') AND status != 'fehler'""",
            (receipt_id, ebon.date, ebon.total, ebon.time),
        ).fetchone()
    if dup:
        notes = "Gleicher Einkauf wie Bon #%d (Datum, Uhrzeit, Summe)? Dann bitte einen löschen." % dup[0]
        db.execute(
            "UPDATE receipts SET status = ?, review_notes = TRIM(COALESCE(review_notes, '') || char(10) || ?) WHERE id = ?",
            (STATUS_REVIEW, notes, receipt_id),
        )
        status = STATUS_REVIEW
    log.info("Bon %s: %s, %s, %d Positionen, Summe %s, %s", receipt_id, ebon.merchant, ebon.date, len(ebon.items),
             ebon.total, "ok" if status == STATUS_DONE else "prüfen")
    msg = None if status == STATUS_DONE else ("; ".join(ebon.problems) or "Möglicherweise doppelt")
    return SavedUpload(receipt_id, False, status, ebon.merchant, ebon.total, ebon.date, msg)


def save_upload(stream: BinaryIO, original_name: str | None) -> SavedUpload:
    settings = get_settings()
    settings.ensure_dirs()
    sha = hashlib.sha256()
    size = 0
    head = b""
    fd, tmp_name = tempfile.mkstemp(dir=settings.upload_dir, prefix=".upload-")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out:
            while chunk := stream.read(1024 * 1024):
                if len(head) < 8:
                    head += chunk[: 8 - len(head)]
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise UploadError("Datei ist größer als 20 MB.")
                sha.update(chunk)
                out.write(chunk)
        if size == 0:
            raise UploadError("Datei ist leer.")
        if not head.startswith(b"%PDF"):
            raise UploadError("Nur PDF-Kassenbons (eBon) werden unterstützt.")
        digest = sha.hexdigest()

        with get_db() as db:
            row = db.execute("SELECT id, status, merchant, total, purchase_date FROM receipts WHERE file_hash = ?",
                             (digest,)).fetchone()
            if row:
                return SavedUpload(row["id"], True, row["status"], row["merchant"], row["total"], row["purchase_date"],
                                   "Schon vorhanden")
            rel = Path(datetime.now().strftime("%Y-%m")) / f"{digest[:20]}.pdf"
            target = settings.upload_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(tmp, target)
            cur = db.execute(
                "INSERT INTO receipts (file_path, original_name, mime_type, file_hash, status) VALUES (?, ?, ?, ?, ?)",
                (rel.as_posix(), original_name, "application/pdf", digest, STATUS_DONE),
            )
            return process(db, cur.lastrowid)
    finally:
        tmp.unlink(missing_ok=True)


def process_legacy_pending() -> int:
    """Beim Start: Bons aus der alten Warteschlange (KI-Version) jetzt direkt einlesen."""
    with get_db() as db:
        ids = [r[0] for r in db.execute(
            f"SELECT id FROM receipts WHERE status IN ({','.join('?' * len(LEGACY_PENDING))})", LEGACY_PENDING)]
        for rid in ids:
            process(db, rid)
    return len(ids)


def reprocess_all(keep_existing: bool = True) -> int:
    """Alle PDF-Bons neu einlesen (z. B. nach einem Update des Einlesens). Gibt die Zahl der neu gelesenen zurück."""
    n = 0
    with get_db() as db:
        ids = [r[0] for r in db.execute("SELECT id FROM receipts WHERE mime_type = 'application/pdf'")]
        for rid in ids:
            if process(db, rid, keep_existing=keep_existing) is not None:
                n += 1
    return n


EBON_VERSION = "1"


def upgrade_once() -> int:
    """Nach dem Umstieg von der KI-Version einmalig alle PDFs mit dem neuen Leser einlesen (Steuersatz, Menge)."""
    with get_db() as db:
        row = db.execute("SELECT value FROM meta WHERE key = 'ebon_version'").fetchone()
        if row and row[0] == EBON_VERSION:
            return 0
    n = reprocess_all(keep_existing=True)
    with get_db() as db:
        db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('ebon_version', ?)", (EBON_VERSION,))
    return n
