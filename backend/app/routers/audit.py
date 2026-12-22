import csv
import io
import uuid
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit as audit_mod
from .. import permissions as perm
from ..db import get_db
from ..models import AuditLog, User
from ..security import current_user

router = APIRouter(prefix="/api/audit", tags=["audit"])


EXPORT_LIMIT = 100_000


def _conditions(db, user, project_id, user_id, action, date_from, date_to) -> list:
    """The same filters for the screen and the export. Administrators see everything; managers and
    project managers see their projects only."""
    cond = []
    if user.system_role != "admin":
        managed = perm.managed_project_ids(db, user)
        if db.scalar(select(func.count()).select_from(managed.subquery())) == 0:
            raise perm.forbidden()
        cond.append(AuditLog.project_id.in_(managed))
    if project_id:
        cond.append(AuditLog.project_id == project_id)
    if user_id:
        cond.append(AuditLog.user_id == user_id)
    if action:
        cond.append(AuditLog.action.ilike("%" + action.replace("%", "") + "%"))
    if date_from:
        cond.append(AuditLog.at >= datetime.combine(date_from, time.min, timezone.utc))
    if date_to:
        cond.append(AuditLog.at < datetime.combine(date_to + timedelta(days=1), time.min, timezone.utc))
    return cond


@router.get("")
def list_audit(project_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None, action: str = "",
               date_from: date | None = None, date_to: date | None = None,
               page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
               user: User = Depends(current_user), db: Session = Depends(get_db)):
    cond = _conditions(db, user, project_id, user_id, action, date_from, date_to)
    total = db.scalar(select(func.count()).select_from(AuditLog).where(*cond))
    rows = db.scalars(select(AuditLog).where(*cond).order_by(AuditLog.at.desc(), AuditLog.id.desc())
                      .offset((page - 1) * page_size).limit(page_size))
    return {"total": total, "page": page, "page_size": page_size, "items": [
        {"id": r.id, "at": r.at, "user": r.user.name if r.user else "System", "action": r.action,
         "project": r.project.name if r.project else None, "detail": r.detail} for r in rows]}


def _safe(value) -> str:
    """Spreadsheet programs run text that starts with = + - or @ as a formula, so such text gets a quote in front."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@router.get("/export")
def export_audit(project_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None, action: str = "",
                 date_from: date | None = None, date_to: date | None = None,
                 user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The log with the screen's filters, as a CSV file. Who exported what is itself logged."""
    cond = _conditions(db, user, project_id, user_id, action, date_from, date_to)
    total = db.scalar(select(func.count()).select_from(AuditLog).where(*cond)) or 0
    rows = db.scalars(select(AuditLog).where(*cond).order_by(AuditLog.at.desc(), AuditLog.id.desc()).limit(EXPORT_LIMIT))
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["When (UTC)", "Who", "Action", "Project", "Detail"])
    for r in rows:
        writer.writerow([r.at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), _safe(r.user.name if r.user else "System"),
                         _safe(r.action), _safe(r.project.name if r.project else ""), _safe(r.detail)])
    scope = ", ".join(k for k, v in {"project": project_id, "user": user_id, "action": action, "from": date_from, "to": date_to}.items() if v)
    audit_mod.log(db, user, "Audit log exported", project_id=project_id,
                  detail=f"{min(total, EXPORT_LIMIT)} entries" + (f" (filters: {scope})" if scope else ""))
    db.commit()
    name = f"audit-log-{datetime.now(timezone.utc):%Y%m%d-%H%M}.csv"
    return StreamingResponse(iter(["\ufeff" + out.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{name}"',
                                      "X-Export-Truncated": "1" if total > EXPORT_LIMIT else "0"})
