"""File explorer operations: rename, delete (to the trash), move and copy for files and folders, in bulk,
plus properties. Every item is checked on its own against the person's permissions, so a bulk request can
partly succeed; the answer says what happened to each item."""
import re
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit
from .. import downloads as dl
from .. import permissions as perm
from ..db import get_db
from ..extract import file_type_for
from ..models import DuplicateFinding, File, FileTag, FileVersion, Folder, Project, User, now
from ..processing import process_file
from ..security import current_user
from ..storage import get_storage
from . import files as files_router

router = APIRouter(prefix="/api", tags=["file explorer"])
MAX_ITEMS = 500
_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


class Item(BaseModel):
    kind: str = Field(pattern="^(file|folder)$")
    id: uuid.UUID


class Items(BaseModel):
    items: list[Item] = Field(min_length=1, max_length=MAX_ITEMS)


class Destination(Items):
    project_id: uuid.UUID
    folder_id: uuid.UUID | None = None
    on_conflict: str = Field("skip", pattern="^(skip|keep_both)$")


class RenameIn(BaseModel):
    kind: str = Field(pattern="^(file|folder)$")
    id: uuid.UUID
    name: str = Field(max_length=300)


class Refused(Exception):
    """One item could not be handled; the message is shown to the person."""


def clean_name(name: str, what: str = "name") -> str:
    name = name.strip()
    if not name:
        raise HTTPException(400, f"The {what} cannot be empty")
    if len(name) > 200:
        raise HTTPException(400, f"The {what} is too long (200 characters at most)")
    if _BAD.search(name):
        raise HTTPException(400, f'The {what} cannot contain any of these characters: \\ / : * ? " < > |')
    if name in (".", "..") or name.endswith("."):
        raise HTTPException(400, f"The {what} cannot end with a full stop")
    return name


def subtree(db: Session, root: uuid.UUID, live_only: bool = True) -> list[uuid.UUID]:
    """The folder and every folder inside it."""
    tree = select(Folder.id).where(Folder.id == root).cte("tree", recursive=True)
    child = select(Folder.id).join(tree, Folder.parent_id == tree.c.id)
    if live_only:
        child = child.where(Folder.deleted_at.is_(None))
    return list(db.scalars(select(tree.union_all(child).c.id)))


def path_of(db: Session, project: Project, folder_id: uuid.UUID | None) -> str:
    parts, seen = [], set()
    while folder_id and folder_id not in seen:
        seen.add(folder_id)
        f = db.get(Folder, folder_id)
        if f is None:
            break
        parts.append(f.name)
        folder_id = f.parent_id
    return " / ".join([project.name, *reversed(parts)])


def _live_folder(db: Session, project_id: uuid.UUID, folder_id: uuid.UUID | None) -> Folder | None:
    if folder_id is None:
        return None
    f = db.get(Folder, folder_id)
    if f is None or f.project_id != project_id or f.deleted_at is not None:
        raise HTTPException(400, "That folder is not available in this project")
    return f


def _name_taken(db: Session, project_id, folder_id, name: str, *, skip_file=None, skip_folder=None, kind="file") -> bool:
    here_f = File.folder_id == folder_id if folder_id else File.folder_id.is_(None)
    here_d = Folder.parent_id == folder_id if folder_id else Folder.parent_id.is_(None)
    q = select(File.id).where(File.project_id == project_id, func.lower(File.name) == name.lower(), here_f,
                              File.deleted_at.is_(None), File.status != "rejected")
    if skip_file:
        q = q.where(File.id != skip_file)
    if db.scalar(q.limit(1)) is not None:
        return True
    q = select(Folder.id).where(Folder.project_id == project_id, func.lower(Folder.name) == name.lower(), here_d,
                                Folder.deleted_at.is_(None))
    if skip_folder:
        q = q.where(Folder.id != skip_folder)
    return db.scalar(q.limit(1)) is not None


