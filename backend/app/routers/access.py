"""Who can see which project: grants, revokes and access requests."""
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit, mailer, notify
from .. import permissions as perm
from ..config import get_settings
from ..db import get_db
from ..models import AccessRequest, GroupManager, Project, ProjectAccess, User, now
from ..schemas import AccessRequestIn, GrantIn
from ..security import current_user

router = APIRouter(prefix="/api", tags=["access"])
WORDS = {"view": "View", "upload": "Upload", "project_manager": "Project manager"}


def _refuse(db: Session, actor: User, project: Project, what: str, exc: HTTPException):
    """Refused attempts are recorded too."""
    db.rollback()
    audit.log(db, actor, "Refused: " + what, project_id=project.id, detail=str(exc.detail))
    db.commit()
    raise exc


def _email(db: Session, background: BackgroundTasks, user_ids, subject: str, lines: str, path: str) -> None:
    """Emails the people just told inside DataHub, after the reply has gone. People who switched
    "Access updates" off were not told, so they get no email either."""
    to = list(db.scalars(select(User.email).where(User.id.in_(user_ids), User.is_active)))
    text = (f"{lines}\n\nOpen DataHub:\n{get_settings().site_url}{path}\n\n"
            "You can stop these emails in DataHub under Settings, Notifications (Access updates).\n")
    background.add_task(mailer.send, to, "DataHub: " + subject, text)


@router.get("/projects/{project_id}/access")
def list_access(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id, perm.PROJECT_MANAGER)
    my_level = perm.level(db, user, project)
    members = []
    rows = db.execute(select(ProjectAccess, User).join(User, User.id == ProjectAccess.user_id)
                      .where(ProjectAccess.project_id == project.id).order_by(User.name)).all()
    for grant, member in rows:
        granter = db.get(User, grant.granted_by)
        editable = True
        try:
            perm.check_can_change_grant(db, user, member, project, grant, None)
        except HTTPException:
            editable = False
        members.append({"user": {"id": member.id, "name": member.name, "email": member.email,
                                 "department": member.department, "is_active": member.is_active},
                        "level": grant.level, "granted_by": granter.name if granter else "",
                        "granted_at": grant.granted_at, "editable": editable})
    managers = db.execute(select(User.id, User.name, User.email).join(GroupManager, GroupManager.user_id == User.id)
                          .where(GroupManager.group_id == project.group_id, User.system_role == "manager",
                                 User.is_active).order_by(User.name)).all()
    return {"project": {"id": project.id, "name": project.name}, "my_level": my_level,
            "grantable_levels": perm.allowed_grant_levels(my_level),
            "managers": [{"id": m.id, "name": m.name, "email": m.email} for m in managers],
            "members": members}


