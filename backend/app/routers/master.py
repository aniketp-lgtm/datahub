"""The master sheet of each project: all its spreadsheets and tabs merged into one view-only table."""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from .. import master as lib
from .. import permissions as perm
from .. import records
from ..db import get_db
from ..models import File, MasterSheet, Project, User
from ..security import current_user, require_admin
from .records import SearchIn

router = APIRouter(prefix="/api", tags=["master sheet"])


def _eligible(db: Session, project_id) -> int:
    return db.scalar(select(func.count()).select_from(File).where(
        File.project_id == project_id, File.file_type == "spreadsheet", File.status == "ready",
        File.deleted_at.is_(None), File.extraction_failed.is_(False))) or 0


def _meta(db: Session, m: MasterSheet | None, project: Project) -> dict:
    stale = (m is None or m.signature != lib.signature(db, project.id)) and _eligible(db, project.id) > 0
    if stale:
        lib.request(project.id)
    if m is None:
        return {"built": False, "stale": stale}
    stats = m.report.get("stats", {})
    return {"built": True, "stale": stale, "built_at": m.built_at, "grain": m.grain, "prospects": len(m.rows),
            "messages": stats.get("messages", 0), "note": m.note, "stats": stats, "sources": m.report.get("sources", []),
            "mapping": m.report.get("mapping", []), "notes": m.report.get("notes", [])}


@router.get("/master/projects")
def projects(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The projects the person can see, for the dropdown, with whether their master sheet exists."""
    out = []
    for p in db.scalars(select(Project).where(Project.id.in_(perm.visible_project_ids(db, user))).order_by(Project.name)):
        m = db.get(MasterSheet, p.id)
        n = _eligible(db, p.id)
        if m is None and n == 0:
            continue
        meta = _meta(db, m, p)
        out.append({"id": p.id, "name": p.name, "built": meta["built"], "stale": meta["stale"], "spreadsheets": n,
                    "prospects": meta.get("prospects", 0), "built_at": meta.get("built_at"),
                    "can_rebuild": perm.level(db, user, p) >= perm.PROJECT_MANAGER})
    return out


@router.get("/projects/{project_id}/master")
def describe(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    m = db.get(MasterSheet, project.id)
    reveal = perm.can_upload(db, user, project)
    meta = _meta(db, m, project)
    out = {"project": {"id": project.id, "name": project.name}, "can_reveal": reveal, "sources": [], "file": None, "tab": "Master",
           "others": [], "activity": [], "columns": [], "total": 0, "problems": [], "master": meta,
           "can_rebuild": perm.level(db, user, project) >= perm.PROJECT_MANAGER, "is_admin": user.system_role == "admin"}
    if m is not None:
        e = lib.entry(m)
        out.update(file={"id": project.id, "name": f"Master sheet · {project.name}"}, columns=e["columns"], total=len(m.rows))
    return out


@router.post("/projects/{project_id}/master/search")
def search(project_id: uuid.UUID, body: SearchIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    m = db.get(MasterSheet, project.id)
    if m is None:
        return {"total": 0, "rows": []}
    return records.search(lib.entry(m), body.q, [x.model_dump() for x in body.filters],
                          body.sort.model_dump() if body.sort else None, body.offset, body.limit,
                          perm.can_upload(db, user, project))


@router.get("/projects/{project_id}/master/messages")
def messages(project_id: uuid.UUID, prospect: str = Query(max_length=20), user: User = Depends(current_user),
             db: Session = Depends(get_db)):
    """Every message of one prospect, oldest first, and the rows of the original spreadsheets it was made from."""
    project = perm.get_project(db, user, project_id)
    m = db.get(MasterSheet, project.id)
    if m is None or prospect not in m.trace:
        raise HTTPException(404, "Not found")
    return {"messages": m.messages.get(prospect, []), "sources": m.trace[prospect]}


@router.post("/projects/{project_id}/master/rebuild")
def rebuild(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id, perm.PROJECT_MANAGER)
    if _eligible(db, project.id) == 0:
        raise HTTPException(409, "The project has no spreadsheet to build the master sheet from")
    m = lib.build(db, project.id)
    audit.log(db, user, "Master sheet built", project_id=project.id,
              detail=f"{len(m.rows)} prospects" if m is not None else "no readable spreadsheet")
    db.commit()
    return _meta(db, db.get(MasterSheet, project.id), project)


@router.get("/projects/{project_id}/master/download")
def download(project_id: uuid.UUID, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Administrators only: the master as an .xlsx with its Messages, Sources and Column mapping tabs."""
    project = perm.get_project(db, user, project_id)
    m = db.get(MasterSheet, project.id)
    if m is None:
        raise HTTPException(404, "There is no master sheet yet")
    audit.log(db, user, "Master sheet downloaded", project_id=project.id, detail=f"{len(m.rows)} prospects")
    db.commit()
    name = "".join(c if c.isalnum() or c in " -_" else "_" for c in f"Master - {project.name}")[:80]
    return Response(lib.workbook(m), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})
