"""Files: upload, list/search/filter/sort, detail, download, versions, trash."""
import hashlib
import os
import tempfile
import uuid
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit, preview as preview_mod
from .. import permissions as perm
from ..config import get_settings
from ..db import get_db
from ..extract import EXTENSIONS, file_type_for
from ..models import (FILE_TYPES, DuplicateFinding, File, FileTag, FileVersion, Folder, Project, Tag, User, now)
from ..processing import process_file
from ..schemas import FileUpdate
from ..security import current_user, read_jwt
from ..storage import get_storage

router = APIRouter(prefix="/api", tags=["files"])

SORTS = {"name": func.lower(File.name), "uploaded": File.uploaded_at, "modified": File.updated_at,
         "size": File.size_bytes, "type": File.file_type}


def file_out(f: File, *, can_edit: bool = False) -> dict:
    return {"id": f.id, "name": f.name, "file_type": f.file_type, "size_bytes": f.size_bytes,
            "status": f.status, "status_note": f.status_note, "extraction_failed": f.extraction_failed,
            "current_version": f.current_version, "uploaded_at": f.uploaded_at, "updated_at": f.updated_at,
            "deleted_at": f.deleted_at, "uploader": {"id": f.uploader.id, "name": f.uploader.name},
            "project": {"id": f.project_id, "name": f.project.name}, "tags": [t.name for t in f.tags],
            "folder_id": f.folder_id, "linked": f.link is not None,
            "can_edit": can_edit}


def _can_edit(db: Session, user: User, f: File) -> bool:
    """Rename, tag, new version, trash: the uploader (while they can still upload) or level 2+."""
    lv = perm.level(db, user, f.project)
    return lv >= perm.PROJECT_MANAGER or (f.uploaded_by == user.id and perm.can_upload(db, user, f.project))


def _get_file(db: Session, user: User, file_id: uuid.UUID, *, include_deleted=False) -> File:
    f = db.get(File, file_id)
    if f is None or perm.level(db, user, f.project) == perm.NONE:
        raise perm.not_found()
    if f.deleted_at is not None and not include_deleted:
        raise perm.not_found()
    return f


def _folder_in(db: Session, project_id: uuid.UUID, folder_id: uuid.UUID | None) -> uuid.UUID | None:
    if folder_id is None:
        return None
    folder = db.get(Folder, folder_id)
    if folder is None or folder.project_id != project_id:
        raise HTTPException(400, "That folder is not in this project")
    return folder.id


def _already_there(same: File) -> HTTPException:
    return HTTPException(409, {"kind": "identical", "existing_file_id": str(same.id),
                               "message": f"This exact file is already in the project as “{same.name}”."})


def _spool(upload: UploadFile):
    """Copies the upload to a temp file while measuring size and checksum."""
    limit = get_settings().max_upload_mb * 1024 * 1024
    tmp = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
    digest, size = hashlib.sha256(), 0
    while chunk := upload.file.read(1024 * 1024):
        size += len(chunk)
        if size > limit:
            tmp.close()
            raise HTTPException(413, f"The file is larger than the {get_settings().max_upload_mb} MB limit")
        digest.update(chunk)
        tmp.write(chunk)
    if size == 0:
        tmp.close()
        raise HTTPException(400, "The file is empty")
    tmp.seek(0)
    return tmp, size, digest.hexdigest()


def _set_tags(db: Session, f: File, names: list[str]) -> None:
    clean = sorted({n.strip().lower()[:60] for n in names if n.strip()})[:20]
    tags = []
    for name in clean:
        tag = db.scalar(select(Tag).where(Tag.name == name))
        if tag is None:
            tag = Tag(name=name)
            db.add(tag)
        tags.append(tag)
    f.tags = tags


