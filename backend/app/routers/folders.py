import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from .. import permissions as perm
from ..db import get_db
from ..models import File, Folder, Project, User, now
from ..schemas import FolderIn, FolderRename
from ..security import current_user
from . import explorer

router = APIRouter(prefix="/api", tags=["folders"])


def _name_free(db: Session, project_id, parent_id, name: str, skip=None) -> None:
    q = select(Folder).where(Folder.project_id == project_id, func.lower(Folder.name) == name.lower(),
                             Folder.deleted_at.is_(None), Folder.parent_id == parent_id if parent_id else Folder.parent_id.is_(None))
    hit = db.scalar(q)
    if hit is not None and hit.id != skip:
        raise HTTPException(409, "A folder with this name already exists here")


@router.get("/projects/{project_id}/folders")
def list_folders(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    counts = dict(db.execute(select(File.folder_id, func.count()).where(
        File.project_id == project.id, File.deleted_at.is_(None), File.status == "ready",
        File.folder_id.is_not(None)).group_by(File.folder_id)).all())
    manage = perm.level(db, user, project) >= perm.PROJECT_MANAGER
    folders = db.scalars(select(Folder).where(Folder.project_id == project.id, Folder.deleted_at.is_(None))
                         .order_by(func.lower(Folder.name)))
    names = dict(db.execute(select(User.id, User.name).where(User.id.in_(
        select(Folder.updated_by).where(Folder.project_id == project.id).union(
            select(Folder.created_by).where(Folder.project_id == project.id))))).all())
    return [{"id": f.id, "name": f.name, "parent_id": f.parent_id, "file_count": counts.get(f.id, 0),
             "created_at": f.created_at, "updated_at": f.updated_at,
             "updated_by": names.get(f.updated_by) or names.get(f.created_by) or "", "can_manage": manage}
            for f in folders]


@router.post("/projects/{project_id}/folders", status_code=201)
def create_folder(project_id: uuid.UUID, body: FolderIn, user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    if not perm.can_upload(db, user, project):
        raise perm.forbidden("You have view-only access to this project")
    if body.parent_id is not None:
        parent = db.get(Folder, body.parent_id)
        if parent is None or parent.project_id != project.id or parent.deleted_at is not None:
            raise HTTPException(400, "That folder is not in this project")
    name = explorer.clean_name(body.name, "folder name")
    _name_free(db, project.id, body.parent_id, name)
    if explorer._name_taken(db, project.id, body.parent_id, name):
        raise HTTPException(409, f"A file called “{name}” already exists here")
    folder = Folder(project_id=project.id, parent_id=body.parent_id, name=name, created_by=user.id, updated_by=user.id)
    db.add(folder)
    audit.log(db, user, "Folder created", project_id=project.id, detail=name)
    db.commit()
    return {"id": folder.id, "name": folder.name, "parent_id": folder.parent_id, "file_count": 0,
            "created_at": folder.created_at, "updated_at": folder.updated_at, "updated_by": user.name,
            "can_manage": perm.level(db, user, project) >= perm.PROJECT_MANAGER}


def _folder(db: Session, user: User, folder_id: uuid.UUID) -> Folder:
    folder = db.get(Folder, folder_id)
    if folder is None or folder.deleted_at is not None:
        raise perm.not_found()
    perm.get_project(db, user, folder.project_id, perm.PROJECT_MANAGER)
    return folder


@router.patch("/folders/{folder_id}")
def rename_folder(folder_id: uuid.UUID, body: FolderRename, user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    folder = _folder(db, user, folder_id)
    explorer.rename_folder(db, user, folder, body.name)
    db.commit()
    return {"ok": True}


@router.delete("/folders/{folder_id}")
def delete_folder(folder_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Moves the folder, the folders inside it and all their files to the trash. One restore brings them back."""
    folder = _folder(db, user, folder_id)
    explorer.trash_folder_tree(db, user, folder)
    db.commit()
    return {"ok": True}