def _numbered(db: Session, project_id, folder_id, name: str, kind: str) -> str:
    stem, dot, ext = name.rpartition(".") if kind == "file" and "." in name else (name, "", "")
    for n in range(2, 500):
        candidate = f"{stem} ({n}){dot}{ext}"
        if not _name_taken(db, project_id, folder_id, candidate):
            return candidate
    raise Refused("Too many items with this name already exist here")


def _file(db: Session, user: User, file_id) -> File:
    f = db.get(File, file_id)
    if f is None or f.deleted_at is not None or perm.level(db, user, f.project) == perm.NONE:
        raise Refused("This file was not found")
    return f


def _folder(db: Session, user: User, folder_id) -> Folder:
    f = db.get(Folder, folder_id)
    if f is None or f.deleted_at is not None:
        raise Refused("This folder was not found")
    project = db.get(Project, f.project_id)
    if perm.level(db, user, project) == perm.NONE:
        raise Refused("This folder was not found")
    return f


def _may_manage_folder(db: Session, user: User, folder: Folder) -> bool:
    return perm.level(db, user, db.get(Project, folder.project_id)) >= perm.PROJECT_MANAGER


def _run(db: Session, user: User, body: Items, action) -> dict:
    """Runs `action(item)` for each item, each in its own savepoint, and reports one result per item."""
    results, ok = [], 0
    for it in body.items:
        entry = {"kind": it.kind, "id": it.id, "name": "", "ok": False, "error": ""}
        try:
            with db.begin_nested():
                entry["name"] = action(it, entry) or entry["name"]
            entry["ok"] = True
            ok += 1
        except Refused as e:
            entry["error"] = str(e)
        except HTTPException as e:
            entry["error"] = str(e.detail)
        results.append(entry)
    db.commit()
    return {"results": results, "done": ok, "failed": len(results) - ok}


# ---- rename ----

def rename_file(db: Session, user: User, f: File, new: str) -> None:
    new = clean_name(new, "file name")
    ext = f.name.rsplit(".", 1)[-1] if "." in f.name else ""
    kind = file_type_for(new)
    if kind is None and ext:
        new = f"{new}.{ext}"  # no extension typed: the original one stays
        kind = file_type_for(new)
    if kind != f.file_type:
        raise HTTPException(400, "The file extension cannot change to another kind of file")
    if new == f.name:
        return
    if _name_taken(db, f.project_id, f.folder_id, new, skip_file=f.id):
        raise HTTPException(409, f"“{new}” already exists in this folder")
    audit.log(db, user, "File renamed", project_id=f.project_id, file_id=f.id, detail=f"{f.name} → {new}")
    f.name, f.updated_at, f.updated_by = new, now(), user.id


def rename_folder(db: Session, user: User, folder: Folder, new: str) -> None:
    new = clean_name(new, "folder name")
    if new == folder.name:
        return
    if _name_taken(db, folder.project_id, folder.parent_id, new, skip_folder=folder.id):
        raise HTTPException(409, f"“{new}” already exists in this location")
    audit.log(db, user, "Folder renamed", project_id=folder.project_id, detail=f"{folder.name} → {new}")
    folder.name, folder.updated_at, folder.updated_by = new, now(), user.id