@router.post("/projects/{project_id}/files", status_code=201)
def upload_file(project_id: uuid.UUID, background: BackgroundTasks, file: UploadFile,
                tags: str = Form(""), folder_id: uuid.UUID | None = Form(None), on_same_name: str = Form("ask"),
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    """`on_same_name`: "ask" stops when a different file with this name is already in the folder;
    "keep_both" stores it anyway. (A new version is uploaded through the versions endpoint.)"""
    project = perm.get_project(db, user, project_id)
    if not perm.can_upload(db, user, project):
        audit.log(db, user, "Refused: upload", project_id=project.id, detail=file.filename or "")
        db.commit()
        raise perm.forbidden("You have view-only access to this project")
    if project.archived:
        raise HTTPException(409, "This project is archived")
    name = (file.filename or "").replace("\\", "/").split("/")[-1].strip()[:300]
    file_type = file_type_for(name)
    if not name or file_type is None:
        raise HTTPException(415, "This file type is not accepted. Allowed: " + ", ".join(sorted(EXTENSIONS)))
    tmp, size, checksum = _spool(file)
    with tmp:
        same = db.scalar(select(File).where(File.project_id == project.id, File.checksum == checksum,
                                            File.deleted_at.is_(None), File.status != "rejected"))
        if same is not None:
            raise _already_there(same)
        folder = _folder_in(db, project.id, folder_id)
        if on_same_name != "keep_both":
            named = db.scalar(select(File).where(
                File.project_id == project.id, func.lower(File.name) == name.lower(), File.deleted_at.is_(None),
                File.status != "rejected",
                File.folder_id == folder if folder else File.folder_id.is_(None)))
            if named is not None:
                raise HTTPException(409, {
                    "kind": "same_name", "existing_file_id": str(named.id), "can_version": _can_edit(db, user, named),
                    "message": f"A different file called “{named.name}” is already here."})
        file_id = uuid.uuid4()
        key = f"projects/{project.id}/{file_id}/v1"  # generated key: the file's name is never part of the path
        get_storage().put(key, tmp)
    f = File(id=file_id, project_id=project.id, name=name, file_type=file_type,
             mime_type=file.content_type or "application/octet-stream", size_bytes=size, checksum=checksum,
             storage_key=key, uploaded_by=user.id, folder_id=folder)
    db.add(f)
    try:
        db.flush()
    except IntegrityError:  # the same content arrived twice at the same moment
        db.rollback()
        get_storage().delete(key)
        same = db.scalar(select(File).where(File.project_id == project_id, File.checksum == checksum,
                                            File.deleted_at.is_(None), File.status != "rejected"))
        raise _already_there(same) if same else HTTPException(409, "This file was just uploaded")
    db.add(FileVersion(file_id=f.id, version_no=1, storage_key=key, size_bytes=size, checksum=checksum,
                       uploaded_by=user.id))
    _set_tags(db, f, tags.split(","))
    audit.log(db, user, "File uploaded", project_id=project.id, file_id=f.id, detail=name)
    db.commit()
    background.add_task(process_file, f.id)
    out = file_out(f, can_edit=True)
    # The same content in another project the uploader can see: mentioned, not blocked.
    out["also_in"] = list(db.scalars(select(Project.name).join(File, File.project_id == Project.id).where(
        File.checksum == checksum, File.project_id != project.id, File.deleted_at.is_(None),
        File.project_id.in_(perm.visible_project_ids(db, user))).distinct()))
    return out


@router.post("/files/{file_id}/versions", status_code=201)
def upload_version(file_id: uuid.UUID, background: BackgroundTasks, file: UploadFile,
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    f = _get_file(db, user, file_id)
    if not _can_edit(db, user, f):
        raise perm.forbidden()
    name = (file.filename or "").replace("\\", "/").split("/")[-1]
    if f.link is not None:
        raise HTTPException(409, "This is a linked Google Sheet: it is updated from Google, not by uploading versions")
    if file_type_for(name) != f.file_type:
        raise HTTPException(415, "A new version must be the same kind of file")
    tmp, size, checksum = _spool(file)
    with tmp:
        if checksum == f.checksum:
            raise HTTPException(409, {"message": "This is identical to the current version."})
        same = db.scalar(select(File).where(File.project_id == f.project_id, File.checksum == checksum, File.id != f.id,
                                            File.deleted_at.is_(None), File.status != "rejected"))
        if same is not None:
            raise _already_there(same)
        version_no = f.current_version + 1
        key = f"projects/{f.project_id}/{f.id}/v{version_no}"
        get_storage().put(key, tmp)
    db.add(FileVersion(file_id=f.id, version_no=version_no, storage_key=key, size_bytes=size, checksum=checksum,
                       uploaded_by=user.id))
    f.current_version, f.storage_key, f.size_bytes, f.checksum = version_no, key, size, checksum
    f.mime_type = file.content_type or f.mime_type
    f.status, f.updated_at = "processing", now()
    audit.log(db, user, "New version uploaded", project_id=f.project_id, file_id=f.id,
              detail=f"{f.name} v{version_no}")
    db.commit()
    background.add_task(process_file, f.id)
    return file_out(f, can_edit=True)


@router.get("/files")
def list_files(
    q: str = "", project_id: uuid.UUID | None = None, type: str = "", uploader_id: uuid.UUID | None = None,
    date_from: date | None = None, date_to: date | None = None, tag: str = "",
    min_size: int | None = Query(None, ge=0), max_size: int | None = Query(None, ge=0),
    folder: str = "", sort: str = "uploaded", order: str = "desc", page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100),
    user: User = Depends(current_user), db: Session = Depends(get_db),
):
    """Search and browse. Results never leave the projects the user can see."""
    if project_id is not None:
        perm.get_project(db, user, project_id)  # 404 if hidden
    cond = [File.project_id.in_(perm.visible_project_ids(db, user)), File.deleted_at.is_(None)]
    # Files still processing or rejected are shown only to their uploader.
    cond.append(or_(File.status == "ready", File.uploaded_by == user.id))
    if project_id:
        cond.append(File.project_id == project_id)
    if folder == "root":
        cond.append(File.folder_id.is_(None))
    elif folder:
        try:
            cond.append(File.folder_id == uuid.UUID(folder))
        except ValueError:
            raise HTTPException(400, "Bad folder")
    if type:
        types = [t for t in type.split(",") if t in FILE_TYPES]
        cond.append(File.file_type.in_(types))
    if uploader_id:
        cond.append(File.uploaded_by == uploader_id)
    if date_from:
        cond.append(File.uploaded_at >= datetime.combine(date_from, time.min, timezone.utc))
    if date_to:
        cond.append(File.uploaded_at < datetime.combine(date_to + timedelta(days=1), time.min, timezone.utc))
    if tag:
        cond.append(File.id.in_(select(FileTag.file_id).join(Tag, Tag.id == FileTag.tag_id)
                                .where(Tag.name == tag.strip().lower())))
    if min_size is not None:
        cond.append(File.size_bytes >= min_size)
    if max_size is not None:
        cond.append(File.size_bytes <= max_size)
    q = q.strip()
    snippet = None
    if q:
        tsq = func.websearch_to_tsquery("english", q)
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        cond.append(or_(File.search_vector.op("@@")(tsq), File.name.ilike(like)))
        snippet = func.ts_headline("english", func.left(func.coalesce(File.extracted_text, ""), 50000), tsq,
                                   "MaxWords=18, MinWords=8, StartSel=[[, StopSel=]], MaxFragments=1")
    total = db.scalar(select(func.count()).select_from(File).where(*cond))
    col = SORTS.get(sort, File.uploaded_at)
    direction = col.asc() if order == "asc" else col.desc()
    stmt = select(File, snippet if snippet is not None else func.cast(None, File.name.type)).where(*cond)
    if q and sort == "relevance":
        stmt = stmt.order_by(func.ts_rank(File.search_vector, tsq).desc(), File.uploaded_at.desc())
    else:
        stmt = stmt.order_by(direction, File.id)
    rows = db.execute(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    items = []
    for f, snip in rows:
        item = file_out(f, can_edit=_can_edit(db, user, f))
        item["snippet"] = snip if snip and "[[" in snip else None
        items.append(item)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/files/facets")
def facets(project_id: uuid.UUID | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Choices for the uploader and tag filters, limited to what the user can see."""
    cond = [File.project_id.in_(perm.visible_project_ids(db, user)), File.deleted_at.is_(None)]
    if project_id:
        cond.append(File.project_id == project_id)
    uploaders = db.execute(select(User.id, User.name).where(
        User.id.in_(select(File.uploaded_by).where(*cond))).order_by(User.name)).all()
    tags = db.scalars(select(Tag.name).where(Tag.id.in_(
        select(FileTag.tag_id).join(File, File.id == FileTag.file_id).where(*cond))).order_by(Tag.name)).all()
    return {"uploaders": [{"id": u.id, "name": u.name} for u in uploaders], "tags": list(tags)}


@router.get("/files/processing")
def my_processing(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The person's own files that are still being checked, so the site can tell them when each one is done."""
    rows = db.execute(select(File.id, File.name).where(File.uploaded_by == user.id, File.status == "processing",
                                                       File.deleted_at.is_(None))
                      .order_by(File.updated_at.desc()).limit(50)).all()
    return [{"id": r.id, "name": r.name} for r in rows]


@router.get("/trash")
def list_trash(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Trashed files in projects where the user is level 2+, plus their own."""
    cond = [File.deleted_at.is_not(None), File.project_id.in_(perm.visible_project_ids(db, user)),
            or_(File.project_id.in_(perm.managed_project_ids(db, user)), File.uploaded_by == user.id)]
    days = get_settings().trash_days
    items = []
    for f in db.scalars(select(File).where(*cond).order_by(File.deleted_at.desc())):
        item = file_out(f, can_edit=_can_edit(db, user, f))
        item["purge_after"] = f.deleted_at + timedelta(days=days)
        items.append(item)
    return {"items": items, "trash_days": days, "can_purge": user.system_role == "admin"}


@router.get("/files/raw/{token}")
def raw_download(token: str):
    """Target of a signed link when files are kept in the local folder. The token is the permission."""
    data = read_jwt(token)
    if not data or data.get("kind") != "download":
        raise HTTPException(403, "This download link has expired. Ask for a new one.")
    storage = get_storage()
    try:
        path = storage.path(data["key"])
    except AttributeError:
        raise HTTPException(404, "Not found")
    if not os.path.isfile(path):
        raise HTTPException(410, "The stored file is missing (temporary storage was cleared).")
    # FileResponse answers range requests, which audio players need for seeking.
    return FileResponse(path, media_type=data.get("mime") or "application/octet-stream", filename=data["name"],
                        content_disposition_type="inline" if data.get("inline") else "attachment",
                        headers={"X-Content-Type-Options": "nosniff"})


@router.get("/files/{file_id}")
def file_detail(file_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    f = _get_file(db, user, file_id, include_deleted=True)
    out = file_out(f, can_edit=_can_edit(db, user, f))
    out["versions"] = [{"version_no": v.version_no, "size_bytes": v.size_bytes, "uploaded_at": v.uploaded_at,
                        "uploader": v.uploader.name} for v in reversed(f.versions)]
    out["text_preview"] = (f.extracted_text or "")[:3000] or None
    from .duplicates import finding_out, open_findings_for
    out["duplicates"] = [finding_out(db, user, d) for d in open_findings_for(db, f.id)]
    return out


@router.get("/files/{file_id}/download")
def download(file_id: uuid.UUID, version: int | None = None, user: User = Depends(current_user),
             db: Session = Depends(get_db)):
    f = _get_file(db, user, file_id)
    if f.status != "ready":
        raise HTTPException(409, "This file is not available for download")
    key = f.storage_key
    if version is not None and version != f.current_version:
        v = db.scalar(select(FileVersion).where(FileVersion.file_id == f.id, FileVersion.version_no == version))
        if v is None:
            raise perm.not_found()
        key = v.storage_key
    audit.log(db, user, "File downloaded", project_id=f.project_id, file_id=f.id,
              detail=f"{f.name} v{version or f.current_version}")
    db.commit()
    s = get_settings()
    return {"url": get_storage().signed_url(key, f.name, f.mime_type), "expires_in": s.download_link_seconds}


@router.get("/files/{file_id}/preview")
def preview(file_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Shows the file in the browser. Same check as a download (view access), and logged the same way."""
    f = _get_file(db, user, file_id)
    if f.status != "ready":
        raise HTTPException(409, "This file is not available yet")
    out = preview_mod.build(f)
    if out["kind"] != "none":
        audit.log(db, user, "File previewed", project_id=f.project_id, file_id=f.id, detail=f.name)
        db.commit()
    return out


@router.patch("/files/{file_id}")
def update_file(file_id: uuid.UUID, body: FileUpdate, user: User = Depends(current_user),
                db: Session = Depends(get_db)):
    f = _get_file(db, user, file_id)
    if not _can_edit(db, user, f):
        raise perm.forbidden()
    if body.name is not None and body.name.strip() != f.name:
        new = body.name.strip()
        if file_type_for(new) != f.file_type:
            raise HTTPException(400, "The file extension cannot change")
        audit.log(db, user, "File renamed", project_id=f.project_id, file_id=f.id, detail=f"{f.name} → {new}")
        f.name = new
    if "folder_id" in body.model_fields_set and body.folder_id != f.folder_id:
        f.folder_id = _folder_in(db, f.project_id, body.folder_id)
        audit.log(db, user, "File moved", project_id=f.project_id, file_id=f.id, detail=f.name)
    if body.tags is not None:
        _set_tags(db, f, body.tags)
        audit.log(db, user, "Tags changed", project_id=f.project_id, file_id=f.id, detail=f.name)
    f.updated_at = now()
    db.commit()
    return file_out(f, can_edit=True)


@router.delete("/files/{file_id}")
def trash_file(file_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    f = _get_file(db, user, file_id)
    if not _can_edit(db, user, f):
        audit.log(db, user, "Refused: delete", project_id=f.project_id, file_id=f.id, detail=f.name)
        db.commit()
        raise perm.forbidden()
    f.deleted_at, f.deleted_by = now(), user.id
    db.execute(update(DuplicateFinding).where(
        DuplicateFinding.status == "open",
        or_(DuplicateFinding.file_id == f.id, DuplicateFinding.other_file_id == f.id)
    ).values(status="resolved", decided_by=user.id, decided_at=now()))
    audit.log(db, user, "File moved to trash", project_id=f.project_id, file_id=f.id, detail=f.name)
    db.commit()
    return {"ok": True}


@router.post("/files/{file_id}/restore")
def restore_file(file_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    f = _get_file(db, user, file_id, include_deleted=True)
    if f.deleted_at is None:
        raise HTTPException(409, "This file is not in the trash")
    if not _can_edit(db, user, f):
        raise perm.forbidden()
    same = db.scalar(select(File).where(File.project_id == f.project_id, File.checksum == f.checksum, File.id != f.id,
                                        File.deleted_at.is_(None), File.status != "rejected"))
    if same is not None:
        raise HTTPException(409, f"The same content is now in the project as “{same.name}”, so this cannot be restored.")
    f.deleted_at = f.deleted_by = None
    audit.log(db, user, "File restored", project_id=f.project_id, file_id=f.id, detail=f.name)
    db.commit()
    return {"ok": True}


def purge(db: Session, f: File, user: User | None) -> None:
    storage = get_storage()
    for v in f.versions:
        storage.delete(v.storage_key)
    audit.log(db, user, "File permanently deleted", project_id=f.project_id, file_id=f.id, detail=f.name)
    db.delete(f)


@router.delete("/files/{file_id}/purge")
def purge_file(file_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Permanent removal: administrators only, and only from the trash."""
    f = _get_file(db, user, file_id, include_deleted=True)
    if user.system_role != "admin":
        raise perm.forbidden("Only an administrator can permanently delete files")
    if f.deleted_at is None:
        raise HTTPException(409, "Move the file to the trash first")
    purge(db, f, user)
    db.commit()
    return {"ok": True}
