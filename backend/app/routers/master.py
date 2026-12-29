"""The master sheet of each project: all its spreadsheets and tabs merged into one view-only table."""
import uuid

from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session, defer

from .. import audit
from .. import master as lib
from .. import permissions as perm
from .. import records
from ..db import get_db
from ..models import File, MasterOverride, MasterSheet, Project, User, now
from ..rows import norm
from ..security import current_user, require_admin
from .records import SearchIn, ValuesIn

router = APIRouter(prefix="/api", tags=["master sheet"])


def _eligible(db: Session, project_id) -> int:
    return db.scalar(select(func.count()).select_from(File).where(
        File.project_id == project_id, File.file_type == "spreadsheet", File.status == "ready",
        File.deleted_at.is_(None), File.extraction_failed.is_(False))) or 0


def _review(mapping: list[dict]) -> list[dict]:
    """Columns DataHub is unsure about, one entry per column name, for the "needs a look" list."""
    seen: dict[str, dict] = {}
    for x in mapping:
        if x.get("doubt") and not x.get("choice") and x["key"] not in seen:
            seen[x["key"]] = {"column": x["column"], "key": x["key"], "file": x["file"], "tab": x["tab"], "field": x["field"],
                              "why": x["doubt"], "samples": x.get("samples", [])}
    return list(seen.values())


# The big parts of a master are read only when needed: most requests (the project list, the first look, every search
# after the first) need just its summary.
HEAVY = (MasterSheet.rows, MasterSheet.messages, MasterSheet.trace, MasterSheet.company_columns, MasterSheet.company_rows,
         MasterSheet.company_members)


def _light(db: Session, project_id) -> MasterSheet | None:
    return db.get(MasterSheet, project_id, options=[defer(c) for c in HEAVY])


def _meta(db: Session, m: MasterSheet | None, project: Project, sig: str | None = None) -> dict:
    stale = (m is None or m.signature != (sig or lib.signature(db, project.id))) and _eligible(db, project.id) > 0
    if stale:
        lib.request(project.id, soft=True)
    if m is None:
        return {"built": False, "stale": stale}
    stats = m.report.get("stats", {})
    return {"built": True, "stale": stale, "built_at": m.built_at, "grain": m.grain, "prospects": m.report.get("stats", {}).get("prospects", 0),
            "messages": stats.get("messages", 0), "note": m.note, "stats": stats, "sources": m.report.get("sources", []),
            "mapping": m.report.get("mapping", []), "notes": m.report.get("notes", []),
            "left_out": m.report.get("left_out", []), "companies": stats.get("companies", 0), "fields": [{"key": k, "label": v} for k, v in lib.FIELDS],
            "review": _review(m.report.get("mapping", []))}


