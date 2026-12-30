"""Linked Google Sheets: link one into a project, read the copy, edit cells, add rows."""
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, sheetlink
from .. import formulas
from .. import sheetlook
from .. import sheettrack
from .. import permissions as perm
from ..sheetutil import service_account_email, sheet_id_from
from ..db import get_db
from ..models import File, FileVersion, SheetLink, User, now
from ..processing import process_file
from ..registers import RegisterError
from ..security import current_user
from .files import _folder_in, _get_file, _set_tags, file_out

router = APIRouter(prefix="/api", tags=["sheets"])


class LinkIn(BaseModel):
    url: str = Field(max_length=500)
    folder_id: uuid.UUID | None = None
    tags: str = ""


class CellIn(BaseModel):
    tab: str
    row: int = Field(ge=0, lt=sheetlink.MAX_ROWS)
    col: int = Field(ge=0, lt=sheetlink.MAX_COLS)
    expected: str          # what the person saw in the cell when they started typing
    value: str


class RowIn(BaseModel):
    tab: str
    values: list[str] = Field(max_length=sheetlink.MAX_COLS)


class PasteIn(BaseModel):
    tab: str
    row: int = Field(ge=0, lt=sheetlink.MAX_ROWS)
    col: int = Field(ge=0, lt=sheetlink.MAX_COLS)
    values: list[list[str]] = Field(min_length=1, max_length=1000)
    expected: list[list[str]] = Field(max_length=1000)   # what the person saw in those cells


class ChangeIn(BaseModel):
    row: int = Field(ge=0, lt=sheetlink.MAX_ROWS)
    col: int = Field(ge=0, lt=sheetlink.MAX_COLS)
    expected: str          # what the person saw there
    value: str


class EditIn(BaseModel):
    tab: str
    cells: list[ChangeIn] = Field(min_length=1, max_length=10000)


class LayoutIn(BaseModel):
    op: str = Field(pattern="^(insert_rows|delete_rows|move_rows|insert_cols|delete_cols|move_cols|"
                            "add_tab|delete_tab|rename_tab|copy_tab|move_tab|color_tab|" + "|".join(sheetlook.OPS) + ")$")
    rev: int                                  # the copy the person was looking at
    tab: str = ""
    index: int = Field(default=0, ge=0, lt=sheetlink.MAX_ROWS + 1)   # first row or column; a tab's new place
    count: int = Field(default=1, ge=1, le=sheetlink.MAX_ROWS)
    to: int = Field(default=0, ge=0, lt=sheetlink.MAX_ROWS + 1)      # moving: put before this one
    name: str = Field(default="", max_length=100)
    color: str = Field(default="", pattern="^(#[0-9a-fA-F]{6})?$")
    # a block of cells (from row `index`, `count` rows), for formatting and tidying
    col: int = Field(default=0, ge=0, lt=sheetlink.MAX_COLS)
    width: int = Field(default=1, ge=1, le=sheetlink.MAX_COLS)
    by: int = Field(default=0, ge=0, lt=sheetlink.MAX_COLS)       # sorting: the column, counted across the sheet
    bold: bool | None = None
    italic: bool | None = None
    underline: bool | None = None
    strikethrough: bool | None = None
    wrap: bool | None = None
    size: int = Field(default=0, ge=0, le=72)
    font: str = Field(default="", max_length=40)
    background: str = Field(default="", pattern="^(#[0-9a-fA-F]{6})?$")
    align: str = Field(default="", pattern="^(LEFT|CENTER|RIGHT)?$")
    valign: str = Field(default="", pattern="^(TOP|MIDDLE|BOTTOM)?$")
    number: str = Field(default="", pattern="^(plain|number|percent|currency|date|text)?$")
    values: list[str] = Field(default_factory=list, max_length=200)
    sizes: dict[int, int] = Field(default_factory=dict, max_length=1000)   # resizing: row or column -> pixels


