"""Around the master sheet: comments on a person or company, who else has it open, when it was rebuilt, and where a
record has moved to."""
import hashlib
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit, identity, records
from .. import master as lib
from .. import permissions as perm
from ..contacts import hide_contacts
from ..db import get_db
from ..models import Project, RecordComment, User, now
from ..security import current_user
from .records import SearchIn

router = APIRouter(prefix="/api", tags=["master sheet"])

VIEW = Query(default="people", pattern="^(people|companies|firmographics|messages)$")
PROJECTS = Query(max_length=8000)
MAX_OPEN = 5000      # open comments marked in the table
AWAY_SECONDS = 30
# Who has each project's master sheet open. In memory: there is one server, and it matters for seconds only.
_here: dict[uuid.UUID, dict[uuid.UUID, tuple[float, str]]] = {}


def kind_of(view: str) -> str:
    return "company" if view in ("companies", "firmographics") else "person"


def stamp(m, several: bool) -> str:
    """Changes when the master sheet is rebuilt. A combined one is rebuilt from memory without changing, so only what
    it was built from counts."""
    return m.signature if several else f"{m.signature}|{m.built_at.isoformat()}"


def opened(db: Session, user: User, projects: str):
    """The projects (each checked), their master sheet if there is one, and whether this person sees contact details."""
    from .master import _combined, _light, _meta
    ids = [x for x in projects.split(",") if x]
    if len(ids) > 1:
        ps, m, _, _, reveal = _combined(db, user, projects)
        return ps, m, reveal
    try:
        project = perm.get_project(db, user, uuid.UUID(ids[0]))
    except (ValueError, IndexError):
        raise HTTPException(400, "Choose the projects again")
    m = _light(db, project.id)
    _meta(db, m, project)          # asks for a rebuild when a spreadsheet has changed
    return [project], m, perm.can_upload(db, user, project)


def tables(m, view: str):
    """The view as built, and a reader of who each of its rows is about."""
    e = lib.entry(m, view)
    view = "people" if e["tab"] == "Master" else view
    return e, identity.people_reader(e, lib.entry(m, "people") if view == "messages" else e, view)


def open_comments(db: Session, ps: list[Project], kind: str) -> list[dict]:
    found = db.execute(select(RecordComment.strong, RecordComment.weak).where(
        RecordComment.project_id.in_([p.id for p in ps]), RecordComment.kind == kind, RecordComment.resolved_at.is_(None))
        .order_by(RecordComment.at.desc()).limit(MAX_OPEN))
    return [{"s": s, "w": w} for s, w in found]


def tagger(db: Session, ps: list[Project], m, view: str):
    """What a row of the search carries besides its cells: its open comments and a token to find it again."""
    _, read = tables(m, view)
    notes = open_comments(db, ps, kind_of(view))

    def tag(idx: int) -> dict:
        keys = read(idx)
        out = {"ref": identity.seal(keys)}
        if n := sum(identity.same(keys, c) for c in notes):
            out["notes"] = n
        return out

    return tag


def _record(m, view: str, row: int, built: str, several: bool):
    """Row `row` of the view the person is looking at, if it is still the same master sheet."""
    if m is None or built != stamp(m, several):
        raise HTTPException(409, "The master sheet has just been rebuilt. Try again in a moment.")
    e, read = tables(m, view)
    if not 1 <= row <= len(e["sheet"].rows):
        raise HTTPException(404, "Record not found")
    return e, read(row - 1)


def _projects_of(ps: list[Project], e: dict, row: int) -> list[Project]:
    """The chosen projects a row of a combined table came from."""
    at = next((c["i"] for c in e["columns"] if c["name"] == lib.PROJECT_COLUMN), None)
    named = [x.strip() for x in e["sheet"].rows[row - 1][1][at].split(";")] if len(ps) > 1 and at is not None else []
    return [p for p in ps if p.name in named] or ps


def _of_record(db: Session, ps: list[Project], kind: str, keys: dict):
    found = db.scalars(select(RecordComment).where(RecordComment.project_id.in_([p.id for p in ps]), RecordComment.kind == kind)
                       .order_by(RecordComment.at))
    return [c for c in found if identity.same(keys, {"s": c.strong, "w": c.weak})]


@router.get("/record-comments")
def comments(projects: str = PROJECTS, view: str = VIEW, row: int = Query(), built: str = Query(max_length=300),
             user: User = Depends(current_user), db: Session = Depends(get_db)):
    ps, m, reveal = opened(db, user, projects)
    e, keys = _record(m, view, row, built, len(ps) > 1)
    by_id = {p.id: p for p in ps}
    hide = (lambda x: x) if reveal else (lambda x: hide_contacts(x, digits=7))
    found = [{"id": c.id, "text": hide(c.text), "who": hide(c.user.name), "at": c.at, "project": by_id[c.project_id].name,
             "resolved": c.resolved_at is not None,
             "can_resolve": c.user_id == user.id or perm.can_upload(db, user, by_id[c.project_id])}
            for c in _of_record(db, ps, kind_of(view), keys)]
    return {"comments": found, "projects": [{"id": p.id, "name": p.name} for p in _projects_of(ps, e, row)]}


