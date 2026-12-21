"""Privacy: the notice, my data, and requests about it."""
import json
import secrets
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit, notify, privacy
from ..config import get_settings
from ..db import get_db
from ..models import ConsentRecord, DataRequest, User, now
from ..security import current_user, require_admin

router = APIRouter(prefix="/api/privacy", tags=["privacy"])


class RequestIn(BaseModel):
    kind: str = Field(pattern="^(erasure|grievance)$")
    subject: str = Field(default="", max_length=200)
    body: str = Field(default="", max_length=2000)


class ResolveIn(BaseModel):
    status: str = Field(pattern="^(resolved|declined)$")
    note: str = Field(default="", max_length=1000)


def _row(r: DataRequest, with_user=False) -> dict:
    out = {"id": r.id, "ref": r.ref, "kind": r.kind, "subject": r.subject, "body": r.body, "status": r.status,
           "created_at": r.created_at, "due_at": r.due_at, "resolved_at": r.resolved_at, "resolution": r.resolution,
           "overdue": r.status == "open" and r.due_at < now()}
    if with_user:
        out["user"] = {"id": r.user.id, "name": r.user.name, "email": r.user.email, "erased": r.user.erased_at is not None}
    return out


@router.get("/notice")
def notice(user: User = Depends(current_user), db: Session = Depends(get_db)):
    admins = [{"name": n, "email": e} for n, e in db.execute(
        select(User.name, User.email).where(User.system_role == "admin", User.is_active).order_by(User.name))]
    history = db.scalars(select(ConsentRecord).where(ConsentRecord.user_id == user.id).order_by(ConsentRecord.at.desc()))
    return {"version": privacy.NOTICE_VERSION, "sections": [{"title": t, "text": x} for t, x in privacy.NOTICE],
            "grievance_email": privacy.contact_email(), "admins": admins, "response_days": get_settings().privacy_response_days,
            "accepted_version": user.notice_version, "accepted_at": user.notice_at,
            "history": [{"action": c.action, "version": c.version, "at": c.at} for c in history]}


@router.post("/notice/accept")
def accept(user: User = Depends(current_user), db: Session = Depends(get_db)):
    privacy.accept_notice(db, user)
    db.commit()
    return {"ok": True}


@router.get("/my-data")
def my_data(user: User = Depends(current_user), db: Session = Depends(get_db)):
    data = privacy.export(db, user)
    audit.log(db, user, "Personal data downloaded")
    db.commit()
    return Response(json.dumps(data, indent=2, ensure_ascii=False), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="my-datahub-data.json"'})


@router.get("/requests")
def my_requests(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return [_row(r) for r in db.scalars(select(DataRequest).where(DataRequest.user_id == user.id)
                                        .order_by(DataRequest.created_at.desc()))]


@router.post("/requests", status_code=201)
def create_request(body: RequestIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if body.kind == "grievance" and (len(body.subject.strip()) < 3 or len(body.body.strip()) < 10):
        raise HTTPException(422, "Please give a short title and describe the problem")
    if body.kind == "erasure":
        if db.scalar(select(DataRequest).where(DataRequest.user_id == user.id, DataRequest.kind == "erasure",
                                               DataRequest.status == "open")):
            raise HTTPException(409, "You already have an open deletion request")
        body.subject = "Delete my account and data"
        db.add(ConsentRecord(user_id=user.id, action="withdrawn", version=privacy.NOTICE_VERSION))
    ref = "PR-" + secrets.token_hex(3).upper()
    req = DataRequest(ref=ref, user_id=user.id, kind=body.kind, subject=body.subject.strip(), body=body.body.strip(),
                      due_at=now() + timedelta(days=get_settings().privacy_response_days))
    db.add(req)
    audit.log(db, user, "Privacy request made", detail=f"{ref}: {body.kind}")
    admins = list(db.scalars(select(User.id).where(User.system_role == "admin", User.is_active)))
    notify.send(db, admins, "privacy", f"Privacy request {ref}: {'deletion' if body.kind == 'erasure' else 'grievance'}",
                f"From {user.name}. Answer by {req.due_at:%d %b %Y}.", "/privacy", skip=user.id)
    db.commit()
    return _row(req)


# ---- administrators ----

@router.get("/admin/requests")
def all_requests(status: str = "", admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    q = select(DataRequest).order_by(DataRequest.status.desc(), DataRequest.due_at)
    if status:
        q = q.where(DataRequest.status == status)
    s = get_settings()
    return {"items": [_row(r, True) for r in db.scalars(q)],
            "policy": {"response_days": s.privacy_response_days,
                       "read_notifications_days": s.retention_read_notifications_days,
                       "notifications_days": s.retention_notifications_days,
                       "deactivated_days": s.retention_deactivated_days}}


@router.post("/admin/requests/{request_id}/resolve")
def resolve(request_id: uuid.UUID, body: ResolveIn, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    req = db.get(DataRequest, request_id)
    if req is None:
        raise HTTPException(404, "Not found")
    if req.status != "open":
        raise HTTPException(409, "This request has already been answered")
    if body.status == "declined" and not body.note.strip():
        raise HTTPException(422, "Say why the request is declined")
    req.status, req.resolution = body.status, body.note.strip()
    req.resolved_at, req.resolved_by = now(), admin.id
    audit.log(db, admin, "Privacy request answered", detail=f"{req.ref}: {body.status}")
    if req.user.erased_at is None:
        notify.send(db, [req.user_id], "privacy", f"Your request {req.ref} was {body.status}", body.note.strip()[:400], "/settings/privacy")
    db.commit()
    return _row(req, True)


@router.post("/admin/erase/{user_id}")
def erase_user(user_id: uuid.UUID, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Removes a person's details from the system. The files they uploaded stay, under a neutral name."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "Not found")
    if user.id == admin.id:
        raise HTTPException(403, "You cannot erase your own account")
    if user.erased_at is not None:
        raise HTTPException(409, "This account has already been erased")
    if user.system_role == "admin" and db.scalar(select(func.count()).select_from(User).where(
            User.system_role == "admin", User.is_active, User.id != user.id)) == 0:
        raise HTTPException(409, "This is the last active administrator")
    privacy.erase(db, user, admin)
    for r in db.scalars(select(DataRequest).where(DataRequest.user_id == user.id, DataRequest.kind == "erasure",
                                                  DataRequest.status == "open")):
        r.status, r.resolved_at, r.resolved_by, r.resolution = "resolved", now(), admin.id, "Account and personal data erased."
    db.commit()
    return {"ok": True}
