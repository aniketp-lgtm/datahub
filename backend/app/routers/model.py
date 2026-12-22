"""Client model: connect the Google Sheet, check it, publish versions, and map spreadsheets to it."""
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response, UploadFile
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .. import audit
from .. import clientmodel as cm
from .. import records
from .. import permissions as perm
from ..db import get_db
from ..models import ClientModel, ColumnAlias, File, FileMapping, ModelVersion, Project, User, now
from ..rows import norm
from ..schemas import MappingIn, PublishIn, RecordSearch, SheetLink
from ..security import current_user

router = APIRouter(prefix="/api", tags=["client model"])
MAX_MODEL_BYTES = 5 * 1024 * 1024


def _version_out(v: ModelVersion, with_variables=True) -> dict:
    out = {"version_no": v.version_no, "source": v.source, "note": v.note, "created_at": v.created_at,
           "by": v.author.name if v.author else "", "variable_count": len(v.variables)}
    if with_variables:
        out["variables"] = v.variables
    return out


def _draft(db: Session, project_id) -> ModelVersion | None:
    return db.scalar(select(ModelVersion).where(ModelVersion.project_id == project_id, ModelVersion.status == "draft"))


@router.get("/projects/{project_id}/model")
def get_model(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    can_manage = perm.level(db, user, project) >= perm.PROJECT_MANAGER
    conn = db.get(ClientModel, project.id)
    cur = cm.current(db, project.id)
    out = {"project": {"id": project.id, "name": project.name}, "can_manage": can_manage,
           "google_ready": cm.service_account_email() is not None,
           "service_account_email": cm.service_account_email() if can_manage else None,
           "sheet_url": conn.sheet_url if conn else "",
           "current": _version_out(cur) if cur else None, "draft": None, "versions": [], "files": []}
    if can_manage:
        d = _draft(db, project.id)
        if d is not None:
            out["draft"] = {**_version_out(d), "errors": d.errors,
                            "changes": cm.diff(cur.variables if cur else [], d.variables),
                            "same_as_current": cur is not None and cur.variables == d.variables}
        out["versions"] = [_version_out(v, False) for v in db.scalars(
            select(ModelVersion).where(ModelVersion.project_id == project.id, ModelVersion.status == "published")
            .order_by(ModelVersion.version_no.desc()))]
    rows = db.execute(select(FileMapping, File).join(File, File.id == FileMapping.file_id).where(
        FileMapping.project_id == project.id, File.deleted_at.is_(None))
        .order_by(FileMapping.unmapped.desc(), FileMapping.problems.desc(), func.lower(File.name))).all()
    out["files"] = [{"id": f.id, "name": f.name, "status": m.status, "unmapped": m.unmapped, "problems": m.problems,
                     "model_version_no": m.model_version_no} for m, f in rows]
    return out


def _manage(db: Session, user: User, project_id: uuid.UUID) -> Project:
    return perm.get_project(db, user, project_id, perm.PROJECT_MANAGER)


@router.put("/projects/{project_id}/model/connection")
def connect_sheet(project_id: uuid.UUID, body: SheetLink, user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    project = _manage(db, user, project_id)
    sheet_id = cm.sheet_id_from(body.sheet_url)
    conn = db.get(ClientModel, project.id) or ClientModel(project_id=project.id)
    conn.sheet_url, conn.sheet_id, conn.connected_by, conn.connected_at = body.sheet_url.strip(), sheet_id, user.id, now()
    db.add(conn)
    audit.log(db, user, "Model sheet connected", project_id=project.id, detail=sheet_id)
    db.commit()
    return {"ok": True}


def _save_draft(db: Session, user: User, project: Project, tabs: list, source: str) -> dict:
    variables, errors, how = cm.build_model(tabs)
    source = f"{source} ({how})"[:300]
    db.execute(delete(ModelVersion).where(ModelVersion.project_id == project.id, ModelVersion.status == "draft"))
    db.add(ModelVersion(project_id=project.id, status="draft", variables=variables, errors=errors, source=source,
                        created_by=user.id))
    audit.log(db, user, "Model checked", project_id=project.id,
              detail=f"{source}: {len(variables)} variables, {len(errors)} problems")
    db.commit()
    return {"variables": len(variables), "errors": len(errors)}


@router.post("/projects/{project_id}/model/fetch")
def fetch_from_google(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Reads the connected Google Sheet and prepares a draft for review. Nothing is published yet."""
    project = _manage(db, user, project_id)
    conn = db.get(ClientModel, project.id)
    if conn is None or not conn.sheet_id:
        raise HTTPException(409, "Connect the model's Google Sheet first")
    return _save_draft(db, user, project, cm.fetch_google(conn.sheet_id), "Google Sheet")


@router.post("/projects/{project_id}/model/upload")
def upload_model_file(project_id: uuid.UUID, file: UploadFile, user: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    """The model as a file (.xlsx or .csv). Every tab is read; the variables are found automatically."""
    project = _manage(db, user, project_id)
    name = (file.filename or "").split("/")[-1]
    if name.rsplit(".", 1)[-1].lower() not in ("xlsx", "xlsm", "csv"):
        raise HTTPException(415, "Upload the model as .xlsx or .csv")
    data = file.file.read(MAX_MODEL_BYTES + 1)
    if len(data) > MAX_MODEL_BYTES:
        raise HTTPException(413, "The model file is too large")
    return _save_draft(db, user, project, cm.tabs_from_file(name, data), f"File: {name[:150]}")


@router.delete("/projects/{project_id}/model/draft")
def discard_draft(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = _manage(db, user, project_id)
    db.execute(delete(ModelVersion).where(ModelVersion.project_id == project.id, ModelVersion.status == "draft"))
    db.commit()
    return {"ok": True}


def _next_no(db: Session, project_id) -> int:
    return (db.scalar(select(func.max(ModelVersion.version_no)).where(ModelVersion.project_id == project_id)) or 0) + 1


@router.post("/projects/{project_id}/model/publish")
def publish(project_id: uuid.UUID, body: PublishIn, background: BackgroundTasks,
            user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The approval step: the reviewed draft becomes the next numbered version."""
    project = _manage(db, user, project_id)
    d = _draft(db, project.id)
    if d is None:
        raise HTTPException(409, "There is nothing to publish. Check the sheet first.")
    if d.errors:
        raise HTTPException(409, "The model has problems that must be fixed in the sheet first")
    cur = cm.current(db, project.id)
    if cur is not None and cur.variables == d.variables:
        raise HTTPException(409, "Nothing has changed since the published version")
    d.status, d.version_no, d.note, d.created_by, d.created_at = "published", _next_no(db, project.id), body.note, user.id, now()
    audit.log(db, user, "Model published", project_id=project.id,
              detail=f"version {d.version_no}, {len(d.variables)} variables")
    db.commit()
    background.add_task(cm.remap_project, project.id)
    return {"version_no": d.version_no}


@router.post("/projects/{project_id}/model/versions/{version_no}/restore")
def restore_version(project_id: uuid.UUID, version_no: int, background: BackgroundTasks,
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Rolling back publishes the old content again as a new version, so history is never rewritten."""
    project = _manage(db, user, project_id)
    old = db.scalar(select(ModelVersion).where(ModelVersion.project_id == project.id,
                                               ModelVersion.version_no == version_no))
    if old is None:
        raise perm.not_found()
    cur = cm.current(db, project.id)
    if cur.version_no == version_no or cur.variables == old.variables:
        raise HTTPException(409, "This is already the content of the current version")
    new = ModelVersion(project_id=project.id, status="published", version_no=_next_no(db, project.id),
                       variables=old.variables, errors=[], source=f"Restored from version {version_no}",
                       created_by=user.id)
    db.add(new)
    audit.log(db, user, "Model restored", project_id=project.id,
              detail=f"version {version_no} restored as version {new.version_no}")
    db.commit()
    background.add_task(cm.remap_project, project.id)
    return {"version_no": new.version_no}


@router.get("/model-template")
def template(user: User = Depends(current_user)):
    return Response(cm.template_xlsx(), headers={"Content-Disposition": 'attachment; filename="client-model-template.xlsx"'},
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---- mapping of one file ----

def _file(db: Session, user: User, file_id: uuid.UUID) -> File:
    f = db.get(File, file_id)
    if f is None or f.deleted_at is not None or perm.level(db, user, f.project) == perm.NONE:
        raise perm.not_found()
    return f


@router.post("/projects/{project_id}/records")
def search_records(project_id: uuid.UUID, body: RecordSearch, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    """Sales-Navigator-style search: filters come from the project's published model, results are spreadsheet rows."""
    project = perm.get_project(db, user, project_id)  # 404 when hidden
    out = records.search(db, project.id, body.q, body.filters, body.page)
    out["project"] = {"id": project.id, "name": project.name,
                      "can_manage": perm.level(db, user, project) >= perm.PROJECT_MANAGER}
    return out


@router.get("/files/{file_id}/mapping")
def get_mapping(file_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    f = _file(db, user, file_id)
    m = db.get(FileMapping, f.id)
    if m is None:
        return None
    if m.detail.get("matching") != cm.MATCHING:  # made by older matching rules: check the file again
        cm.map_file(db, f)
        db.commit()
        m = db.get(FileMapping, f.id)
        if m is None:
            return None
    cur = cm.current(db, f.project_id)
    return {"status": m.status, "unmapped": m.unmapped, "problems": m.problems,
            "model_version_no": m.model_version_no, "sheets": m.detail.get("sheets", []),
            "variables": [{"name": v["name"], "label": v["label"]} for v in (cur.variables if cur else [])],
            "can_decide": perm.level(db, user, f.project) >= perm.PROJECT_MANAGER}


@router.put("/files/{file_id}/mapping")
def set_mapping(file_id: uuid.UUID, body: MappingIn, background: BackgroundTasks,
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    """A project manager (or above) matches columns by hand. The choice is remembered for this project,
    so the same column in later files is matched automatically."""
    f = _file(db, user, file_id)
    if perm.level(db, user, f.project) < perm.PROJECT_MANAGER:
        raise perm.forbidden("A project manager decides how unmatched columns are used")
    cur = cm.current(db, f.project_id)
    if cur is None:
        raise HTTPException(409, "This project has no published model")
    names = {v["name"] for v in cur.variables}
    for column, variable in body.columns.items():
        if variable is not None and variable not in names:
            raise HTTPException(400, f"“{variable}” is not a variable of the model")
        key = norm(column)[:300]
        alias = db.get(ColumnAlias, (f.project_id, key)) or ColumnAlias(project_id=f.project_id, column_norm=key)
        alias.variable, alias.set_by, alias.set_at = variable, user.id, now()
        db.add(alias)
        audit.log(db, user, "Column matched", project_id=f.project_id, file_id=f.id,
                  detail=f"“{column}” → {variable or 'not part of the model'}")
    db.flush()
    cm.map_file(db, f)
    db.commit()
    background.add_task(cm.remap_project, f.project_id)
    return get_mapping(file_id, user, db)