@router.get("/projects/{project_id}/candidates")
def candidates(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """People who could be given access (active, verified, no grant yet, below the actor)."""
    project = perm.get_project(db, user, project_id, perm.PROJECT_MANAGER)
    my_level = perm.level(db, user, project)
    have = select(ProjectAccess.user_id).where(ProjectAccess.project_id == project.id)
    people = db.scalars(select(User).where(User.is_active, User.id.not_in(have), User.id != user.id)
                        .order_by(User.name))
    return [{"id": p.id, "name": p.name, "email": p.email, "department": p.department}
            for p in people if perm.level(db, p, project) < my_level]


@router.put("/projects/{project_id}/access/{user_id}")
def set_access(project_id: uuid.UUID, user_id: uuid.UUID, body: GrantIn,
               user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id, perm.PROJECT_MANAGER)
    target = db.get(User, user_id)
    if target is None or not target.is_active:
        raise HTTPException(404, "Not found")
    existing = perm.grant_of(db, target.id, project.id)
    try:
        perm.check_can_change_grant(db, user, target, project, existing, body.level)
    except HTTPException as exc:
        _refuse(db, user, project, "access change", exc)
    if body.level == "project_manager":
        # One project manager per project: the previous one drops to Upload.
        for other in db.scalars(select(ProjectAccess).where(ProjectAccess.project_id == project.id,
                                                            ProjectAccess.level == "project_manager",
                                                            ProjectAccess.user_id != target.id)):
            other.level, other.granted_by, other.granted_at = "upload", user.id, now()
            audit.log(db, user, "Project manager replaced", project_id=project.id,
                      detail=f"{db.get(User, other.user_id).email} moved to upload")
            notify.send(db, [other.user_id], "access", f"You are no longer project manager of {project.name}",
                        f"{user.name} named a new project manager. You keep Upload access.", f"/projects/{project.id}")
    if existing is None:
        db.add(ProjectAccess(user_id=target.id, project_id=project.id, level=body.level, granted_by=user.id))
        audit.log(db, user, "Access granted", project_id=project.id, detail=f"{target.email}: {body.level}")
        notify.send(db, [target.id], "access", f"You now have {WORDS[body.level]} access to {project.name}",
                    f"Given by {user.name}.", f"/projects/{project.id}")
    else:
        old = existing.level
        existing.level, existing.granted_by, existing.granted_at = body.level, user.id, now()
        audit.log(db, user, "Access changed", project_id=project.id, detail=f"{target.email}: {old} → {body.level}")
        if old != body.level:
            notify.send(db, [target.id], "access", f"Your access to {project.name} is now {WORDS[body.level]}",
                        f"Changed by {user.name} (it was {WORDS[old]}).", f"/projects/{project.id}")
    db.commit()
    return {"ok": True}


@router.delete("/projects/{project_id}/access/{user_id}")
def revoke_access(project_id: uuid.UUID, user_id: uuid.UUID, user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id, perm.PROJECT_MANAGER)
    target = db.get(User, user_id)
    existing = perm.grant_of(db, user_id, project.id) if target else None
    if target is None or existing is None:
        raise HTTPException(404, "Not found")
    try:
        perm.check_can_change_grant(db, user, target, project, existing, None)
    except HTTPException as exc:
        _refuse(db, user, project, "access revoke", exc)
    db.delete(existing)
    audit.log(db, user, "Access revoked", project_id=project.id, detail=target.email)
    notify.send(db, [target.id], "access", f"Your access to {project.name} was removed", f"Removed by {user.name}.", "/")
    db.commit()
    return {"ok": True}


# ---- access requests ----

@router.post("/access-requests", status_code=201)
def request_access(body: AccessRequestIn, background: BackgroundTasks, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = db.get(Project, body.project_id)
    if project is None or project.archived or project.deleted_at is not None:
        raise HTTPException(404, "Not found")
    if perm.level(db, user, project) > perm.NONE:
        raise HTTPException(409, "You already have access to this project")
    if db.scalar(select(AccessRequest).where(AccessRequest.user_id == user.id, AccessRequest.project_id == project.id,
                                             AccessRequest.status == "pending")):
        raise HTTPException(409, "You already have a pending request for this project")
    req = AccessRequest(user_id=user.id, project_id=project.id, level=body.level, reason=body.reason.strip())
    db.add(req)
    audit.log(db, user, "Access requested", project_id=project.id, detail=body.level)
    # the people who decide it, plus every administrator (who can decide anything), and a receipt for the sender
    admins = list(db.scalars(select(User.id).where(User.system_role == "admin", User.is_active)))
    asks = f"{user.name} asks for {WORDS[body.level]} access to {project.name}"
    told = notify.send(db, [*notify.deciders(db, project), *admins], "request", asks,
                (f"Reason: {body.reason.strip()} " if body.reason.strip() else "") + "Approve or decline it on the Access page.", f"/access?project={project.id}", skip=user.id)
    notify.send(db, [user.id], "request", f"You asked for {WORDS[body.level]} access to {project.name}",
                "It is waiting for a project manager or manager to decide. You will be told the answer here.", "/")
    try:
        db.commit()
    except IntegrityError:  # two clicks at once
        raise HTTPException(409, "You already have a pending request for this project")
    # the reason stays inside DataHub: only who, what and which project leave by email
    _email(db, background, told, asks, asks + ". Approve or decline it on the Access page.", f"/access?project={project.id}")
    return {"id": req.id}


@router.get("/access-requests")
def list_requests(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Pending requests the user can decide, plus the user's own requests."""
    def row(r: AccessRequest, p: Project, u: User):
        return {"id": r.id, "project": {"id": p.id, "name": p.name}, "level": r.level, "status": r.status,
                "reason": r.reason, "decided_at": r.decided_at,
                "created_at": r.created_at,
                "user": {"id": u.id, "name": u.name, "email": u.email, "department": u.department}}
    base = select(AccessRequest, Project, User).join(Project, Project.id == AccessRequest.project_id).join(
        User, User.id == AccessRequest.user_id).where(Project.deleted_at.is_(None)).order_by(AccessRequest.created_at.desc())
    to_decide = db.execute(base.where(AccessRequest.status == "pending",
                                      AccessRequest.project_id.in_(perm.managed_project_ids(db, user)),
                                      AccessRequest.user_id != user.id)).all()
    mine = db.execute(base.where(AccessRequest.user_id == user.id).limit(50)).all()
    return {"to_decide": [row(*r) for r in to_decide], "mine": [row(*r) for r in mine]}


@router.post("/access-requests/{request_id}/{decision}")
def decide_request(request_id: uuid.UUID, decision: str, background: BackgroundTasks, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    if decision not in ("approve", "decline"):
        raise HTTPException(404, "Not found")
    req = db.get(AccessRequest, request_id)
    if req is None:
        raise HTTPException(404, "Not found")
    project = perm.get_project(db, user, req.project_id, perm.PROJECT_MANAGER)
    if req.status != "pending":
        raise HTTPException(409, "This request has already been decided")
    target = db.get(User, req.user_id)
    if decision == "approve":
        existing = perm.grant_of(db, target.id, project.id)
        try:
            perm.check_can_change_grant(db, user, target, project, existing, req.level)
        except HTTPException as exc:
            _refuse(db, user, project, "request approval", exc)
        if existing is None and perm.level(db, target, project) == perm.NONE:
            db.add(ProjectAccess(user_id=target.id, project_id=project.id, level=req.level, granted_by=user.id))
        req.status = "approved"
        audit.log(db, user, "Access request approved", project_id=project.id, detail=f"{target.email}: {req.level}")
        answer, detail = f"Your request for {project.name} was approved", f"You now have {WORDS[req.level]} access. Approved by {user.name}."
        path = f"/projects/{project.id}"
    else:
        if target.id == user.id:
            raise perm.forbidden("You cannot decide your own request")
        req.status = "declined"
        audit.log(db, user, "Access request declined", project_id=project.id, detail=target.email)
        answer, detail, path = f"Your request for {project.name} was declined", "", "/"
    told = notify.send(db, [target.id], "request", answer, detail, path)
    req.decided_by, req.decided_at = user.id, now()
    db.commit()
    _email(db, background, told, answer, f"{answer}. {detail}".strip(), path)
    return {"ok": True}