def _layout_request(body: LayoutIn, ids: dict[str, int], tabs: list[dict]) -> tuple[dict, str]:
    """The request Google is sent, and the words for the audit log."""
    name = body.name.strip()
    if body.op in ("add_tab", "rename_tab", "copy_tab"):
        if not name:
            raise HTTPException(400, "Give the tab a name")
        if name.lower() in (t.lower() for t in ids if not (body.op == "rename_tab" and t == body.tab)):
            raise HTTPException(409, f"There is already a tab called “{name}”.")
    if body.op == "add_tab":
        return {"addSheet": {"properties": {"title": name}}}, f"tab “{name}” added"
    if body.tab not in ids:
        raise HTTPException(409, "That tab is no longer in the sheet.")
    sid = ids[body.tab]
    if body.op in sheetlook.OPS:
        return sheetlook.request(body.op, sid, body, next(t for t in tabs if t["title"] == body.tab))
    if body.op == "delete_tab":
        if len(tabs) < 2:
            raise HTTPException(400, "A sheet needs at least one tab")
        rows = next((len(t["rows"]) for t in tabs if t["title"] == body.tab), 0)
        return {"deleteSheet": {"sheetId": sid}}, f"tab “{body.tab}” deleted ({rows} rows)"
    if body.op == "copy_tab":
        return {"duplicateSheet": {"sourceSheetId": sid, "newSheetName": name}}, f"tab “{body.tab}” copied to “{name}”"

    def update(properties: dict, fields: str) -> dict:
        return {"updateSheetProperties": {"properties": {"sheetId": sid, **properties}, "fields": fields}}

    if body.op == "rename_tab":
        return update({"title": name}, "title"), f"tab “{body.tab}” renamed to “{name}”"
    if body.op == "move_tab":
        now_at = list(ids).index(body.tab)
        # Google counts the new place before the tab has left its old one
        return update({"index": body.index + (body.index > now_at)}, "index"), f"tab “{body.tab}” moved"
    if body.op == "color_tab":
        rgb = {k: int(body.color[i:i + 2], 16) / 255 for k, i in (("red", 1), ("green", 3), ("blue", 5))} if body.color else None
        return update({"tabColorStyle": {"rgbColor": rgb}} if rgb else {}, "tabColorStyle"), f"tab “{body.tab}” colour changed"

    if body.op.startswith(("insert_", "move_")) and body.count > 1000:
        raise HTTPException(400, "At most 1,000 at a time")
    what, kind = body.op.split("_")[0], "ROWS" if body.op.endswith("rows") else "COLUMNS"
    span = {"sheetId": sid, "dimension": kind, "startIndex": body.index, "endIndex": body.index + body.count}
    noun = f"{body.count} {'row' if kind == 'ROWS' else 'column'}{'s' if body.count > 1 else ''}"
    at = f"row {body.index + 1}" if kind == "ROWS" else f"column {sheetlink.a1(0, body.index)[:-1]}"
    if what == "insert":
        return {"insertDimension": {"range": span, "inheritFromBefore": body.index > 0}}, f"{body.tab}: {noun} inserted at {at}"
    if what == "delete":
        words = f"{body.tab}: {noun} deleted at {at}"
        if kind == "ROWS":      # what was lost, so it can be found again
            rows = next(t["rows"] for t in tabs if t["title"] == body.tab)[body.index:body.index + body.count]
            words += ": " + _short(" / ".join(" · ".join(v for v in r if v) for r in rows))
        return {"deleteDimension": {"range": span}}, words
    if body.index <= body.to <= body.index + body.count:
        raise HTTPException(400, "Nothing to move")
    return {"moveDimension": {"source": span, "destinationIndex": body.to}}, f"{body.tab}: {noun} moved from {at}"


def _short(text: str) -> str:
    return text if len(text) <= 80 else text[:77] + "…"


