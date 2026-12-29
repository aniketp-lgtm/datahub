"""Download requests: ask, climb the chain, decide file by file, grant for a time, revoke."""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from .. import audit, downloads as dl, notify
from .. import permissions as perm
from ..db import get_db
from ..models import (DownloadItem, DownloadRequest, File, GroupManager, Project, ProjectAccess, User, now)
from ..security import current_user
from . import explorer

router = APIRouter(prefix="/api", tags=["download requests"])
MAX_FILES = 2000


class RequestIn(BaseModel):
    project_id: uuid.UUID
    file_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_FILES)
    folder_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    whole_project: bool = False
    reason: str = Field(min_length=3, max_length=1000)
    days: int = 7


class DecideIn(BaseModel):
    approve: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_FILES)
    deny: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_FILES)
    note: str = Field("", max_length=500)
    days: int | None = None  # the administrator may grant for less time than was asked


def _trail(item: DownloadItem, stage: str, user: User, decision: str, note: str = "") -> None:
    item.trail = [*item.trail, {"stage": stage, "by": str(user.id), "name": user.name, "decision": decision,
                                "note": note, "at": now().isoformat()}]


@router.post("/download-requests", status_code=201)
def create_request(body: RequestIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.system_role == "admin":
        raise HTTPException(400, "Administrators can download directly")
    if body.days not in dl.DAYS:
        raise HTTPException(400, "Choose 1, 7 or 30 days")
    project = perm.get_project(db, user, body.project_id)
    cond = [File.project_id == project.id, File.deleted_at.is_(None), File.status == "ready"]
    if body.whole_project:
        wanted = select(File.id).where(*cond)
    else:
        ids = set(body.file_ids)
        for fid in body.folder_ids:
            folder = explorer._live_folder(db, project.id, fid)
            ids |= set(db.scalars(select(File.id).where(*cond, File.folder_id.in_(explorer.subtree(db, folder.id)))))
        if not ids:
            raise HTTPException(400, "Choose at least one file, a folder or the whole project")
        wanted = select(File.id).where(*cond, File.id.in_(ids))
    file_ids = list(db.scalars(wanted.limit(MAX_FILES + 1)))
    if not body.whole_project and set(file_ids) != ids:
        raise HTTPException(400, "Some of these files are not in this project or are not ready to download")
    if len(file_ids) > MAX_FILES:
        raise HTTPException(400, f"A request can cover {MAX_FILES} files at most. Split it into smaller requests.")
    state = dl.states(db, user, file_ids)
    skipped = sum(1 for i in file_ids if state[i] != "none")  # already allowed, or already asked for
    file_ids = [i for i in file_ids if state[i] == "none"]
    if not file_ids:
        raise HTTPException(409, "You can already download these files, or you have already asked for them")
    stage = dl.first_stage(db, user, project)
    req = DownloadRequest(user_id=user.id, project_id=project.id, reason=body.reason.strip(), days=body.days,
                          whole_project=body.whole_project)
    db.add(req)
    db.flush()
    for fid in file_ids:
        db.add(DownloadItem(request_id=req.id, file_id=fid, stage=stage))
    audit.log(db, user, "Download requested", project_id=project.id,
              detail=f"{len(file_ids)} files{' (whole project)' if body.whole_project else ''}, {body.days} days")
    notify.send(db, dl.approver_ids(db, project, stage, user.id), "request",
                f"{user.name} asks to download {len(file_ids)} {'file' if len(file_ids) == 1 else 'files'}",
                f"{project.name}: {body.reason.strip()[:200]}", "/downloads")
    notify.send(db, [user.id], "request", f"You asked to download {len(file_ids)} {'file' if len(file_ids) == 1 else 'files'} from {project.name}",
                f"It is waiting for the {dl.STAGE_LABEL[stage].lower()}. Each step will be reported here.", "/downloads")
    db.commit()
    return {"id": req.id, "files": len(file_ids), "already_covered": skipped, "first_step": stage}


def _row(r: DownloadRequest, items: list[DownloadItem], user: User | None = None) -> dict:
    return {"id": r.id, "user": {"id": r.user.id, "name": r.user.name, "department": r.user.department},
            "project": {"id": r.project_id, "name": r.project.name}, "reason": r.reason, "days": r.days,
            "whole_project": r.whole_project, "created_at": r.created_at,
            "items": [{"id": i.id, "file": {"id": i.file.id, "name": i.file.name, "size_bytes": i.file.size_bytes},
                       "stage": i.stage, "state": i.state, "expires_at": i.expires_at, "revoked": i.revoked_at is not None,
                       "trail": [{k: t[k] for k in ("stage", "name", "decision", "note", "at")} for t in i.trail]} for i in items]}


def _mine_sql(db: Session, user: User):
    """Items waiting at a step this person decides, in projects where they hold that role."""
    pm = select(ProjectAccess.project_id).where(ProjectAccess.user_id == user.id, ProjectAccess.level == "project_manager")
    mg = select(Project.id).join(GroupManager, GroupManager.group_id == Project.group_id).where(
        GroupManager.user_id == user.id) if user.system_role == "manager" else None
    parts = [and_(DownloadItem.stage == "project_manager", DownloadRequest.project_id.in_(pm))]
    if mg is not None:
        parts.append(and_(DownloadItem.stage == "manager", DownloadRequest.project_id.in_(mg)))
    if user.system_role == "admin":
        parts.append(DownloadItem.stage == "admin")
    return and_(DownloadItem.state == "pending", DownloadRequest.user_id != user.id,
                DownloadRequest.project_id.in_(perm.live_project_ids()), or_(*parts))


@router.get("/download-requests")
def list_requests(user: User = Depends(current_user), db: Session = Depends(get_db)):
    waiting = db.scalars(select(DownloadItem).join(DownloadItem.request).where(_mine_sql(db, user))
                         .order_by(DownloadRequest.created_at)).all()
    groups: dict[uuid.UUID, list[DownloadItem]] = {}
    for i in waiting:
        groups.setdefault(i.request_id, []).append(i)
    to_decide = []
    for rid, items in groups.items():
        r = items[0].request
        row = _row(r, items)
        row["stage"] = items[0].stage
        to_decide.append(row)
    mine = []
    for r in db.scalars(select(DownloadRequest).where(DownloadRequest.user_id == user.id)
                        .order_by(DownloadRequest.created_at.desc()).limit(50)):
        mine.append(_row(r, sorted(r.items, key=lambda i: i.file.name.lower())))
    grants = []
    if user.system_role == "admin":
        for i in db.scalars(select(DownloadItem).where(DownloadItem.state == "granted", DownloadItem.revoked_at.is_(None),
                                                      DownloadItem.expires_at > now()).order_by(DownloadItem.expires_at).limit(200)):
            grants.append({"id": i.id, "user": i.request.user.name, "project": i.request.project.name,
                           "file": i.file.name, "expires_at": i.expires_at})
    return {"to_decide": to_decide, "mine": mine, "grants": grants}


@router.get("/download-requests/count")
def waiting_count(user: User = Depends(current_user), db: Session = Depends(get_db)):
    n = db.scalars(select(DownloadItem.request_id).join(DownloadItem.request).where(_mine_sql(db, user)).distinct()).all()
    return {"waiting": len(n)}


@router.post("/download-requests/{request_id}/decide")
def decide(request_id: uuid.UUID, body: DecideIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    req = db.get(DownloadRequest, request_id)
    if req is None:
        raise perm.not_found()
    both = set(body.approve) & set(body.deny)
    if both:
        raise HTTPException(400, "A file cannot be both approved and refused")
    if not body.approve and not body.deny:
        raise HTTPException(400, "Choose at least one file")
    if body.days is not None and body.days not in dl.DAYS:
        raise HTTPException(400, "Choose 1, 7 or 30 days")
    items = {i.id: i for i in req.items}
    project, results, moved_to, granted, refused = req.project, [], {}, 0, 0
    for approve, ids in ((True, body.approve), (False, body.deny)):
        for iid in ids:
            item = items.get(iid)
            entry = {"id": iid, "file": item.file.name if item else "", "ok": False, "error": ""}
            results.append(entry)
            if item is None:
                entry["error"] = "This file is not part of this request"
            elif item.state != "pending":
                entry["error"] = "This file has already been decided"
            elif not dl.may_decide(db, user, project, item.stage, req.user_id):
                entry["error"] = "It is not waiting for you"
                audit.log(db, user, "Refused: decide download", project_id=project.id, file_id=item.file_id, detail=item.file.name)
            elif not approve:
                _trail(item, item.stage, user, "denied", body.note)
                item.state, refused = "denied", refused + 1
                entry["ok"] = True
            elif item.stage == "admin":
                days = min(req.days, body.days or req.days)
                _trail(item, "admin", user, "approved", body.note)
                item.state, item.granted_at, item.expires_at = "granted", now(), dl.expiry(days)
                granted, entry["ok"] = granted + 1, True
            else:
                _trail(item, item.stage, user, "approved", body.note)
                item.stage = dl.next_stage(db, project, item.stage, req.user_id)
                moved_to[item.stage] = moved_to.get(item.stage, 0) + 1
                entry["ok"] = True
    done = sum(1 for r in results if r["ok"])
    if done:
        audit.log(db, user, "Download request decided", project_id=project.id,
                  detail=f"{granted} granted, {sum(moved_to.values())} passed on, {refused} refused (request by {req.user.name})")
        summary = []
        if granted:
            summary.append(f"{granted} approved for download")
        if moved_to:
            summary.append(f"{sum(moved_to.values())} passed up for the next approval")
        if refused:
            summary.append(f"{refused} refused" + (f": {body.note}" if body.note else ""))
        notify.send(db, [req.user_id], "request", f"Your download request for {project.name}: " + ", ".join(summary),
                    "", "/downloads")
        for stage, n in moved_to.items():
            notify.send(db, dl.approver_ids(db, project, stage, req.user_id), "request",
                        f"{req.user.name} asks to download {n} {'file' if n == 1 else 'files'}",
                        f"{project.name}: approved by {user.name}", "/downloads")
    db.commit()
    return {"results": results, "done": done, "failed": len(results) - done}


@router.post("/download-requests/{request_id}/cancel")
def cancel(request_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    req = db.get(DownloadRequest, request_id)
    if req is None or req.user_id != user.id:
        raise perm.not_found()
    n = 0
    for i in req.items:
        if i.state == "pending":
            i.state, n = "cancelled", n + 1
    if n:
        audit.log(db, user, "Download request cancelled", project_id=req.project_id, detail=f"{n} files")
    db.commit()
    return {"cancelled": n}


@router.post("/download-grants/{item_id}/revoke")
def revoke(item_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.system_role != "admin":
        raise perm.forbidden("Only an administrator can withdraw a download permission")
    item = db.get(DownloadItem, item_id)
    if item is None or item.state != "granted" or item.revoked_at is not None:
        raise perm.not_found()
    item.revoked_at, item.revoked_by = now(), user.id
    audit.log(db, user, "Download permission withdrawn", project_id=item.request.project_id, file_id=item.file_id,
              detail=f"{item.file.name} for {item.request.user.name}")
    notify.send(db, [item.request.user_id], "request", f"Your permission to download “{item.file.name}” was withdrawn",
                "", "/downloads")
    db.commit()
    return {"ok": True}
