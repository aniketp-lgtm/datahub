import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import delete, select

from . import ask, audit
from .config import get_settings
from .db import SessionLocal
from .models import File, Folder, Project, User, now
from .routers import access, admin, settings as settings_router, privacy as privacy_router, audit as audit_router, auth, contacts, dashboard, downloads, duplicates, explorer, files, folders, notifications, projects, registers, sheets, sheet_extras, searches, records, master, views, notes, assistant as assistant_router
from .records import TooMany
from .security import hash_password

log = logging.getLogger("datahub")


def bootstrap_admin() -> None:
    """Creates the first administrator from the environment, once."""
    s = get_settings()
    if not (s.bootstrap_admin_email and s.bootstrap_admin_password):
        return
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.system_role == "admin").limit(1)):
            return
        admin_user = User(email=s.bootstrap_admin_email.lower(), name=s.bootstrap_admin_name, system_role="admin",
                          password_hash=hash_password(s.bootstrap_admin_password))
        db.add(admin_user)
        db.flush()
        audit.log(db, admin_user, "First administrator created")
        db.commit()


def empty_old_trash() -> None:
    """Removes files that have been in the trash longer than the retention period."""
    cutoff = now() - timedelta(days=get_settings().trash_days)
    with SessionLocal() as db:
        for f in db.scalars(select(File).where(File.deleted_at < cutoff)):
            files.purge(db, f, None)
        db.flush()
        for fo in db.scalars(select(Folder).where(Folder.deleted_at < cutoff)):
            if db.get(Folder, fo.id) is not None:  # folders inside an earlier one are already gone
                db.delete(fo)
        db.flush()
        for p in list(db.scalars(select(Project).where(Project.deleted_at < cutoff))):
            for f in db.scalars(select(File).where(File.project_id == p.id)):
                files.purge(db, f, None)
            db.flush()
            audit.log(db, None, "Project permanently deleted", detail=p.name)
            db.flush()
            db.execute(delete(Project).where(Project.id == p.id))  # access, folders, pins and master sheet go with it
        db.commit()


async def _keep_registers_fresh():
    """Every few minutes, registers with changes are written to their Google Sheet again.
    Once a day every register is rewritten in full, which repairs anything edited by hand."""
    from . import registers as reg
    ticks = 0
    while True:
        await asyncio.sleep(get_settings().register_sync_seconds)
        ticks += 1
        full = ticks % max(1, 86400 // get_settings().register_sync_seconds) == 0
        try:
            await asyncio.to_thread(reg.sync_pending, full)
        except Exception:
            log.exception("register sync failed")


async def _keep_tidy():
    """Once a day: old notifications go, and accounts deactivated long ago are erased."""
    from . import privacy
    while True:
        try:
            def run():
                with SessionLocal() as db:
                    return privacy.clean_up(db)
            await asyncio.to_thread(run)
        except Exception:
            log.exception("daily clean-up failed")
        await asyncio.sleep(86400)


async def _keep_sheets_fresh():
    """Linked Google Sheets are refreshed on a timer, and checked again when their content changed."""
    from . import sheetlink
    while True:
        await asyncio.sleep(get_settings().sheet_sync_seconds)
        try:
            await asyncio.to_thread(sheetlink.sync_all)
        except Exception:
            log.exception("sheet sync failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    if not s.test_mode and s.secret_key.startswith("dev-only"):
        raise RuntimeError("SECRET_KEY must be set")
    try:
        bootstrap_admin()
        empty_old_trash()
    except Exception:  # e.g. migrations not applied yet
        log.exception("startup tasks failed")
    tasks = [asyncio.create_task(_keep_registers_fresh()), asyncio.create_task(_keep_sheets_fresh()), asyncio.create_task(_keep_tidy())]
    yield
    for task in tasks:
        task.cancel()


app = FastAPI(title="DataHub", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")


@app.middleware("http")
async def guard(request: Request, call_next):
    # Changes must come from our own pages: a custom header cannot be sent by a
    # plain cross-site form, which blocks cross-site request forgery.
    if request.url.path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS"):
        if request.headers.get("x-datahub") != "1":
            return JSONResponse({"detail": "Missing request header"}, status_code=400)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    # Only our own pages may embed anything, and only the signed file links (the PDF preview).
    response.headers["X-Frame-Options"] = "SAMEORIGIN" if request.url.path.startswith("/api/files/raw/") else "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(TooMany)
def too_many(request: Request, exc: TooMany):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/config")
def public_config():
    s = get_settings()
    return {"test_mode": s.test_mode, "max_upload_mb": s.max_upload_mb,
            "temporary_storage": s.storage_backend != "s3",
            "email": bool(s.smtp_host),
            "assistant": ask.enabled()}


for r in (auth.router, admin.router, projects.router, access.router, files.router, folders.router,
          duplicates.router, contacts.router, notifications.router, registers.router, sheets.router, sheet_extras.router, audit_router.router, settings_router.router, privacy_router.router, explorer.router, dashboard.router, searches.router, downloads.router, records.router, views.router, notes.router, master.router, assistant_router.router):
    app.include_router(r)

# The built website (frontend/dist) is served by the same service.
_static = os.path.abspath(get_settings().static_dir)
if os.path.isdir(_static):
    app.mount("/assets", StaticFiles(directory=os.path.join(_static, "assets")), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            return JSONResponse({"detail": "Not found"}, status_code=404)
        candidate = os.path.abspath(os.path.join(_static, path))
        if path and candidate.startswith(_static + os.sep) and os.path.isfile(candidate):
            return FileResponse(candidate)
        return FileResponse(os.path.join(_static, "index.html"))