class CommentIn(BaseModel):
    row: int
    built: str = Field(max_length=300)
    text: str = Field(min_length=1, max_length=2000)
    project_id: uuid.UUID | None = None      # several projects in one table: the one the comment belongs to


@router.post("/record-comments", status_code=201)
def add_comment(body: CommentIn, projects: str = PROJECTS, view: str = VIEW, user: User = Depends(current_user),
                db: Session = Depends(get_db)):
    ps, m, _ = opened(db, user, projects)
    e, keys = _record(m, view, body.row, body.built, len(ps) > 1)
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "Write something first")
    if not (keys["s"] or keys["w"]):
        raise HTTPException(409, "This record has no name, company or contact detail to keep a comment on")
    cells = e["sheet"].rows[body.row - 1][1]
    mine = _projects_of(ps, e, body.row)
    project = next((p for p in mine if p.id == body.project_id), None) if body.project_id else mine[0]
    if project is None:
        raise HTTPException(400, "Choose one of the record's projects")
    cols = {c["name"]: c["i"] for c in e["columns"]}
    order = ("Company",) if kind_of(view) == "company" else ("Name", "Person", "Company")
    label = next((cells[cols[n]] for n in order if n in cols and cells[cols[n]]), "record")[:200]
    db.add(RecordComment(project_id=project.id, kind=kind_of(view), strong=keys["s"], weak=keys["w"], label=label,
                         text=text, user_id=user.id))
    audit.log(db, user, "Record comment added", project_id=project.id, detail=f"{label}: {text[:200]}")
    db.commit()
    return {"ok": True}


@router.post("/record-comments/{comment_id}/resolve")
def resolve_comment(comment_id: uuid.UUID, projects: str = PROJECTS, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    ids = [x for x in projects.split(",") if x]
    c = db.get(RecordComment, comment_id)
    if c is None or str(c.project_id) not in ids:
        raise HTTPException(404, "Comment not found")
    project = perm.get_project(db, user, c.project_id)
    if c.user_id != user.id and not perm.can_upload(db, user, project):
        raise perm.forbidden("Only its writer, or someone who can add files, can resolve this")
    if c.resolved_at is None:
        c.resolved_at, c.resolved_by = now(), user.id
        audit.log(db, user, "Record comment resolved", project_id=project.id, detail=f"{c.label}: {c.text[:200]}")
        db.commit()
    return {"ok": True}


@router.post("/master-here")
def here(projects: str = PROJECTS, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Asked every few seconds by an open master sheet: who else has it open, whether it was rebuilt, and whether
    the comments changed."""
    ps, m, reveal = opened(db, user, projects)
    at = time.monotonic()
    others: dict[uuid.UUID, str] = {}
    for p in ps:
        seen = _here.setdefault(p.id, {})
        seen[user.id] = (at, user.name)
        for key in [k for k, v in seen.items() if at - v[0] > AWAY_SECONDS]:
            del seen[key]
        others.update({k: v[1] for k, v in seen.items() if k != user.id})
    count, resolved, last = db.execute(select(func.count(), func.count(RecordComment.resolved_at), func.max(RecordComment.at))
                                       .where(RecordComment.project_id.in_([p.id for p in ps]))).one()
    return {"people": sorted(n if reveal else hide_contacts(n, digits=7) for n in others.values()),
            "stamp": stamp(m, len(ps) > 1) if m is not None else "",
            "comments": hashlib.md5(f"{count}|{resolved}|{last}".encode()).hexdigest()[:12]}


class LocateIn(SearchIn):
    ref: dict[str, list[str]]


@router.post("/master-locate")
def locate(body: LocateIn, projects: str = PROJECTS, view: str = VIEW, user: User = Depends(current_user),
           db: Session = Depends(get_db)):
    """Where a record now is in the person's search, filters, sorting and grouping. -1 when it is not listed."""
    from .master import _table
    ps, m, reveal = opened(db, user, projects)
    if m is None:
        return {"pos": -1}
    table = _table(m, view, reveal, body)
    _, read = tables(m, view)
    ref = {"s": body.ref.get("s", [])[:20], "w": body.ref.get("w", [])[:20]}
    pos = records.locate(table, body.q, [x.model_dump() for x in body.filters], [x.model_dump() for x in body.sorts],
                         reveal, body.extra(), lambda idx: identity.same(ref, identity.seal(read(idx))))
    return {"pos": pos}
