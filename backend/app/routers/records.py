"""Search a project's main list (the main tab of its spreadsheet): filters, sort and a record view."""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import permissions as perm
from .. import records as lib
from ..db import get_db
from ..models import File, SheetLink, User
from ..security import current_user
from ..storage import get_storage

router = APIRouter(prefix="/api", tags=["records"])


class FilterIn(BaseModel):
    col: int
    op: str = Field(pattern="^(in|range|dates|contains|empty|filled)$")
    values: list[str] = Field(default_factory=list, max_length=60)
    min: float | None = None
    max: float | None = None
    text: str = Field(default="", max_length=200)
    after: str = Field(default="", max_length=30)
    before: str = Field(default="", max_length=30)


class SortIn(BaseModel):
    col: int
    dir: str = Field(default="asc", pattern="^(asc|desc)$")


class SearchIn(BaseModel):
    file_id: uuid.UUID | None = None
    q: str = Field(default="", max_length=200)
    filters: list[FilterIn] = Field(default_factory=list, max_length=12)
    sort: SortIn | None = None
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)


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
                   columns=entry["columns"])
    return out


@router.post("/projects/{project_id}/records/search")
def run_search(project_id: uuid.UUID, body: SearchIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = perm.get_project(db, user, project_id)
    _, f, entry, _ = _entry(db, project.id, body.file_id)
    if f is None or entry["sheet"] is None:
        return {"total": 0, "rows": []}
    return lib.search(entry, body.q, [x.model_dump() for x in body.filters], body.sort.model_dump() if body.sort else None,
                      body.offset, body.limit, perm.can_upload(db, user, project))
