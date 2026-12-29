"""Possible duplicates: listing them and recording a person's decision."""
import json
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, aliased

from .. import audit, dupview
from .. import permissions as perm
from ..db import get_db
from ..models import DuplicateFinding, File, User, now
from ..processing import process_file
from ..security import current_user
from ..storage import get_storage
from .files import add_version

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


ROW_KINDS = ("repeated_rows", "row_overlap", "row_conflict")


def _for_review(db: Session, user: User, finding_id: uuid.UUID) -> DuplicateFinding:
    """A finding about rows, for someone who may decide on it (and so may see the contents)."""
    d = db.get(DuplicateFinding, finding_id)
    if d is None or perm.level(db, user, d.file.project) == perm.NONE:
        raise perm.not_found()
    if not _can_edit(db, user, d.file):
        raise perm.forbidden("The uploader or a project manager decides")
    if d.status != "open":
        raise HTTPException(409, "This has already been decided")
    if d.kind not in ROW_KINDS or d.file.deleted_at is not None or (d.other_file is not None and d.other_file.deleted_at is not None):
        raise perm.not_found()
    return d


def _load(f: File) -> tuple[bytes, list]:
    try:
        with get_storage().open(f.storage_key) as src:
            data = src.read()
        return data, dupview.read(f.name, data)
    except Exception:
        raise HTTPException(410, f"“{f.name}” can no longer be read. On the free test setup, uploaded files are cleared "
                                 "when the server restarts; upload it again.")


def _marks(d: DuplicateFinding, sheets: list, other: list | None) -> tuple[dict, dict, list]:
    """What is flagged in the file and in the other one, and for differing records the pairs."""
    if d.kind == "repeated_rows":
        return dupview.repeats(sheets), {}, []
    if d.kind == "row_overlap":
        return (*dupview.shared(sheets, other), [])
    pairs = dupview.conflicts(sheets, other)
    return ({(p["file"]["tab"], p["file"]["no"]): {"mark": "diff"} for p in pairs},
            {(p["other"]["tab"], p["other"]["no"]): {"mark": "diff"} for p in pairs}, pairs)


@router.get("/{finding_id}")
def review(finding_id: uuid.UUID, everything: bool = False, user: User = Depends(current_user),
           db: Session = Depends(get_db)):
    d = _for_review(db, user, finding_id)
    loaded = [(d.file, *_load(d.file))]
    if d.other_file is not None:
        loaded.append((d.other_file, *_load(d.other_file)))
    marks_file, marks_other, pairs = _marks(d, loaded[0][2], loaded[1][2] if len(loaded) > 1 else None)
    sides = []
    for side, (f, data, sheets), marks in zip(("file", "other"), loaded, (marks_file, marks_other)):
        may = _can_edit(db, user, f)
        reason = dupview.why_not(f.name, f.link is not None) or ("" if may else "Only its uploader or a project manager can change it.")
        sides.append({"side": side, "file": _brief(db, user, f), "version": f.current_version, "why_not": reason,
                      "warning": "" if reason else dupview.warning(f.name, data),
                      "tabs": [] if pairs else dupview.tabs(sheets, marks, everything)})
    return {**finding_out(db, user, d), "sides": sides, "pairs": pairs[:500], "pair_count": len(pairs)}


class RemoveIn(BaseModel):
    side: str = Field(pattern="^(file|other)$")
    version: int  # the version the person was looking at
    keep: list[tuple[str, int]] = Field(default=[], max_length=20000)  # flagged rows they unticked


@router.post("/{finding_id}/remove-rows")
def remove_rows(finding_id: uuid.UUID, body: RemoveIn, background: BackgroundTasks,
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = _for_review(db, user, finding_id)
    f = d.file if body.side == "file" else d.other_file
    if f is None:
        raise perm.not_found()
    if not _can_edit(db, user, f):
        raise perm.forbidden()
    reason = dupview.why_not(f.name, f.link is not None)
    if reason:
        raise HTTPException(409, reason)
    db.refresh(f, with_for_update=True)
    if f.current_version != body.version or f.status != "ready":
        raise HTTPException(409, "The file has changed since you opened it. Reload the page and look again")
    data, sheets = _load(f)
    other = None
    if d.other_file is not None:
        other = _load(d.other_file if body.side == "file" else d.file)[1]
    mine, theirs = (sheets, other) if body.side == "file" else (other, sheets)
    marks_file, marks_other, _ = _marks(d, mine, theirs)
    flagged = {k for k, m in (marks_file if body.side == "file" else marks_other).items() if m["mark"] != "keep"}
    gone = flagged - set(body.keep)  # only ever rows that are flagged
    if not gone:
        raise HTTPException(422, "No rows are ticked")
    try:
        new = dupview.without_rows(f.name, data, gone)
    except Exception:
        raise HTTPException(422, "This file could not be rewritten. Remove the rows in the original and upload it again")
    version_no = add_version(db, f, new, user, "Duplicate rows removed", f"{f.name}: {len(gone)} rows removed, now v{{v}}")
    d.status, d.decided_by, d.decided_at = "resolved", user.id, now()
    db.commit()
    background.add_task(process_file, f.id)
    return {"ok": True, "removed": len(gone), "version": version_no}
