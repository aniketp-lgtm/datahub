"""Around a linked sheet: who else has it open, comments, cell history, earlier versions, saved charts."""
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit, formulas, sheetlink, sheettrack
from .. import permissions as perm
from ..db import get_db
from ..models import SheetCellChange, SheetComment, SheetSnapshot, SheetView, User, now
from ..registers import RegisterError
from ..security import current_user
from .sheets import _link, _may_edit, _out, _short

router = APIRouter(prefix="/api", tags=["sheets"])

# Who has each sheet open. In memory: there is one server, and it matters for seconds only.
_here: dict[uuid.UUID, dict[uuid.UUID, tuple[float, str, str, str]]] = {}
AWAY_SECONDS = 15


class HereIn(BaseModel):
    tab: str = Field(default="", max_length=200)
    cell: str = Field(default="", max_length=12, pattern="^([A-Z]{1,3}[0-9]{1,7})?$")


@router.post("/files/{file_id}/sheet/here")
def here(file_id: uuid.UUID, body: HereIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Asked every few seconds by an open sheet. Never calls Google."""
    _, link = _link(db, user, file_id)
    seen = _here.setdefault(file_id, {})
    at = time.monotonic()
    seen[user.id] = (at, user.name, body.tab, body.cell)
    for key in [k for k, v in seen.items() if at - v[0] > AWAY_SECONDS]:
        del seen[key]
    open_ = db.execute(select(SheetComment.tab, SheetComment.row, SheetComment.col, func.count())
                       .where(SheetComment.file_id == file_id, SheetComment.resolved_at.is_(None))
                       .group_by(SheetComment.tab, SheetComment.row, SheetComment.col))
    return {"rev": link.rev, "people": [{"name": n, "tab": t, "cell": c} for k, (_, n, t, c) in seen.items() if k != user.id],
            "comments": [{"tab": t, "row": r, "col": c, "count": n} for t, r, c, n in open_]}


# ---------- comments ----------
class CommentIn(BaseModel):
    tab: str = Field(min_length=1, max_length=200)
    row: int = Field(ge=0, lt=sheetlink.MAX_ROWS)
    col: int = Field(ge=0, lt=sheetlink.MAX_COLS)
    text: str = Field(min_length=1, max_length=2000)


def _cell(link, tab: str, row: int, col: int) -> str:
    rows = next((t["rows"] for t in (link.data or {}).get("tabs", []) if t["title"] == tab), None)
    if rows is None:
        raise HTTPException(409, "That tab is no longer in the sheet.")
    return str(rows[row][col]) if row < len(rows) and col < len(rows[row]) else ""


@router.get("/files/{file_id}/sheet/comments")
def comments(file_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    f, _ = _link(db, user, file_id)
    may_remove = perm.can_upload(db, user, f.project)
    found = db.scalars(select(SheetComment).where(SheetComment.file_id == file_id).order_by(SheetComment.at.desc()).limit(500))
    return [{"id": c.id, "tab": c.tab, "row": c.row, "col": c.col, "text": c.text, "value": c.value, "who": c.user.name,
             "at": c.at, "resolved": c.resolved_at is not None, "can_resolve": may_remove or c.user_id == user.id} for c in found]


@router.post("/files/{file_id}/sheet/comments", status_code=201)
def add_comment(file_id: uuid.UUID, body: CommentIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    f, link = _link(db, user, file_id, to_edit=True)
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "Write something first")
    db.add(SheetComment(file_id=file_id, tab=body.tab, row=body.row, col=body.col, text=text, user_id=user.id,
                        value=_cell(link, body.tab, body.row, body.col)))
    audit.log(db, user, "Sheet comment added", project_id=f.project_id, file_id=f.id,
              detail=f"{f.name} · {body.tab}!{sheetlink.a1(body.row, body.col)}: {_short(text)}")
    db.commit()
    return {"ok": True}


@router.post("/files/{file_id}/sheet/comments/{comment_id}/resolve")
def resolve_comment(file_id: uuid.UUID, comment_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    f, _ = _link(db, user, file_id, to_edit=True)
    c = db.get(SheetComment, comment_id)
    if c is None or c.file_id != file_id:
        raise HTTPException(404, "Comment not found")
    if c.user_id != user.id and not perm.can_upload(db, user, f.project):
        raise perm.forbidden("Only its writer, or someone who can add files, can resolve this")
    c.resolved_at = now()
    audit.log(db, user, "Sheet comment resolved", project_id=f.project_id, file_id=f.id,
              detail=f"{f.name} · {c.tab}!{sheetlink.a1(c.row, c.col)}: {_short(c.text)}")
    db.commit()
    return {"ok": True}


# ---------- cell history ----------
@router.get("/files/{file_id}/sheet/history")
def history(file_id: uuid.UUID, tab: str, row: int, col: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _link(db, user, file_id)
    found = db.scalars(select(SheetCellChange).where(SheetCellChange.file_id == file_id, SheetCellChange.tab == tab,
                       SheetCellChange.row == row, SheetCellChange.col == col).order_by(SheetCellChange.id.desc()).limit(100))
    return [{"old": c.old, "new": c.new, "who": c.user.name, "at": c.at} for c in found]


# ---------- earlier versions ----------
@router.get("/files/{file_id}/sheet/versions")
def versions(file_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _link(db, user, file_id)
    found = db.scalars(select(SheetSnapshot).where(SheetSnapshot.file_id == file_id).order_by(SheetSnapshot.id.desc()))
    return [{"id": s.id, "at": s.at, "who": s.user.name, "why": s.why, "tabs": list(sheettrack.rows_of(s))} for s in found]


class RestoreIn(BaseModel):
    tab: str = Field(min_length=1, max_length=200)


@router.post("/files/{file_id}/sheet/versions/{version_id}/restore")
def restore(file_id: uuid.UUID, version_id: int, body: RestoreIn,
            user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Puts one tab's values and formulas back as they were. Formatting is left as it is."""
    f, _ = _link(db, user, file_id, to_edit=True)
    if not perm.can_upload(db, user, f.project):
        audit.log(db, user, "Refused: restore a sheet version", project_id=f.project_id, file_id=f.id)
        db.commit()
        raise perm.forbidden("You can change values, but not restore earlier versions")
    s = db.get(SheetSnapshot, version_id)
    if s is None or s.file_id != file_id:
        raise HTTPException(404, "Version not found")
    old = sheettrack.rows_of(s).get(body.tab)
    if old is None:
        raise HTTPException(409, "That version has no tab of this name.")
    link = sheetlink.lock(db, f.id, wait=True)
    try:
        client = sheetlink.make_client(link.sheet_id)
        current = client.raw().get(body.tab)
        if current is None:
            raise HTTPException(409, "That tab is no longer in the sheet.")
        held = {(r, c): v["formulaValue"] for r, line in enumerate(current["rows"]) for c, v in enumerate(line)
                if v and "formulaValue" in v}
        for r, line in enumerate(old):
            for c, v in enumerate(line):
                formula = (v or {}).get("formulaValue")
                if formula and held.get((r, c)) != formula and formulas.problem(formula):
                    raise HTTPException(409, f"Nothing was restored. {sheetlink.a1(r, c)} held a formula DataHub does not allow: "
                                             f"{formulas.problem(formula)}")
        sheettrack.snapshot(db, client, link, user, "before restoring an earlier version", always=True)
        client.put_back(body.tab, old)
    except (sheetlink.SheetError, RegisterError) as exc:
        raise HTTPException(502, str(exc))
    sheetlink.refresh(db, link, client)
    audit.log(db, user, "Sheet version restored", project_id=f.project_id, file_id=f.id,
              detail=f"{f.name} · tab “{body.tab}” put back to {s.at:%d %b %Y %H:%M} UTC")
    db.commit()
    return _out(db, user, f, link)


# ---------- charts and summary tables ----------
class ViewIn(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    tab: str = Field(min_length=1, max_length=200)
    kind: str = Field(pattern="^(column|bar|line|table)$")
    group: int = Field(ge=0, lt=sheetlink.MAX_COLS)
    value: int = Field(ge=0, lt=sheetlink.MAX_COLS)
    split: int | None = Field(default=None, ge=0, lt=sheetlink.MAX_COLS)
    agg: str = Field(pattern="^(count|sum|average|min|max)$")


@router.get("/files/{file_id}/sheet/views")
def views(file_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    f, _ = _link(db, user, file_id)
    may_remove = perm.can_upload(db, user, f.project)
    found = db.scalars(select(SheetView).where(SheetView.file_id == file_id).order_by(SheetView.at))
    return [{"id": v.id, "title": v.title, "tab": v.tab, **v.config, "can_delete": may_remove or v.user_id == user.id}
            for v in found]


@router.post("/files/{file_id}/sheet/views", status_code=201)
def add_view(file_id: uuid.UUID, body: ViewIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    f, _ = _link(db, user, file_id, to_edit=True)
    if db.scalar(select(func.count()).select_from(SheetView).where(SheetView.file_id == file_id)) >= 30:
        raise HTTPException(409, "This sheet has 30 charts and summaries already. Remove one first.")
    db.add(SheetView(file_id=file_id, title=body.title.strip() or "Summary", tab=body.tab, user_id=user.id,
                     config=body.model_dump(include={"kind", "group", "value", "split", "agg"})))
    audit.log(db, user, "Sheet chart saved", project_id=f.project_id, file_id=f.id, detail=f"{f.name} · {body.title}")
    db.commit()
    return {"ok": True}


@router.delete("/files/{file_id}/sheet/views/{view_id}")
def delete_view(file_id: uuid.UUID, view_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    f, _ = _link(db, user, file_id, to_edit=True)
    v = db.get(SheetView, view_id)
    if v is None or v.file_id != file_id:
        raise HTTPException(404, "Not found")
    if v.user_id != user.id and not perm.can_upload(db, user, f.project):
        raise perm.forbidden("Only whoever made it, or someone who can add files, can remove this")
    audit.log(db, user, "Sheet chart removed", project_id=f.project_id, file_id=f.id, detail=f"{f.name} · {v.title}")
    db.delete(v)
    db.commit()
    return {"ok": True}
