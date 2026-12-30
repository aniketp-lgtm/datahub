"""Search a project's main list (the main tab of its spreadsheet): filters, sort and a record view."""
import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from .. import permissions as perm
from .. import records as lib
from ..db import get_db
from ..models import File, SavedView, SheetLink, User
from ..security import current_user
from ..storage import get_storage

router = APIRouter(prefix="/api", tags=["records"])


class CondIn(BaseModel):
    op: str = Field(max_length=20, pattern="^[a-z_]+$")
    a: str = Field(default="", max_length=200)
    b: str = Field(default="", max_length=200)


class FilterIn(BaseModel):
    col: int
    op: str = Field(pattern="^(in|not_in|cond|range|dates|contains|empty|filled)$")
    values: list[str] = Field(default_factory=list, max_length=lib.MAX_VALUES)
    conds: list[CondIn] = Field(default_factory=list, max_length=2)
    join: str = Field(default="and", pattern="^(and|or)$")
    min: float | None = None
    max: float | None = None
    text: str = Field(default="", max_length=200)
    after: str = Field(default="", max_length=30)
    before: str = Field(default="", max_length=30)


class SortIn(BaseModel):
    col: int
    dir: str = Field(default="asc", pattern="^(asc|desc)$")


class RuleIn(CondIn):
    col: int


class GroupIn(BaseModel):
    join: str = Field(default="and", pattern="^(and|or)$")
    rules: list[RuleIn] = Field(default_factory=list, max_length=10)


class SearchIn(BaseModel):
    file_id: uuid.UUID | None = None
    q: str = Field(default="", max_length=200)
    filters: list[FilterIn] = Field(default_factory=list, max_length=40)
    sort: SortIn | None = None
    sorts: list[SortIn] = Field(default_factory=list, max_length=5)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)
    match: str = Field(default="all", pattern="^(all|any|phrase)$")
    exclude: str = Field(default="", max_length=200)
    in_cols: list[int] = Field(default_factory=list, max_length=250)   # search only these columns
    messages: bool = False                                             # search message and reply text too
    groups: list[GroupIn] = Field(default_factory=list, max_length=8)
    groups_join: str = Field(default="and", pattern="^(and|or)$")

    def extra(self) -> dict:
        return self.model_dump(include={"match", "exclude", "in_cols", "messages", "groups", "groups_join"})


class ValuesIn(SearchIn):
    col: int
    find: str = Field(default="", max_length=200)


COPY_ROWS, COPY_CELLS = 1000, 10000


class BlockIn(BaseModel):
    rows: list[int] = Field(default_factory=list, max_length=200)     # row numbers, or:
    span: list[int] = Field(default_factory=list, max_length=2)       # first and last position in the search result
    cols: list[int] = Field(default_factory=list, max_length=250)


class FindIn(SearchIn):
    find: str = Field(max_length=200)
    cols: list[int] = Field(default_factory=list, max_length=250)    # the columns on screen, in order


class SelectIn(SearchIn):
    cols: list[int] = Field(default_factory=list, max_length=250)    # whole columns, over every filtered record
    blocks: list[BlockIn] = Field(default_factory=list, max_length=60)
    order: list[int] = Field(default_factory=list, max_length=250)   # the columns as they are on screen
    copy_text: bool = False


def selected(db: Session, user: User, entry: dict, body: SelectIn, reveal: bool, where: str, project_id=None) -> dict:
    """Figures for a selection. With `copy_text` also the text for DataHub's own clipboard (logged)."""
    out = lib.selection(entry, body.q, [x.model_dump() for x in body.filters],
                        [x.model_dump() for x in body.sorts] or ([body.sort.model_dump()] if body.sort else []),
                        body.cols, [x.model_dump() for x in body.blocks], body.order, reveal, body.copy_text, body.extra())
    if body.copy_text and (out.get("rows", 0) > COPY_ROWS or out.get("cells", 0) > COPY_CELLS):
        raise HTTPException(400, f"That is too much to copy at once. Copy at most {COPY_ROWS:,} rows.")
    if body.copy_text and out.get("text"):
        audit.log(db, user, "Cells copied", project_id=project_id, detail=f"{out['cells']} cells, {out['rows']} records · {where}")
        db.commit()
    return out


def _all_sheets(db: Session, project_id) -> list[dict]:
    """Every spreadsheet of the project, with the reason when it cannot be searched yet."""
    files = db.scalars(select(File).where(File.project_id == project_id, File.file_type == "spreadsheet",
                                          File.deleted_at.is_(None)).order_by(File.name))
    out = []
    for f in files:
        note = "" if f.status == "ready" and not f.extraction_failed else \
            "could not be read" if f.extraction_failed or f.status == "rejected" else "still being processed"
        out.append({"id": f.id, "name": f.name, "note": note})
    return out


def _sources(db: Session, project_id) -> list[File]:
    files = list(db.scalars(select(File).where(
        File.project_id == project_id, File.file_type == "spreadsheet", File.status == "ready",
        File.deleted_at.is_(None), File.extraction_failed.is_(False))))
    linked = set(db.scalars(select(SheetLink.file_id)))
    return sorted(files, key=lambda f: (f.id not in linked, -f.size_bytes))  # the linked Google Sheet first, then the largest