@router.get("/master/projects")
def projects(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The projects the person can see, for the dropdown, with whether their master sheet exists."""
    ps = list(db.scalars(select(Project).where(Project.id.in_(perm.visible_project_ids(db, user))).order_by(Project.name)))
    ids = [p.id for p in ps]
    if not ids:
        return []
    sigs = lib.signatures(db, ids)
    eligible = dict(db.execute(select(File.project_id, func.count()).where(*lib._ready(ids)).group_by(File.project_id)).all())
    built = {r[0]: r for r in db.execute(select(MasterSheet.project_id, MasterSheet.built_at, MasterSheet.signature,
                                                MasterSheet.report["stats"]["prospects"].astext).where(MasterSheet.project_id.in_(ids)))}
    out = []
    for p in ps:
        n, b = eligible.get(p.id, 0), built.get(p.id)
        if b is None and n == 0:
            continue
        stale = (b is None or b.signature != sigs[p.id]) and n > 0
        if stale:
            lib.request(p.id, soft=True)
        out.append({"id": p.id, "name": p.name, "built": b is not None, "stale": stale, "spreadsheets": n,
                    "prospects": int(b[3] or 0) if b is not None else 0, "built_at": b.built_at if b is not None else None,
                    "can_rebuild": perm.level(db, user, p) >= perm.PROJECT_MANAGER})
    return out


@router.get("/projects/{project_id}/master")
def describe(project_id: uuid.UUID, view: str = Query(default="people", max_length=20), user: User = Depends(current_user),
             db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    m = _light(db, project.id)
    reveal = perm.can_upload(db, user, project)
    meta = _meta(db, m, project)
    out = {"project": {"id": project.id, "name": project.name}, "can_reveal": reveal, "sources": [], "file": None, "tab": "Master",
           "others": [], "activity": [], "columns": [], "total": 0, "problems": [], "master": meta,
           "can_rebuild": perm.level(db, user, project) >= perm.PROJECT_MANAGER, "is_admin": user.system_role == "admin"}
    if m is not None:
        e = lib.entry(m, view)
        out.update(file={"id": project.id, "name": f"Master sheet · {project.name}"}, columns=records.typed_columns(e),
                   total=len(e["sheet"].rows), view=e["tab"].lower() if e["tab"] in lib.VIEWS.values() else "people")
    return out


@router.post("/projects/{project_id}/master/search")
def search(project_id: uuid.UUID, body: SearchIn, view: str = Query(default="people", max_length=20),
           user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    m = _light(db, project.id)
    if m is None:
        return {"total": 0, "rows": []}
    return records.search(lib.entry(m, view), body.q, [x.model_dump() for x in body.filters],
                          body.sort.model_dump() if body.sort else None, body.offset, body.limit,
                          perm.can_upload(db, user, project), [x.model_dump() for x in body.sorts])


@router.post("/projects/{project_id}/master/values")
def column_values(project_id: uuid.UUID, body: ValuesIn, view: str = Query(default="people", max_length=20),
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    m = _light(db, project.id)
    if m is None:
        return {"values": [], "distinct": 0}
    return records.values(lib.entry(m, view), body.q, [x.model_dump() for x in body.filters], body.col, body.find,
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


@router.get("/projects/{project_id}/master/people")
def people(project_id: uuid.UUID, company: str = Query(max_length=20), user: User = Depends(current_user),
           db: Session = Depends(get_db)):
    """The people DataHub knows at one company of the companies view, with how far the outreach to each got."""
    project = perm.get_project(db, user, project_id)
    m = db.get(MasterSheet, project.id)
    if m is None or company not in m.company_members:
        raise HTTPException(404, "Not found")
    ix = {c["name"]: i for i, c in enumerate(m.columns)}
    by_id = {r[0]: r for r in m.rows}
    out = []
    for pid in m.company_members[company]:
        r = by_id.get(pid)
        if r is None:
            continue
        get = lambda n: r[ix[n]] if n in ix else ""
        out.append({"id": pid, "name": get("Name"), "title": get("Job title"), "messages": get("Messages"),
                    "replies": get("Replies"), "status": get("Latest status")})
    return {"people": out}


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


class ColumnChoice(BaseModel):
    column: str = Field(min_length=1, max_length=300)
    field: str | None = Field(default=None, max_length=30)  # None = back to automatic


@router.put("/projects/{project_id}/master/columns")
def choose_column(project_id: uuid.UUID, body: ColumnChoice, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """A project manager says what a column means (every column with that header in the project). The master is rebuilt."""
    project = perm.get_project(db, user, project_id, perm.PROJECT_MANAGER)
    key = norm(body.column.strip())
    if not body.column.strip() or not key:
        raise HTTPException(400, "Choose a column")
    allowed = {k for k, _ in lib.FIELDS} | {lib.KEEP, lib.LEAVE}
    if body.field is not None and body.field not in allowed:
        raise HTTPException(400, "That is not something a column can be merged into")
    row = db.get(MasterOverride, (project.id, key))
    if body.field is None:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(MasterOverride(project_id=project.id, column_norm=key, field=body.field, set_by=user.id))
    else:
        row.field, row.set_by, row.set_at = body.field, user.id, now()
    audit.log(db, user, "Master sheet column chosen", project_id=project.id,
              detail=f"{body.column[:80]} → {body.field or 'automatic'}")
    db.commit()
    lib.build(db, project.id)
    return _meta(db, db.get(MasterSheet, project.id), project)
