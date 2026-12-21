"""Administrator-only: users and project groups."""
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit, mailer, sample_data
from ..config import get_settings
from ..db import get_db
from ..models import GroupManager, Project, ProjectAccess, ProjectGroup, User, now
from ..schemas import GroupIn, UserCreate, UserUpdate
from ..security import new_token, require_admin

router = APIRouter(prefix="/api/admin", tags=["admin"])


def _issue_link(db: Session, user: User) -> dict:
    s = get_settings()
    token, token_hash = new_token()
    user.verify_token_hash = token_hash
    user.verify_expires = now() + timedelta(hours=s.verify_link_hours)
    link = f"{s.site_url}/verify?token={token}"
    sent = mailer.send_verification(user.email, link)
    # Test mode without email: the admin passes the link on by hand.
    return {"email_sent": sent, "verify_link": link if (not sent and s.test_mode) else None}


def _set_groups(db: Session, user: User, group_ids: list[uuid.UUID]) -> None:
    db.execute(delete(GroupManager).where(GroupManager.user_id == user.id))
    if user.system_role != "manager":
        return
    for gid in set(group_ids):
        if db.get(ProjectGroup, gid) is None:
            raise HTTPException(400, "Unknown project group")
        db.add(GroupManager(user_id=user.id, group_id=gid))


def _user_row(db: Session, u: User) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "department": u.department,
            "system_role": u.system_role, "is_active": u.is_active,
            "verified": u.password_hash is not None, "created_at": u.created_at,
            "group_ids": list(db.scalars(select(GroupManager.group_id).where(GroupManager.user_id == u.id))),
            "project_count": db.scalar(select(func.count()).select_from(ProjectAccess).where(
                ProjectAccess.user_id == u.id))}


@router.get("/users")
def list_users(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    return [_user_row(db, u) for u in db.scalars(select(User).order_by(User.name))]


@router.post("/users", status_code=201)
def create_user(body: UserCreate, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    if db.scalar(select(User).where(User.email == body.email.lower())):
        raise HTTPException(409, "A user with this email already exists")
    user = User(email=body.email.lower(), name=body.name.strip(), department=body.department.strip(),
                system_role=body.system_role)
    db.add(user)
    db.flush()
    _set_groups(db, user, body.group_ids)
    link = _issue_link(db, user)
    audit.log(db, admin, "User created", detail=f"{user.email} ({user.system_role})")
    db.commit()
    return {**_user_row(db, user), **link}


@router.post("/users/{user_id}/verify-link")
def resend_link(user_id: uuid.UUID, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Also serves as a password reset: the person sets a new password through the link."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "Not found")
    link = _issue_link(db, user)
    audit.log(db, admin, "Verification link issued", detail=user.email)
    db.commit()
    return link


@router.patch("/users/{user_id}")
def update_user(user_id: uuid.UUID, body: UserUpdate, admin: User = Depends(require_admin),
                db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "Not found")
    if user.id == admin.id and (body.system_role not in (None, "admin") or body.is_active is False):
        raise HTTPException(403, "You cannot change your own role or deactivate yourself")
    changes = []
    if body.name is not None:
        user.name = body.name.strip()
    if body.department is not None:
        user.department = body.department.strip()
    if body.system_role is not None and body.system_role != user.system_role:
        changes.append(f"role {user.system_role} → {body.system_role}")
        user.system_role = body.system_role
    if body.is_active is not None and body.is_active != user.is_active:
        changes.append("reactivated" if body.is_active else "deactivated")
        user.is_active = body.is_active
        user.deactivated_at = None if body.is_active else now()
    if body.group_ids is not None or body.system_role is not None:
        current = list(db.scalars(select(GroupManager.group_id).where(GroupManager.user_id == user.id)))
        _set_groups(db, user, body.group_ids if body.group_ids is not None else current)
        if body.group_ids is not None:
            changes.append("groups updated")
    audit.log(db, admin, "User updated", detail=f"{user.email}: {', '.join(changes) or 'details'}")
    db.commit()
    return _user_row(db, user)


@router.get("/groups")
def list_groups(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    out = []
    for g in db.scalars(select(ProjectGroup).order_by(ProjectGroup.name)):
        managers = db.execute(select(User.id, User.name).join(GroupManager, GroupManager.user_id == User.id)
                              .where(GroupManager.group_id == g.id).order_by(User.name)).all()
        out.append({"id": g.id, "name": g.name,
                    "managers": [{"id": m.id, "name": m.name} for m in managers],
                    "project_count": db.scalar(select(func.count()).select_from(Project).where(
                        Project.group_id == g.id))})
    return out


@router.post("/groups", status_code=201)
def create_group(body: GroupIn, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    group = ProjectGroup(name=body.name.strip())
    db.add(group)
    audit.log(db, admin, "Project group created", detail=group.name)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "A group with this name already exists")
    return {"id": group.id, "name": group.name, "managers": [], "project_count": 0}


@router.post("/sample-data", status_code=201)
def load_sample_data(reset: bool = False, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Test setup only: fills the hub with made-up people, projects and files.
    With reset, the sample projects are removed first and loaded fresh; nothing else is touched."""
    if not get_settings().test_mode:
        raise HTTPException(403, "Sample data can only be loaded on the test setup")
    return sample_data.load(db, admin, reset=reset)


@router.delete("/sample-data")
def delete_sample_data(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Test setup only: removes the sample projects, files and people, and nothing else."""
    if not get_settings().test_mode:
        raise HTTPException(403, "Sample data can only be deleted on the test setup")
    result = sample_data.delete_all(db, admin)
    audit.log(db, admin, "Sample data deleted")
    db.commit()
    return result
