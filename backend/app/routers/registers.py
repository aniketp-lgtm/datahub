"""Administrator-only: which Google Sheets receive the registers."""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit
from .. import registers as reg
from ..sheetutil import service_account_email, sheet_id_from
from ..db import get_db
from ..models import Project, Register, User
from ..schemas import RegisterIn
from ..security import require_admin

router = APIRouter(prefix="/api/admin/registers", tags=["registers"])


def _out(r: Register) -> dict:
    return {"id": r.id, "project": {"id": r.project_id, "name": r.project.name} if r.project_id else None,
            "sheet_url": r.sheet_url, "last_synced_at": r.last_synced_at, "last_error": r.last_error,
            "pending": r.dirty}


@router.get("")
def list_registers(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(Register)).all()
    return {"google_ready": service_account_email() is not None, "service_account_email": service_account_email(),
            "company": next((_out(r) for r in rows if r.project_id is None), None),
            "projects": sorted((_out(r) for r in rows if r.project_id and r.project.deleted_at is None), key=lambda r: r["project"]["name"].lower()),
            "all_projects": [{"id": p.id, "name": p.name} for p in db.scalars(
                select(Project).where(Project.deleted_at.is_(None)).order_by(func.lower(Project.name)))]}


@router.put("")
def set_register(body: RegisterIn, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    sheet_id = sheet_id_from(body.sheet_url)
    if body.project_id is not None and db.get(Project, body.project_id) is None:
        raise HTTPException(404, "Not found")
    cond = Register.project_id == body.project_id if body.project_id else Register.project_id.is_(None)
    r = db.scalar(select(Register).where(cond)) or Register(project_id=body.project_id)
    # One sheet holds one register: a project's sheet must never receive the company-wide register.
    clash = db.scalar(select(Register).where(Register.sheet_id == sheet_id, Register.id != r.id)) if r.id else \
        db.scalar(select(Register).where(Register.sheet_id == sheet_id))
    if clash is not None:
        raise HTTPException(409, "This sheet is already used for another register. Use a separate sheet for each.")
    r.sheet_url, r.sheet_id, r.dirty, r.last_error, r.set_by = body.sheet_url.strip(), sheet_id, True, "", admin.id
    db.add(r)
    audit.log(db, admin, "Register sheet connected", project_id=body.project_id,
              detail="company-wide" if body.project_id is None else "project register")
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "This sheet is already used for another register")
    return _out(r)


@router.post("/{register_id}/sync")
def sync_now(register_id: uuid.UUID, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    r = db.get(Register, register_id)
    if r is None:
        raise HTTPException(404, "Not found")
    if not reg.sync(db, r):
        raise HTTPException(409, r.last_error)
    return _out(r)


@router.delete("/{register_id}")
def disconnect(register_id: uuid.UUID, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Stops writing to the sheet. The sheet itself is left as it is."""
    r = db.get(Register, register_id)
    if r is None:
        raise HTTPException(404, "Not found")
    audit.log(db, admin, "Register sheet disconnected", project_id=r.project_id)
    db.delete(r)
    db.commit()
    return {"ok": True}
