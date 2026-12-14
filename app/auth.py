"""Anmeldung: einmal Passwort eingeben, danach merkt sich das Gerät die Anmeldung.

Beim Anmelden bekommt das Gerät ein zufälliges Token als Cookie (gültig REMEMBER_DAYS, jeder Besuch verlängert).
In der Datenbank steht nur der SHA-256 davon. So bleibt man angemeldet – auch nach Updates, Neustarts oder
einem neuen SECRET_KEY –, und unter „Mehr“ lässt sich jedes Gerät einzeln abmelden.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import PlainTextResponse, RedirectResponse

from .config import get_settings
from .db import get_db

COOKIE = "ra_device"
SHORTCUT_PREFIX = "Kurzbefehl"
# Nur hier gilt auch ein Schlüssel im Header (Authorization: Bearer …) – für den iOS-Kurzbefehl im Teilen-Menü
BEARER_PATHS = ("/api/upload",)
PUBLIC_PATHS = ("/login", "/static/", "/manifest.webmanifest", "/health")
REFRESH_AFTER = timedelta(hours=12)  # last_seen und Cookie-Laufzeit höchstens alle 12 h auffrischen


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def check_password(password: str) -> bool:
    expected = get_settings().app_password
    return bool(expected) and secrets.compare_digest(password.encode(), expected.encode())


def device_name(user_agent: str) -> str:
    ua = user_agent or ""
    device = next((n for k, n in [("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
                                  ("Macintosh", "Mac"), ("Windows", "Windows"), ("Linux", "Linux")] if k in ua), "Gerät")
    browser = next((n for k, n in [("Edg/", "Edge"), ("Firefox/", "Firefox"), ("CriOS", "Chrome"), ("Chrome/", "Chrome"),
                                   ("Safari/", "Safari")] if k in ua), "")
    if device in ("iPhone", "iPad") and "Safari/" not in ua and "CriOS" not in ua:
        browser = "Home-Bildschirm"
    return f"{device} · {browser}" if browser else device


def set_cookie(response: Response, token: str, request: Request) -> None:
    response.set_cookie(
        COOKIE, token, max_age=get_settings().remember_days * 86400, httponly=True, samesite="lax",
        secure=request.url.scheme == "https", path="/",
    )


def create_device(request: Request, response: Response) -> None:
    token = secrets.token_urlsafe(32)
    with get_db() as db:
        db.execute(
            "INSERT INTO devices (token_hash, name, last_ip) VALUES (?, ?, ?)",
            (_hash(token), device_name(request.headers.get("user-agent", "")),
             request.client.host if request.client else None),
        )
    set_cookie(response, token, request)


def create_shortcut_token(request: Request) -> str:
    """Schlüssel für einen Kurzbefehl. Steht wie ein Gerät in der Liste und lässt sich dort abmelden."""
    token = secrets.token_urlsafe(32)
    from_device = device_name(request.headers.get("user-agent", "")).split(" · ")[0]
    with get_db() as db:
        db.execute(
            "INSERT INTO devices (token_hash, name, last_ip) VALUES (?, ?, ?)",
            (_hash(token), f"{SHORTCUT_PREFIX} · Teilen-Menü ({from_device})",
             request.client.host if request.client else None),
        )
    return token


def _bearer(request: Request) -> str | None:
    if not request.url.path.startswith(BEARER_PATHS):
        return None
    auth = request.headers.get("authorization", "")
    scheme, _, value = auth.strip().partition(" ")
    if scheme.lower() != "bearer":
        return None
    return value.strip() or None


def current_device(request: Request) -> dict | None:
    token = request.cookies.get(COOKIE) or _bearer(request)
    if not token:
        return None
    with get_db() as db:
        row = db.execute("SELECT * FROM devices WHERE token_hash = ?", (_hash(token),)).fetchone()
    return dict(row) if row else None


def forget_device(request: Request) -> None:
    token = request.cookies.get(COOKIE)
    if token:
        with get_db() as db:
            db.execute("DELETE FROM devices WHERE token_hash = ?", (_hash(token),))


class DeviceAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path.startswith(PUBLIC_PATHS):
            return await call_next(request)
        device = current_device(request)
        if device is None:
            if request.headers.get("HX-Request"):
                return PlainTextResponse("", status_code=401, headers={"HX-Redirect": "/login"})
            if request.method != "GET" or path.startswith(("/upload", "/partials", "/api/")):
                return PlainTextResponse("Nicht angemeldet", status_code=401)
            nxt = path + (f"?{request.url.query}" if request.url.query else "")
            return RedirectResponse(f"/login?next={nxt}", status_code=303)
        request.state.device = device
        response = await call_next(request)
        last = datetime.fromisoformat(device["last_seen"]).replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - last > REFRESH_AFTER:
            with get_db() as db:
                db.execute("UPDATE devices SET last_seen = datetime('now'), last_ip = ? WHERE id = ?",
                           (request.client.host if request.client else None, device["id"]))
            if request.cookies.get(COOKIE):
                set_cookie(response, request.cookies[COOKIE], request)  # Frist verlängern
        return response
