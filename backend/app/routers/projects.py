import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit
from .. import permissions as perm
from ..db import get_db
from ..models import AccessRequest, File, GroupManager, Project, ProjectAccess, ProjectGroup, ProjectPin, User, now
from ..config import get_settings
from ..schemas import ProjectCreate, ProjectDelete, ProjectUpdate
from ..security import current_user, require_admin

router = APIRouter(prefix="/api/projects", tags=["projects"])


def project_out(db: Session, user: User, p: Project) -> dict:
    lv = perm.level(db, user, p)
    count, size = db.execute(select(func.count(), func.coalesce(func.sum(File.size_bytes), 0)).where(
        File.project_id == p.id, File.deleted_at.is_(None), File.status == "ready")).one()
    return {"id": p.id, "name": p.name, "description": p.description, "archived": p.archived,
            "group": {"id": p.group_id, "name": p.group.name}, "created_at": p.created_at,
            "my_level": lv, "my_role": perm.role_label(db, user, p), "can_upload": perm.can_upload(db, user, p),
            "file_count": count, "total_bytes": int(size),
            "member_count": db.scalar(select(func.count()).select_from(ProjectAccess).where(
                ProjectAccess.project_id == p.id))}


@router.get("")
def list_projects(user: User = Depends(current_user), db: Session = Depends(get_db)):
    projects = db.scalars(select(Project).where(Project.id.in_(perm.visible_project_ids(db, user)))
                          .order_by(Project.archived, Project.name))
    pinned = set(db.scalars(select(ProjectPin.project_id).where(ProjectPin.user_id == user.id)))
    out = [{**project_out(db, user, p), "pinned": p.id in pinned} for p in projects]
    return sorted(out, key=lambda p: not p["pinned"])  # stable: the pinned ones first, the order otherwise unchanged


@router.get("/deleted")
def deleted_projects(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    days = get_settings().trash_days
    out = []
    for p in db.scalars(select(Project).where(Project.deleted_at.is_not(None)).order_by(Project.deleted_at.desc())):
        who = db.get(User, p.deleted_by) if p.deleted_by else None
        out.append({"id": p.id, "name": p.name, "group": p.group.name, "deleted_at": p.deleted_at,
                    "deleted_by": who.name if who else "", "purge_after": p.deleted_at + timedelta(days=days),
                    "files": db.scalar(select(func.count()).select_from(File).where(
                        File.project_id == p.id, File.deleted_at.is_(None)))})
    return out


@router.post("/{project_id}/restore")
def restore_project(project_id: uuid.UUID, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    project = db.get(Project, project_id)
    if project is None or project.deleted_at is None:
        raise perm.not_found()
    project.deleted_at = project.deleted_by = None
    try:
        db.flush()
        audit.log(db, admin, "Project restored", project_id=project.id, detail=project.name)
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "Another project in this group now has that name. Rename it first, then restore")
    return project_out(db, admin, project)


@router.delete("/{project_id}")
def delete_project(project_id: uuid.UUID, body: ProjectDelete, admin: User = Depends(require_admin),
                   db: Session = Depends(get_db)):
    """Moves a project to the trash. Its name must be typed, so that it cannot happen by a slip."""
    project = perm.get_project(db, admin, project_id)
    if body.confirm.strip() != project.name:
        raise HTTPException(422, "Type the project's name exactly to delete it")
    project.deleted_at, project.deleted_by = now(), admin.id
    audit.log(db, admin, "Project deleted", project_id=project.id, detail=project.name)
    db.commit()
    return {"ok": True}


@router.put("/{project_id}/pin")
def pin_project(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    if db.get(ProjectPin, (user.id, project.id)) is None:
        db.add(ProjectPin(user_id=user.id, project_id=project.id))
        db.commit()
    return {"ok": True}


@router.delete("/{project_id}/pin")
def unpin_project(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    pin = db.get(ProjectPin, (user.id, project_id))
    if pin is not None:
        db.delete(pin)
        db.commit()
    return {"ok": True}


@router.get("/groups")
def my_groups(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Groups the user may create projects in (all for admin, own for managers)."""
    q = select(ProjectGroup).order_by(ProjectGroup.name)
    if user.system_role == "manager":
        q = q.join(GroupManager, GroupManager.group_id == ProjectGroup.id).where(GroupManager.user_id == user.id)
    elif user.system_role != "admin":
        return []
    return [{"id": g.id, "name": g.name} for g in db.scalars(q)]


@router.get("/requestable")
def requestable(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Names only, of active projects the user cannot see, so they can ask for access."""
    pending = select(AccessRequest.project_id).where(AccessRequest.user_id == user.id,
                                                     AccessRequest.status == "pending")
    rows = db.execute(select(Project.id, Project.name).where(
        Project.archived.is_(False), Project.deleted_at.is_(None), Project.id.not_in(perm.visible_project_ids(db, user))).order_by(Project.name))
    pending_ids = set(db.scalars(pending))
    return [{"id": r.id, "name": r.name, "pending": r.id in pending_ids} for r in rows]


@router.post("", status_code=201)
def create_project(body: ProjectCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    group = db.get(ProjectGroup, body.group_id)
    allowed = user.system_role == "admin" or (group is not None and perm.manages_group(db, user, group.id))
    if not allowed:
        raise perm.forbidden("Only administrators and managers of the group can create projects")
    if group is None:
        raise HTTPException(400, "Unknown project group")
    project = Project(name=body.name.strip(), description=body.description.strip(), group_id=group.id,
                      created_by=user.id)
    db.add(project)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, "A project with this name already exists in the group")
    audit.log(db, user, "Project created", project_id=project.id, detail=project.name)
    db.commit()
    return project_out(db, user, project)


@router.get("/{project_id}")
def get_project(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return project_out(db, user, perm.get_project(db, user, project_id))


@router.patch("/{project_id}")
def update_project(project_id: uuid.UUID, body: ProjectUpdate, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id, perm.MANAGER)
    if body.name is not None:
        project.name = body.name.strip()
    if body.description is not None:
        project.description = body.description.strip()
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, "A project with this name already exists in the group")
    if body.name is not None or body.description is not None:
        audit.log(db, user, "Project details changed", project_id=project.id, detail=project.name)
    if body.archived is not None and body.archived != project.archived:
        project.archived = body.archived
        audit.log(db, user, "Project archived" if body.archived else "Project reopened", project_id=project.id,
                  detail=project.name)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "A project with this name already exists in the group")
    return project_out(db, user, project)