def _read(f: File) -> dict:
    """The parsed main list of one file, or a sentence saying why it cannot be read."""
    def read():
        with get_storage().open(f.storage_key) as src:
            return src.read()
    try:
        return lib.load(f, read)
    except FileNotFoundError:
        raise ValueError(f"“{f.name}” is no longer in storage. The test setup clears uploaded files whenever it restarts; "
                         "upload it again (a linked Google Sheet comes back with Refresh now).")
    except Exception as exc:
        if type(exc).__name__ in ("NoSuchKey", "ClientError"):
            raise ValueError(f"“{f.name}” is no longer in storage. Upload it again.")
        raise ValueError(f"“{f.name}” could not be read as a spreadsheet. Open it from the file list to see what is wrong.")


def _entry(db: Session, project_id, file_id):
    """The chosen spreadsheet, or else the first one that can be read. Also the reasons the others could not be."""
    files = _sources(db, project_id)
    candidates = [x for x in files if x.id == file_id] if file_id else files
    problems = []
    for f in candidates:
        try:
            return files, f, _read(f), problems
        except ValueError as exc:
            problems.append(str(exc))
    return files, None, None, problems


@router.get("/projects/{project_id}/records")
def describe(project_id: uuid.UUID, file_id: uuid.UUID | None = None, user: User = Depends(current_user),
             db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    files, f, entry, problems = _entry(db, project.id, file_id)
    reveal = perm.can_upload(db, user, project)
    out = {"project": {"id": project.id, "name": project.name}, "can_reveal": reveal,
           "sources": _all_sheets(db, project.id), "file": None, "tab": "", "others": [], "activity": [],
           "columns": [], "total": 0, "problems": problems}
    if f is not None and entry["sheet"] is not None:
        out.update(file={"id": f.id, "name": f.name}, tab=entry["tab"], others=entry["others"], activity=entry["activity"], total=len(entry["sheet"].rows),
                   columns=lib.typed_columns(lib.visible(entry, reveal)))
    return out


@router.post("/projects/{project_id}/records/search")
def run_search(project_id: uuid.UUID, body: SearchIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    _, f, entry, _ = _entry(db, project.id, body.file_id)
    if f is None or entry["sheet"] is None:
        return {"total": 0, "rows": []}
    return lib.search(entry, body.q, [x.model_dump() for x in body.filters], body.sort.model_dump() if body.sort else None,
                      body.offset, body.limit, perm.can_upload(db, user, project), [x.model_dump() for x in body.sorts], body.extra())


@router.post("/projects/{project_id}/records/values")
def column_values(project_id: uuid.UUID, body: ValuesIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    _, f, entry, _ = _entry(db, project.id, body.file_id)
    if f is None:
        return {"values": [], "distinct": 0}
    return lib.values(entry, body.q, [x.model_dump() for x in body.filters], body.col, body.find,
                      perm.can_upload(db, user, project), body.extra())


@router.post("/projects/{project_id}/records/find")
def find_cells(project_id: uuid.UUID, body: FindIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    _, f, entry, _ = _entry(db, project.id, body.file_id)
    if f is None:
        return {"total": 0, "hits": []}
    return lib.find(entry, body.q, [x.model_dump() for x in body.filters], [x.model_dump() for x in body.sorts], body.cols,
                    body.find, perm.can_upload(db, user, project), body.extra())


@router.post("/projects/{project_id}/records/select")
def select_cells(project_id: uuid.UUID, body: SelectIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    _, f, entry, _ = _entry(db, project.id, body.file_id)
    if f is None:
        return {"cells": 0, "rows": 0, "columns": 0, "records": 0, "filled": 0, "blank": 0, "unique": 0}
    return selected(db, user, entry, body, perm.can_upload(db, user, project), f.name, project.id)


# ---------------- saved filter views (each person's own) ----------------

SCOPE = "^(people|companies|firmographics|messages|records)$"
MAX_VIEWS = 30


class ViewIn(BaseModel):
    scope: str = Field(pattern=SCOPE)
    name: str = Field(min_length=1, max_length=60)
    state: dict


def _mine(db: Session, user: User, project_id, scope: str):
    return db.scalars(select(SavedView).where(SavedView.user_id == user.id, SavedView.project_id == project_id,
                                              SavedView.scope == scope).order_by(SavedView.name))


@router.get("/projects/{project_id}/views")
def list_views(project_id: uuid.UUID, scope: str = Query(pattern=SCOPE), user: User = Depends(current_user),
               db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    return [{"name": v.name, "state": v.state} for v in _mine(db, user, project.id, scope)]


@router.put("/projects/{project_id}/views")
def save_view(project_id: uuid.UUID, body: ViewIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Give the view a name")
    if len(json.dumps(body.state)) > 200_000:
        raise HTTPException(400, "This view has too many ticked values to save")
    row = db.get(SavedView, (user.id, project.id, body.scope, name))
    if row is None:
        if len(list(_mine(db, user, project.id, body.scope))) >= MAX_VIEWS:
            raise HTTPException(409, f"You can keep {MAX_VIEWS} views here. Delete one first.")
        db.add(SavedView(user_id=user.id, project_id=project.id, scope=body.scope, name=name, state=body.state))
    else:
        row.state = body.state
    db.commit()
    return {"ok": True}


@router.delete("/projects/{project_id}/views")
def delete_view(project_id: uuid.UUID, scope: str = Query(pattern=SCOPE), name: str = Query(max_length=60),
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    row = db.get(SavedView, (user.id, project.id, scope, name))
    if row is not None:
        db.delete(row)
        db.commit()
    return {"ok": True}
