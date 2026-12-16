"""Possible duplicates: listing them and recording a person's decision."""
import json
import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, aliased

from .. import audit
from .. import permissions as perm
from ..db import get_db
from ..models import DuplicateFinding, File, User, now
from ..security import current_user

router = APIRouter(prefix="/api/duplicates", tags=["duplicates"])


def _can_edit(db: Session, user: User, f: File) -> bool:
    lv = perm.level(db, user, f.project)
    return lv >= perm.PROJECT_MANAGER or (f.uploaded_by == user.id and perm.can_upload(db, user, f.project))


def _brief(db: Session, user: User, f: File | None):
    if f is None:
        return None
    return {"id": f.id, "name": f.name, "uploader": f.uploader.name, "uploaded_at": f.uploaded_at,
            "can_edit": _can_edit(db, user, f)}


def finding_out(db: Session, user: User, d: DuplicateFinding) -> dict:
    return {"id": d.id, "kind": d.kind, "count": d.count, "total": d.total, "created_at": d.created_at,
            "examples": json.loads(d.detail or "[]"), "project": {"id": d.project_id, "name": d.file.project.name},
            "file": _brief(db, user, d.file), "other": _brief(db, user, d.other_file),
            "can_decide": _can_edit(db, user, d.file)}


def _open(extra=()):
    other = aliased(File)
    return (select(DuplicateFinding).join(File, File.id == DuplicateFinding.file_id)
            .outerjoin(other, other.id == DuplicateFinding.other_file_id)
            .where(DuplicateFinding.status == "open", File.deleted_at.is_(None),
                   or_(DuplicateFinding.other_file_id.is_(None), other.deleted_at.is_(None)), *extra)
            .order_by(DuplicateFinding.created_at.desc()))


def open_findings_for(db: Session, file_id: uuid.UUID):
    return db.scalars(_open([or_(DuplicateFinding.file_id == file_id, DuplicateFinding.other_file_id == file_id)]))


@router.get("")
def list_findings(project_id: uuid.UUID | None = None, user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    """Open findings in projects the user manages, plus those about the user's own uploads."""
    cond = [DuplicateFinding.project_id.in_(perm.visible_project_ids(db, user)),
            or_(DuplicateFinding.project_id.in_(perm.managed_project_ids(db, user)), File.uploaded_by == user.id)]
    if project_id:
        cond.append(DuplicateFinding.project_id == project_id)
    return [finding_out(db, user, d) for d in db.scalars(_open(cond).limit(200))]


@router.post("/{finding_id}/keep")
def keep_both(finding_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The decision "this is fine, keep everything". Removing a file instead goes through the trash."""
    d = db.get(DuplicateFinding, finding_id)
    if d is None or perm.level(db, user, d.file.project) == perm.NONE:
        raise perm.not_found()
    if not _can_edit(db, user, d.file):
        raise perm.forbidden()
    if d.status != "open":
        raise HTTPException(409, "This has already been decided")
    d.status, d.decided_by, d.decided_at = "kept", user.id, now()
    other = f" and {d.other_file.name}" if d.other_file else ""
    audit.log(db, user, "Duplicate reviewed: kept", project_id=d.project_id, file_id=d.file_id,
              detail=f"{d.kind.replace('_', ' ')}: {d.file.name}{other}")
    db.commit()
    return {"ok": True}