def _may_edit(db: Session, user: User, f: File) -> bool:
    """Anyone with access to the project may edit a linked sheet, View access included."""
    return perm.level(db, user, f.project) >= perm.MEMBER and not f.project.archived and f.deleted_at is None


def _link(db: Session, user: User, file_id: uuid.UUID, *, to_edit: bool = False) -> tuple[File, SheetLink]:
    f = _get_file(db, user, file_id)
    if f.link is None:
        raise HTTPException(404, "This file is not a linked Google Sheet")
    if to_edit and not _may_edit(db, user, f):
        raise perm.forbidden("This project is archived")
    return f, f.link


def _out(db: Session, user: User, f: File, link: SheetLink) -> dict:
    return {"title": link.title, "url": link.sheet_url if user.system_role == "admin" else "", "rev": link.rev, "synced_at": link.synced_at,
            "error": link.last_error, "tabs": (link.data or {}).get("tabs", []), "can_edit": _may_edit(db, user, f),
            "can_restructure": _may_edit(db, user, f) and perm.can_upload(db, user, f.project)}


@router.post("/projects/{project_id}/sheets", status_code=201)
def link_sheet(project_id: uuid.UUID, body: LinkIn, background: BackgroundTasks,
               user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Adds a Google Sheet to the project. The sheet stays in Google; DataHub keeps a copy of it."""
    project = perm.get_project(db, user, project_id)
    if not perm.can_upload(db, user, project):
        audit.log(db, user, "Refused: link a sheet", project_id=project.id)
        db.commit()
        raise perm.forbidden("You have view-only access to this project")
    if project.archived:
        raise HTTPException(409, "This project is archived")
    sheet_id = sheet_id_from(body.url)
    there = db.scalar(select(File).join(SheetLink, SheetLink.file_id == File.id).where(
        File.project_id == project.id, SheetLink.sheet_id == sheet_id, File.deleted_at.is_(None)))
    if there is not None:
        raise HTTPException(409, {"kind": "identical", "existing_file_id": str(there.id),
                                  "message": f"This sheet is already linked in the project as “{there.name}”."})
    try:
        client = sheetlink.make_client(sheet_id)
        title, tabs = client.read()
        if sum(len(t["rows"]) * len(t["rows"][0]) for t in sheetlink._tidy(tabs) if t["rows"]) <= sheetlook.LOOK_CELLS:
            title, tabs = client.read(looks=True)         # small enough to show with its formatting
        tabs = sheetlink._tidy(tabs)
    except (sheetlink.SheetError, RegisterError) as exc:
        raise HTTPException(400, str(exc))
    file_id = uuid.uuid4()
    key = f"projects/{project.id}/{file_id}/v1"
    name = (title.strip() or "Google Sheet").replace("/", "-")[:290] + ".xlsx"
    f = File(id=file_id, project_id=project.id, name=name, file_type="spreadsheet", mime_type=sheetlink.XLSX,
             size_bytes=0, checksum="", storage_key=key, uploaded_by=user.id,
             folder_id=_folder_in(db, project.id, body.folder_id))
    link = SheetLink(file_id=file_id, sheet_id=sheet_id, title=title[:300], rev=0, processed_rev=0,
                     sheet_url=f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit", synced_at=now())
    f.versions = [FileVersion(file_id=file_id, version_no=1, storage_key=key, size_bytes=0, checksum="",
                              uploaded_by=user.id)]
    f.link = link
    sheetlink.store(link, f, tabs)
    link.processed_rev = link.rev        # the first check runs right now, below
    db.add(f)
    _set_tags(db, f, body.tags.split(","))
    audit.log(db, user, "Google Sheet linked", project_id=project.id, file_id=f.id, detail=name)
    db.commit()
    background.add_task(process_file, f.id)
    return file_out(f, can_edit=True)


@router.get("/files/{file_id}/sheet")
def read_sheet(file_id: uuid.UUID, fresh: bool = False, user: User = Depends(current_user),
               db: Session = Depends(get_db)):
    """The copy. With `fresh`, it is first brought up to date from Google if it is more than a few seconds old."""
    f, link = _link(db, user, file_id)
    if fresh:
        sheetlink.refresh_if_stale(db, f.id)
        db.refresh(link)
    return _out(db, user, f, link)


@router.post("/files/{file_id}/sheet/refresh")
def refresh_sheet(file_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    f, link = _link(db, user, file_id)
    sheetlink.refresh_if_stale(db, f.id, force=True)
    db.refresh(link)
    return _out(db, user, f, link)


@router.post("/files/{file_id}/sheet/cells")
def edit_cell(file_id: uuid.UUID, body: CellIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Changes one cell, in Google first and then in the copy.
    Refused with 409 when the cell no longer holds what the person was looking at."""
    f, _ = _link(db, user, file_id, to_edit=True)
    try:
        value = sheetlink.check_value(body.value)
    except sheetlink.SheetError as exc:
        raise HTTPException(400, str(exc))
    link = sheetlink.lock(db, f.id, wait=True)       # one edit at a time per sheet
    tab = next((t for t in link.data.get("tabs", []) if t["title"] == body.tab), None)
    if tab is None or body.row >= len(tab["rows"]) or body.col >= len(tab["rows"][body.row]):
        raise HTTPException(409, {"kind": "moved", "message": "The sheet has changed shape. Refresh and try again."})
    try:
        client = sheetlink.make_client(link.sheet_id)
        current, is_formula = client.cell(body.tab, body.row, body.col)
        if is_formula:
            raise HTTPException(409, {"kind": "formula", "current": current,
                                      "message": "This cell holds a formula. Edit it in Google Sheets."})
        if current != body.expected:
            _put(link, f, body, current)
            db.commit()
            raise HTTPException(409, {"kind": "changed", "current": current,
                                      "message": "Someone changed this cell while you were editing it."})
        if current == value:
            return {"rev": link.rev, "value": current}
        sheettrack.snapshot(db, client, link, user, "before editing")
        client.set_cell(body.tab, body.row, body.col, value)
        shown, _ = client.cell(body.tab, body.row, body.col)   # as Google now shows it (e.g. 1000 -> 1,000)
    except (sheetlink.SheetError, RegisterError) as exc:
        raise HTTPException(502, str(exc))
    _put(link, f, body, shown)
    sheettrack.changed(db, f.id, user, body.tab, [(body.row, body.col, current, value)])
    audit.log(db, user, "Sheet cell edited", project_id=f.project_id, file_id=f.id,
              detail=f"{f.name} · {body.tab}!{sheetlink.a1(body.row, body.col)}: “{_short(current)}” → “{_short(shown)}”")
    db.commit()
    return {"rev": link.rev, "value": shown}


def _put(link: SheetLink, f: File, body: CellIn, value: str) -> None:
    tabs = [dict(t, rows=[list(r) for r in t["rows"]]) for t in link.data["tabs"]]
    next(t for t in tabs if t["title"] == body.tab)["rows"][body.row][body.col] = value
    sheetlink.store(link, f, tabs)


@router.post("/files/{file_id}/sheet/rows", status_code=201)
def add_row(file_id: uuid.UUID, body: RowIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Adds a row at the bottom of a tab."""
    f, _ = _link(db, user, file_id, to_edit=True)
    try:
        values = [sheetlink.check_value(v) for v in body.values]
    except sheetlink.SheetError as exc:
        raise HTTPException(400, str(exc))
    if not any(values):
        raise HTTPException(400, "The row is empty")
    link = sheetlink.lock(db, f.id, wait=True)
    if all(t["title"] != body.tab for t in link.data.get("tabs", [])):
        raise HTTPException(409, {"kind": "moved", "message": "That tab is no longer in the sheet. Refresh and try again."})
    try:
        client = sheetlink.make_client(link.sheet_id)
        sheettrack.snapshot(db, client, link, user, "before editing")
        client.append(body.tab, values)
    except (sheetlink.SheetError, RegisterError) as exc:
        raise HTTPException(502, str(exc))
    sheetlink.refresh(db, link, client)
    audit.log(db, user, "Sheet row added", project_id=f.project_id, file_id=f.id,
              detail=f"{f.name} · {body.tab}: {_short(' · '.join(v for v in values if v))}")
    db.commit()
    return _out(db, user, f, link)


@router.post("/files/{file_id}/sheet/paste")
def paste_block(file_id: uuid.UUID, body: PasteIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Pastes a block of cells. Nothing is written if a target cell holds a formula or has changed since it was seen."""
    f, _ = _link(db, user, file_id, to_edit=True)
    width = len(body.values[0])
    if not width or any(len(r) != width for r in body.values) or [len(r) for r in body.expected] != [width] * len(body.values):
        raise HTTPException(400, "The pasted cells are not a block")
    if len(body.values) * width > 10000 or body.row + len(body.values) > sheetlink.MAX_ROWS or body.col + width > sheetlink.MAX_COLS:
        raise HTTPException(400, "That is too much to paste here")
    try:
        values = [[sheetlink.pasted_value(v) for v in r] for r in body.values]
    except sheetlink.SheetError as exc:
        raise HTTPException(400, str(exc))
    link = sheetlink.lock(db, f.id, wait=True)
    try:
        client = sheetlink.make_client(link.sheet_id)
        tab = next((t for t in client.read()[1] if t["title"] == body.tab), None)
        if tab is None:
            raise HTTPException(409, {"kind": "moved", "message": "That tab is no longer in the sheet. Refresh and try again."})
        formulas = {(f[0], f[1]) for f in tab["formulas"]}
        rows = tab["rows"]
        for i, line in enumerate(body.expected):
            for j, seen in enumerate(line):
                r, c = body.row + i, body.col + j
                if (r, c) in formulas:
                    raise HTTPException(409, {"kind": "formula", "message": f"{sheetlink.a1(r, c)} holds a formula. Nothing was pasted."})
                if (str(rows[r][c]) if r < len(rows) and c < len(rows[r]) else "") != seen:
                    raise HTTPException(409, {"kind": "changed", "message": f"{sheetlink.a1(r, c)} was changed by someone else. Nothing was pasted: check and paste again."})
        sheettrack.snapshot(db, client, link, user, "before a paste")
        client.set_block(body.tab, body.row, body.col, values)
    except (sheetlink.SheetError, RegisterError) as exc:
        raise HTTPException(502, str(exc))
    sheettrack.changed(db, f.id, user, body.tab, [(body.row + i, body.col + j, body.expected[i][j], v)
                                                  for i, line in enumerate(body.values) for j, v in enumerate(line)])
    sheetlink.refresh(db, link, client)
    audit.log(db, user, "Cells pasted into sheet", project_id=f.project_id, file_id=f.id,
              detail=f"{f.name} · {body.tab}!{sheetlink.a1(body.row, body.col)}: {len(values)} × {width} cells")
    db.commit()
    return _out(db, user, f, link)


@router.post("/files/{file_id}/sheet/edit")
def edit_cells(file_id: uuid.UUID, body: EditIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Changes any set of cells in one tab. Nothing is written if one holds a formula or has changed since it was seen."""
    f, _ = _link(db, user, file_id, to_edit=True)
    try:
        writes = []
        for c in body.cells:
            if c.value.startswith("="):
                why = formulas.problem(c.value)
                if why:
                    audit.log(db, user, "Refused: formula", project_id=f.project_id, file_id=f.id, detail=_short(c.value))
                    db.commit()
                    raise HTTPException(400, why)
                writes.append((c.row, c.col, c.value))
            else:
                writes.append((c.row, c.col, sheetlink.pasted_value(c.value)))
    except sheetlink.SheetError as exc:
        raise HTTPException(400, str(exc))
    link = sheetlink.lock(db, f.id, wait=True)
    try:
        client = sheetlink.make_client(link.sheet_id)
        tab = next((t for t in client.read()[1] if t["title"] == body.tab), None)
        if tab is None:
            raise HTTPException(409, {"kind": "moved", "message": "That tab is no longer in the sheet. Refresh and try again."})
        held = {(x[0], x[1]): x[2] for x in tab["formulas"]}    # a formula cell is compared by its formula, not its result
        rows = tab["rows"]
        for c in body.cells:
            where = sheetlink.a1(c.row, c.col)
            shown = str(rows[c.row][c.col]) if c.row < len(rows) and c.col < len(rows[c.row]) else ""
            if held.get((c.row, c.col), shown) != c.expected:
                raise HTTPException(409, {"kind": "changed", "message": f"{where} was changed by someone else, so your change was not saved. The sheet now shows theirs."})
        sheettrack.snapshot(db, client, link, user, "before editing")
        client.set_cells(body.tab, writes)
    except (sheetlink.SheetError, RegisterError) as exc:
        raise HTTPException(502, str(exc))
    sheettrack.changed(db, f.id, user, body.tab, [(c.row, c.col, c.expected, c.value) for c in body.cells])
    sheetlink.refresh(db, link, client)
    first = body.cells[0]
    at = f"{f.name} · {body.tab}!{sheetlink.a1(first.row, first.col)}"
    if len(body.cells) == 1:
        audit.log(db, user, "Sheet cell edited", project_id=f.project_id, file_id=f.id,
                  detail=f"{at}: “{_short(first.expected)}” → “{_short(first.value)}”")
    else:
        audit.log(db, user, "Sheet cells edited", project_id=f.project_id, file_id=f.id,
                  detail=f"{at} and {len(body.cells) - 1} more")
    db.commit()
    return _out(db, user, f, link)


@router.post("/files/{file_id}/sheet/layout")
def change_layout(file_id: uuid.UUID, body: LayoutIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Rows, columns and tabs. Only for people who may add files to the project (view-only people may change
    values but not remove rows or tabs). Refused if the sheet changed since the person saw it."""
    f, _ = _link(db, user, file_id, to_edit=True)
    if not perm.can_upload(db, user, f.project):
        audit.log(db, user, "Refused: change sheet layout", project_id=f.project_id, file_id=f.id)
        db.commit()
        raise perm.forbidden("You can change values, but not rows, columns or tabs")
    link = sheetlink.lock(db, f.id, wait=True)
    try:
        client = sheetlink.make_client(link.sheet_id)
        sheetlink.refresh(db, link, client)
        # sizes and frozen rows can't destroy anything, so they need not wait for the newest copy
        if link.rev != body.rev and body.op not in ("resize", "autofit", "freeze"):
            db.commit()                        # keep the newer copy, so the person can look and try again
            raise HTTPException(409, "The sheet changed while you were looking at it. Nothing was done: check and try again.")
        request, words = _layout_request(body, client.tabs(), link.data["tabs"])
        if body.op.startswith("delete_") or body.op in ("sort", "dedupe", "split", "merge", "clear_all"):
            sheettrack.snapshot(db, client, link, user, f"before: {words}", always=True)
        client.change_layout(*(request if isinstance(request, list) else [request]))
        sheettrack.follow(db, f.id, body)
    except (sheetlink.SheetError, RegisterError) as exc:
        raise HTTPException(502, str(exc))
    sheetlink.refresh(db, link, client)
    audit.log(db, user, "Sheet layout changed", project_id=f.project_id, file_id=f.id, detail=f"{f.name} · {words}")
    db.commit()
    return _out(db, user, f, link)


@router.get("/sheets/info")
def info(user: User = Depends(current_user)):
    """What a person needs to know to link a sheet: the account to share it with."""
    return {"service_account_email": service_account_email()}
