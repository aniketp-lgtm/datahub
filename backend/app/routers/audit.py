import uuid
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import permissions as perm
from ..db import get_db
from ..models import AuditLog, User
from ..security import current_user

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("")
def list_audit(project_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None, action: str = "",
               date_from: date | None = None, date_to: date | None = None,
               page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
               user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Administrators see everything. Managers and project managers see their projects only."""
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
    total = db.scalar(select(func.count()).select_from(AuditLog).where(*cond))
    rows = db.scalars(select(AuditLog).where(*cond).order_by(AuditLog.at.desc(), AuditLog.id.desc())
                      .offset((page - 1) * page_size).limit(page_size))
    return {"total": total, "page": page, "page_size": page_size, "items": [
        {"id": r.id, "at": r.at, "user": r.user.name if r.user else "System", "action": r.action,
         "project": r.project.name if r.project else None, "detail": r.detail} for r in rows]}