@router.post("/items/rename")
def rename(body: RenameIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        if body.kind == "file":
            f = _file(db, user, body.id)
            if not files_router._can_edit(db, user, f):
                raise perm.forbidden("You do not have permission to rename this file")
            rename_file(db, user, f, body.name)
            db.commit()
            return {"id": f.id, "name": f.name}
        folder = _folder(db, user, body.id)
        if not _may_manage_folder(db, user, folder):
            raise perm.forbidden("Only a project manager can rename folders")
        rename_folder(db, user, folder, body.name)
        db.commit()
        return {"id": folder.id, "name": folder.name}
    except Refused as e:
        raise HTTPException(404, str(e))


# ---- delete (to the trash) ----

def trash_folder_tree(db: Session, user: User, folder: Folder) -> int:
    """The folder, its folders and all their files go to the trash together; one restore brings them back."""
    batch, stamp = uuid.uuid4(), now()
    ids = subtree(db, folder.id)
    moved = db.execute(update(File).where(File.folder_id.in_(ids), File.deleted_at.is_(None)).values(
        deleted_at=stamp, deleted_by=user.id, trash_batch=batch)).rowcount
    db.execute(update(Folder).where(Folder.id.in_(ids)).values(deleted_at=stamp, deleted_by=user.id, trash_batch=batch))
    gone = select(File.id).where(File.trash_batch == batch)
    db.execute(update(DuplicateFinding).where(
        DuplicateFinding.status == "open",
        or_(DuplicateFinding.file_id.in_(gone), DuplicateFinding.other_file_id.in_(gone)),
    ).values(status="resolved", decided_by=user.id, decided_at=stamp))
    audit.log(db, user, "Folder moved to trash", project_id=folder.project_id,
              detail=f"{folder.name}: {len(ids)} folders, {moved} files")
    return moved


@router.post("/items/delete")
def delete_items(body: Items, user: User = Depends(current_user), db: Session = Depends(get_db)):
    def one(it: Item, entry: dict):
        if it.kind == "file":
            f = _file(db, user, it.id)
            entry["name"] = f.name
            if not files_router._can_edit(db, user, f):
                audit.log(db, user, "Refused: delete", project_id=f.project_id, file_id=f.id, detail=f.name)
                raise Refused("You do not have permission to delete this file")
            f.deleted_at, f.deleted_by, f.trash_batch = now(), user.id, None
            db.execute(update(DuplicateFinding).where(
                DuplicateFinding.status == "open",
                or_(DuplicateFinding.file_id == f.id, DuplicateFinding.other_file_id == f.id)
            ).values(status="resolved", decided_by=user.id, decided_at=now()))
            audit.log(db, user, "File moved to trash", project_id=f.project_id, file_id=f.id, detail=f.name)
            return
        folder = _folder(db, user, it.id)
        entry["name"] = folder.name
        if not _may_manage_folder(db, user, folder):
            raise Refused("Only a project manager can delete folders")
        trash_folder_tree(db, user, folder)
    return _run(db, user, body, one)


# ---- move ----

def _destination(db: Session, user: User, body: Destination) -> tuple[Project, Folder | None]:
    project = perm.get_project(db, user, body.project_id)
    if not perm.can_upload(db, user, project):
        raise perm.forbidden("You do not have permission to add items to this project")
    if project.archived:
        raise HTTPException(409, "This project is archived")
    return project, _live_folder(db, project.id, body.folder_id)


@router.post("/items/move")
def move_items(body: Destination, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project, dest = _destination(db, user, body)
    dest_id = dest.id if dest else None
    blocked = set()  # a folder cannot go into itself or into anything inside it

    def one(it: Item, entry: dict):
        if it.kind == "file":
            f = _file(db, user, it.id)
            entry["name"] = f.name
            if f.project_id != project.id:
                raise Refused("Items cannot be moved to another project. Copy the file there instead")
            if not files_router._can_edit(db, user, f):
                raise Refused("You do not have permission to move this file")
            if f.folder_id == dest_id:
                raise Refused("It is already in this folder")
            name = f.name
            if _name_taken(db, project.id, dest_id, name, skip_file=f.id):
                if body.on_conflict != "keep_both":
                    raise Refused(f"“{name}” already exists in the destination")
                name = _numbered(db, project.id, dest_id, name, "file")
            if name != f.name:
                audit.log(db, user, "File renamed", project_id=f.project_id, file_id=f.id, detail=f"{f.name} → {name}")
                f.name = name
            audit.log(db, user, "File moved", project_id=f.project_id, file_id=f.id, detail=name)
            f.folder_id, f.updated_at, f.updated_by = dest_id, now(), user.id
            return name
        folder = _folder(db, user, it.id)
        entry["name"] = folder.name
        if folder.project_id != project.id:
            raise Refused("Items cannot be moved to another project")
        if not _may_manage_folder(db, user, folder):
            raise Refused("Only a project manager can move folders")
        if folder.parent_id == dest_id:
            raise Refused("It is already in this folder")
        if dest_id is not None and dest_id in subtree(db, folder.id):
            raise Refused("A folder cannot be moved into itself or into a folder inside it")
        name = folder.name
        if _name_taken(db, project.id, dest_id, name, skip_folder=folder.id):
            if body.on_conflict != "keep_both":
                raise Refused(f"“{name}” already exists in the destination")
            name = _numbered(db, project.id, dest_id, name, "folder")
        audit.log(db, user, "Folder moved", project_id=folder.project_id, detail=f"{folder.name} → {path_of(db, project, dest_id)}")
        folder.name, folder.parent_id, folder.updated_at, folder.updated_by = name, dest_id, now(), user.id
        return name
    return _run(db, user, body, one)


# ---- copy ----

@router.post("/items/copy")
def copy_items(body: Destination, background: BackgroundTasks, user: User = Depends(current_user),
               db: Session = Depends(get_db)):
    project, dest = _destination(db, user, body)
    dest_id = dest.id if dest else None
    storage = get_storage()

    def one(it: Item, entry: dict):
        if it.kind != "file":
            entry["name"] = "Folder"
            raise Refused("Copying folders is not supported yet. Copy the files inside it")
        src = _file(db, user, it.id)
        entry["name"] = src.name
        if src.status != "ready":
            raise Refused("This file is not ready yet")
        if src.link is not None:
            raise Refused("A linked Google Sheet cannot be copied")
        same = db.scalar(select(File).where(File.project_id == project.id, File.checksum == src.checksum,
                                            File.deleted_at.is_(None), File.status != "rejected"))
        if same is not None:
            where = "this folder" if same.project_id == src.project_id else "the destination project"
            raise Refused(f"DataHub does not keep the same content twice in a project: it is already in {where} "
                          f"as “{same.name}”")
        name = src.name
        if _name_taken(db, project.id, dest_id, name):
            if body.on_conflict != "keep_both":
                raise Refused(f"“{name}” already exists in the destination")
            name = _numbered(db, project.id, dest_id, name, "file")
        new_id = uuid.uuid4()
        key = f"projects/{project.id}/{new_id}/v1"
        try:
            with storage.open(src.storage_key) as data:
                storage.put(key, data)
        except Exception:
            raise Refused("The stored file could not be read, so it cannot be copied")
        copy = File(id=new_id, project_id=project.id, folder_id=dest_id, name=name, file_type=src.file_type,
                    mime_type=src.mime_type, size_bytes=src.size_bytes, checksum=src.checksum, storage_key=key,
                    uploaded_by=user.id, updated_by=user.id)
        db.add(copy)
        try:
            db.flush()
        except IntegrityError:  # the same content arrived at the same moment
            storage.delete(key)
            raise Refused("The same content was just added to the destination")
        db.add(FileVersion(file_id=new_id, version_no=1, storage_key=key, size_bytes=src.size_bytes,
                           checksum=src.checksum, uploaded_by=user.id))
        copy.tags = list(src.tags)
        audit.log(db, user, "File copied", project_id=project.id, file_id=new_id,
                  detail=f"{src.name} from {src.project.name} → {path_of(db, project, dest_id)}")
        entry["new_id"] = new_id
        return name
    out = _run(db, user, body, one)
    for r in out["results"]:
        if r["ok"]:
            background.add_task(process_file, r.pop("new_id"), False, True)
    return out


# ---- properties ----

def _perms_for_file(db: Session, user: User, f: File) -> dict:
    edit = files_router._can_edit(db, user, f)
    return {"view": True, "download": f.status == "ready" and dl.can_download(db, user, f), "rename": edit, "move": edit, "delete": edit,
            "copy": f.status == "ready" and f.link is None}


@router.get("/files/{file_id}/properties")
def file_properties(file_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    f = files_router._get_file(db, user, file_id)
    return {"kind": "file", "name": f.name, "type": f.file_type, "size_bytes": f.size_bytes, "uploaded_at": f.uploaded_at,
            "updated_at": f.updated_at, "uploaded_by": f.uploader.name,
            "updated_by": (f.editor or f.uploader).name, "project": f.project.name,
            "location": path_of(db, f.project, f.folder_id), "version": f.current_version,
            "access": perm.role_label(db, user, f.project), "can": _perms_for_file(db, user, f)}


@router.get("/folders/{folder_id}/properties")
def folder_properties(folder_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    folder = db.get(Folder, folder_id)
    if folder is None or folder.deleted_at is not None:
        raise perm.not_found()
    project = perm.get_project(db, user, folder.project_id)
    ids = subtree(db, folder.id)
    n_files = db.scalar(select(func.count()).select_from(File).where(
        File.folder_id.in_(ids), File.deleted_at.is_(None), File.status == "ready")) or 0
    owner = db.get(User, folder.created_by) if folder.created_by else None
    editor = db.get(User, folder.updated_by) if folder.updated_by else None
    manage = _may_manage_folder(db, user, folder)
    return {"kind": "folder", "name": folder.name, "project": project.name,
            "location": path_of(db, project, folder.parent_id), "created_at": folder.created_at,
            "updated_at": folder.updated_at, "created_by": owner.name if owner else "",
            "updated_by": (editor or owner).name if (editor or owner) else "", "files": n_files, "folders": len(ids) - 1,
            "access": perm.role_label(db, user, project),
            "can": {"view": True, "rename": manage, "move": manage, "delete": manage, "copy": False}}


# ---- the trash: folders ----

def restore_folder_tree(db: Session, user: User, root: Folder) -> dict:
    if root.deleted_at is None:
        raise HTTPException(409, "This folder is not in the trash")
    parent = db.get(Folder, root.parent_id) if root.parent_id else None
    parent_id = parent.id if parent is not None and parent.deleted_at is None else None
    if _name_taken(db, root.project_id, parent_id, root.name):
        raise HTTPException(409, f"Something called “{root.name}” already exists where this folder was. Rename or move it first.")
    batch = root.trash_batch
    folders = list(db.scalars(select(Folder).where(Folder.trash_batch == batch)))
    for fo in folders:
        fo.deleted_at = fo.deleted_by = fo.trash_batch = None
    root.parent_id = parent_id
    kept = 0
    for f in db.scalars(select(File).where(File.trash_batch == batch)):
        same = db.scalar(select(File.id).where(File.project_id == f.project_id, File.checksum == f.checksum,
                                               File.id != f.id, File.deleted_at.is_(None), File.status != "rejected"))
        if same is not None:  # the same content is live again: this file stays in the trash
            f.folder_id, f.trash_batch = None, None
            kept += 1
            continue
        f.deleted_at = f.deleted_by = f.trash_batch = None
    audit.log(db, user, "Folder restored", project_id=root.project_id, detail=root.name)
    return {"restored_folders": len(folders), "files_left_in_trash": kept}


@router.post("/folders/{folder_id}/restore")
def restore_folder(folder_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    root = db.get(Folder, folder_id)
    if root is None:
        raise perm.not_found()
    perm.get_project(db, user, root.project_id)
    if not _may_manage_folder(db, user, root):
        raise perm.forbidden("Only a project manager can restore folders")
    out = restore_folder_tree(db, user, root)
    db.commit()
    return out


def purge_folder_tree(db: Session, user: User | None, root: Folder) -> None:
    for f in db.scalars(select(File).where(File.trash_batch == root.trash_batch)):
        files_router.purge(db, f, user)
    db.flush()
    audit.log(db, user, "Folder permanently deleted", project_id=root.project_id, detail=root.name)
    db.delete(root)  # folders inside go with it


@router.delete("/folders/{folder_id}/purge")
def purge_folder(folder_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    root = db.get(Folder, folder_id)
    if root is None:
        raise perm.not_found()
    perm.get_project(db, user, root.project_id)
    if user.system_role != "admin":
        raise perm.forbidden("Only an administrator can permanently delete folders")
    if root.deleted_at is None:
        raise HTTPException(409, "Move the folder to the trash first")
    purge_folder_tree(db, user, root)
    db.commit()
    return {"ok": True}
