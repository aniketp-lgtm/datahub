"""The manager and administrator dashboard: numbers for the projects the person manages (all, for an
administrator). Counts only; nothing here exposes file contents."""
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import permissions as perm
from ..db import get_db
from ..models import AccessRequest, AuditLog, DuplicateFinding, File, Project, User
from ..security import current_user

router = APIRouter(prefix="/api", tags=["dashboard"])


def _days(rows, start: date, n: int) -> list[dict]:
    got = {r[0].date() if isinstance(r[0], datetime) else r[0]: r[1] for r in rows}
    return [{"day": (start + timedelta(days=i)).isoformat(), "count": got.get(start + timedelta(days=i), 0)} for i in range(n)]


@router.get("/dashboard")
def dashboard(days: int = Query(30, ge=7, le=90), user: User = Depends(current_user), db: Session = Depends(get_db)):
    pids = perm.managed_project_ids(db, user)
    if db.scalar(select(func.count()).select_from(pids.subquery())) == 0:
        raise perm.forbidden()
    today = datetime.now(timezone.utc).date()
    start = today - timedelta(days=days - 1)
    since = datetime.combine(start, datetime.min.time(), timezone.utc)
    live = [File.project_id.in_(pids), File.deleted_at.is_(None), File.status != "rejected"]

    projects = db.execute(select(Project.id, Project.name, Project.archived).where(Project.id.in_(pids))).all()
    per = {pid: {"id": pid, "name": name, "files": 0, "bytes": 0, "last_upload": None} for pid, name, _ in projects}
    for pid, n, b, last in db.execute(select(File.project_id, func.count(), func.coalesce(func.sum(File.size_bytes), 0),
                                             func.max(File.uploaded_at)).where(*live).group_by(File.project_id)):
        per[pid].update(files=n, bytes=int(b), last_upload=last)
    by_type = dict(db.execute(select(File.file_type, func.count()).where(*live).group_by(File.file_type)).all())
    status = dict(db.execute(select(File.status, func.count()).where(File.project_id.in_(pids), File.deleted_at.is_(None))
                             .group_by(File.status)).all())

    uploads = db.execute(select(func.date(File.uploaded_at), func.count()).where(
        File.project_id.in_(pids), File.uploaded_at >= since).group_by(func.date(File.uploaded_at))).all()
    activity = db.execute(select(func.date(AuditLog.at), func.count()).where(
        AuditLog.project_id.in_(pids), AuditLog.at >= since).group_by(func.date(AuditLog.at))).all()
    refused = db.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.project_id.in_(pids), AuditLog.at >= since, AuditLog.action.ilike("Refused%"))) or 0
    top = db.execute(select(User.name, func.count().label("n")).select_from(File).join(User, User.id == File.uploaded_by).where(
        File.project_id.in_(pids), File.uploaded_at >= since).group_by(User.id, User.name)
        .order_by(func.count().desc(), User.name).limit(5)).all()
    recent = db.scalars(select(AuditLog).where(AuditLog.project_id.in_(pids)).order_by(AuditLog.at.desc(), AuditLog.id.desc()).limit(8))

    out = {
        "days": days,
        "totals": {"projects": len(projects), "active_projects": sum(1 for p in projects if not p[2]),
                   "files": sum(v["files"] for v in per.values()), "bytes": sum(v["bytes"] for v in per.values()),
                   "uploads_period": sum(c for _, c in uploads), "activity_period": sum(c for _, c in activity),
                   "refused_period": refused},
        "attention": {
            "processing": status.get("processing", 0), "rejected": status.get("rejected", 0),
            "open_duplicates": db.scalar(select(func.count()).select_from(DuplicateFinding).where(
                DuplicateFinding.project_id.in_(pids), DuplicateFinding.status == "open")) or 0,
            "pending_requests": db.scalar(select(func.count()).select_from(AccessRequest).where(
                AccessRequest.status == "pending", AccessRequest.project_id.in_(pids), AccessRequest.user_id != user.id)) or 0,
            "in_trash": db.scalar(select(func.count()).select_from(File).where(
                File.project_id.in_(pids), File.deleted_at.is_not(None))) or 0},
        "uploads_per_day": _days(uploads, start, days),
        "activity_per_day": _days(activity, start, days),
        "file_types": [{"type": k, "count": v} for k, v in sorted(by_type.items(), key=lambda kv: -kv[1])],
        "projects": sorted(per.values(), key=lambda p: -p["bytes"])[:10],
        "top_uploaders": [{"name": n, "count": c} for n, c in top],
        "recent": [{"at": r.at, "user": r.user.name if r.user else "System", "action": r.action,
                    "project": r.project.name if r.project else None, "detail": r.detail[:140]} for r in recent],
    }
    if user.system_role == "admin":
        roles = dict(db.execute(select(User.system_role, func.count()).where(User.is_active.is_(True)).group_by(User.system_role)).all())
        out["people"] = {"active": sum(roles.values()), "inactive": db.scalar(select(func.count()).select_from(User).where(
            User.is_active.is_(False), User.erased_at.is_(None))) or 0, "by_role": roles}
    return out
