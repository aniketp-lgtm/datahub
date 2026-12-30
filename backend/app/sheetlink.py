"""Linked Google Sheets: a sheet that stays in Google, with a copy kept in DataHub.

Google is the master copy. The copy here is refreshed on a timer and before every edit; an edit made
in DataHub is written to Google first and only then to the copy, so the copy never holds anything
Google does not.

Several people at once:
  * Every edit is one cell and carries the value the person was looking at. If the cell holds
    something else by then (changed here or in Google), the edit is refused and the new value is
    returned. Edits to different cells never affect each other.
  * Edits to one sheet are handled one at a time by taking a lock on that sheet's single row in the
    database for the second or so an edit takes. Only one lock is ever held at a time, so two edits
    can never wait on each other in a circle: there is nothing to deadlock.
  * Refreshing never waits for that lock: if an edit or another refresh is in progress it is skipped.
"""
import hashlib
import io
import json
import re
import logging
import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import SessionLocal
from .models import File, Project, SheetLink, now
from . import sheetlook
from .registers import GoogleSheets, RegisterError, reads_last_minute
from .storage import get_storage

log = logging.getLogger("datahub.sheetlink")
MAX_ROWS, MAX_COLS, MAX_CELLS = 20_000, 200, 300_000
FRESH_SECONDS = 8          # a copy younger than this is not fetched again
AUTO_READS = 40            # automatic refreshes stop here each minute, leaving room for what people do
QUIET_SECONDS = 30         # the checks (search, duplicates, model, contacts) run once edits pause this long
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class SheetError(Exception):
    pass


def a1(row: int, col: int) -> str:
    letters, n = "", col + 1
    while n:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return f"{letters}{row + 1}"


def _ref(tab: str, cell: str = "") -> str:
    return "'" + tab.replace("'", "''") + "'" + (f"!{cell}" if cell else "")


class SheetClient(GoogleSheets):
    """The Google Sheets API calls a linked sheet needs."""

    def _grid(self, looks: bool = False, **params) -> dict:
        """Title, tabs, shown values and formulas in one request (one read of Google's limit)."""
        fields = ("properties.title,sheets(properties(title,sheetType,tabColorStyle),"
                  "data(rowData(values(formattedValue,userEnteredValue(formulaValue),effectiveValue(errorValue)))))")
        if looks:
            # one "data(...)" holding both the values and the looks
            fields = ("properties.title,sheets(properties(title,sheetType,tabColorStyle,gridProperties),"
                      "data(rowData(values(formattedValue,userEnteredValue(formulaValue),effectiveValue(errorValue),"
                      "effectiveFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment,wrapStrategy,borders),"
                      "dataValidation)),columnMetadata(pixelSize),rowMetadata(pixelSize)),merges,conditionalFormats(ranges))")
        return self._call("GET", "", params={"fields": fields, **params})

    def read(self, looks: bool = False) -> tuple[str, list[dict]]:
        """The whole sheet: title, and per tab the values as shown plus which cells hold formulas."""
        got = self._grid(looks=looks)
        tabs = []
        for sheet in got["sheets"]:
            if sheet["properties"].get("sheetType", "GRID") != "GRID":
                continue                                        # a chart on its own tab has no cells
            rows, formulas, errors = [], [], []
            for r, row in enumerate((sheet.get("data") or [{}])[0].get("rowData", [])):
                line = []
                for c, cell in enumerate(row.get("values", [])):
                    line.append(cell.get("formattedValue", ""))
                    if "formulaValue" in cell.get("userEnteredValue", {}):
                        formulas.append([r, c, cell["userEnteredValue"]["formulaValue"]])
                        error = cell.get("effectiveValue", {}).get("errorValue")
                        if error:
                            errors.append([r, c, error.get("message", "")])
                while line and line[-1] == "":                  # formatted but empty cells are not data
                    line.pop()
                rows.append(line)
            while rows and not rows[-1]:
                rows.pop()
            tab = {"title": sheet["properties"]["title"], "rows": rows, "formulas": formulas}
            rgb = sheet["properties"].get("tabColorStyle", {}).get("rgbColor")
            if errors:
                tab["errors"] = errors
            appearance = sheetlook.look(sheet) if looks else {}
            if appearance:
                tab["look"] = appearance
            if rgb is not None:
                tab["color"] = "#" + "".join(f"{round(rgb.get(k, 0) * 255):02x}" for k in ("red", "green", "blue"))
            tabs.append(tab)
        return got["properties"]["title"], tabs

    def cell(self, tab: str, row: int, col: int) -> tuple[str, bool]:
        """One cell as it is in Google right now: (value as shown, holds a formula)."""
        got = self._grid(ranges=_ref(tab, a1(row, col)))
        rows = (got["sheets"][0].get("data") or [{}])[0].get("rowData", [])
        cell = (rows[0].get("values") or [{}])[0] if rows else {}
        return cell.get("formattedValue", ""), "formulaValue" in cell.get("userEnteredValue", {})

    def set_cell(self, tab: str, row: int, col: int, value: str) -> None:
        self._call("PUT", f"/values/{_ref(tab, a1(row, col))}", params={"valueInputOption": "USER_ENTERED"},
                   json={"values": [[value]]})

    def set_block(self, tab: str, row: int, col: int, values: list[list[str]]) -> None:
        self._call("PUT", f"/values/{_ref(tab, a1(row, col))}", params={"valueInputOption": "USER_ENTERED"},
                   json={"values": values})

    def set_cells(self, tab: str, cells: list[tuple[int, int, str]]) -> None:
        """Separate cells, in one write."""
        self._call("POST", "/values:batchUpdate", json={"valueInputOption": "USER_ENTERED", "data": [
            {"range": _ref(tab, a1(r, c)), "values": [[v]]} for r, c, v in cells]})

    def raw(self) -> dict[str, dict]:
        """Every tab's cells exactly as entered (numbers as numbers, formulas as formulas), and the grid's size."""
        got = self._call("GET", "", params={"fields": "sheets(properties(sheetId,title,sheetType,gridProperties(rowCount,columnCount)),"
                                                      "data(rowData(values(userEnteredValue))))"})
        tabs = {}
        for sheet in got.get("sheets", []):
            p = sheet["properties"]
            if p.get("sheetType", "GRID") != "GRID":
                continue
            rows = [[c.get("userEnteredValue") for c in r.get("values", [])]
                    for r in (sheet.get("data") or [{}])[0].get("rowData", [])]
            for line in rows:
                while line and line[-1] is None:
                    line.pop()
            while rows and not rows[-1]:
                rows.pop()
            size = p.get("gridProperties", {})
            tabs[p["title"]] = {"id": p.get("sheetId", 0), "rows": rows,
                                "size": [size.get("rowCount", 1000), size.get("columnCount", 26)]}
        return tabs

    def put_back(self, tab: str, rows: list[list]) -> None:
        """Makes a tab's cells exactly these, clearing the rest. Formatting stays."""
        now_ = self.raw()[tab]
        height, width = now_["size"]
        need_h, need_w = len(rows), max((len(r) for r in rows), default=0)
        requests = []
        if need_h > height or need_w > width:
            requests.append({"updateSheetProperties": {"properties": {"sheetId": now_["id"], "gridProperties": {
                "rowCount": max(height, need_h), "columnCount": max(width, need_w)}},
                "fields": "gridProperties.rowCount,gridProperties.columnCount"}})
        cover_h = max(need_h, len(now_["rows"]))
        cover_w = max(need_w, max((len(r) for r in now_["rows"]), default=0))
        if not cover_h or not cover_w:
            return
        requests.append({"updateCells": {
            "range": {"sheetId": now_["id"], "startRowIndex": 0, "startColumnIndex": 0,
                      "endRowIndex": cover_h, "endColumnIndex": cover_w},
            "rows": [{"values": [{"userEnteredValue": v} if v else {} for v in line]} for line in rows],
            "fields": "userEnteredValue"}})
        self.change_layout(*requests)

    def change_layout(self, *requests: dict) -> None:
        """Changes to rows, columns, tabs or appearance, all or none. Google keeps formulas and formatting in step."""
        self._call("POST", ":batchUpdate", json={"requests": list(requests)})

    def append(self, tab: str, values: list[str]) -> None:
        # Google adds the row itself, so two people adding at once get two rows, never one over the other.
        self._call("POST", f"/values/{_ref(tab)}:append",
                   params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
                   json={"values": [values]})


def make_client(sheet_id: str):
    try:
        return SheetClient(sheet_id)
    except RegisterError as exc:
        raise SheetError(str(exc))


def check_value(value: str) -> str:
    """What may be typed into a cell from DataHub: plain values, never formulas."""
    value = value.strip()
    if len(value) > 5000:
        raise SheetError("That is too long for one cell (5,000 characters at most).")
    if value.startswith("=") or (value.startswith("+") and not value[1:].replace(".", "", 1).isdigit()):
        raise SheetError("Formulas cannot be entered from DataHub. Open the sheet in Google Sheets to edit formulas.")
    return value


def pasted_value(value: str) -> str:
    """A pasted cell. Anything Google could take for a formula, or a number whose leading zero it would drop,
    is stored as text (the apostrophe is not shown)."""
    value = value.strip()
    if len(value) > 5000:
        raise SheetError("A pasted cell is too long (5,000 characters at most).")
    number = re.fullmatch(r"-?(\d+|\d{1,3}(,\d{2,3})+)(\.\d+)?%?", value)
    if (value[:1] in ("=", "+", "@", "-") and not number) or re.match(r"0\d", value):
        return "'" + value
    return value


def _tidy(tabs: list[dict]) -> list[dict]:
    """Every row of a tab the same width, text only, within the size limits."""
    out, cells = [], 0
    for t in tabs:
        rows = [[("" if v is None else str(v)) for v in row[:MAX_COLS]] for row in t["rows"][:MAX_ROWS]]
        width = max((len(r) for r in rows), default=0)
        rows = [r + [""] * (width - len(r)) for r in rows]
        cells += width * len(rows)
        if cells > MAX_CELLS:
            raise SheetError("This sheet is too large to keep a copy of (more than 300,000 cells).")
        formulas = [f for f in t.get("formulas", []) if f[0] < len(rows) and f[1] < width]
        out.append({"title": t["title"], "rows": rows, "formulas": formulas,
                    **({"errors": t["errors"]} if t.get("errors") else {}),
                    **({"look": t["look"]} if t.get("look") else {}),
                    **({"color": t["color"]} if t.get("color") else {})})
    return out


def _hash(tabs: list[dict]) -> str:
    return hashlib.sha256(json.dumps(tabs, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def snapshot(tabs: list[dict]) -> bytes:
    """The copy as an .xlsx file: what search, preview, downloads and the checks read."""
    from openpyxl import Workbook
    wb = Workbook(write_only=True)
    for i, t in enumerate(tabs or [{"title": "Sheet1", "rows": []}]):
        ws = wb.create_sheet(title=(t["title"] or f"Sheet{i + 1}")[:31].translate({ord(c): "_" for c in "[]:*?/\\"}))
        for row in t["rows"]:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def store(link: SheetLink, f: File, tabs: list[dict]) -> bool:
    """Saves new content into the copy. Returns False when nothing changed."""
    digest = _hash(tabs)
    if digest == link.content_hash:
        return False
    data = snapshot(tabs)
    get_storage().put(f.storage_key, io.BytesIO(data))
    link.data, link.content_hash, link.rev, link.changed_at = {"tabs": tabs}, digest, link.rev + 1, now()
    f.size_bytes, f.updated_at = len(data), now()
    # Not the content's own checksum: a linked sheet is never "the identical file" of an upload.
    f.checksum = hashlib.sha256(f"gsheet:{link.sheet_id}:{digest}".encode()).hexdigest()
    for v in f.versions:
        v.size_bytes, v.checksum = f.size_bytes, f.checksum
    return True


def refresh(db: Session, link: SheetLink, client=None) -> bool:
    """Fetches the sheet from Google into the copy. The caller holds the lock on `link`."""
    try:
        size = sum(len(t["rows"]) * len(t["rows"][0]) for t in (link.data or {}).get("tabs", []) if t["rows"])
        title, tabs = (client or make_client(link.sheet_id)).read(looks=size <= sheetlook.LOOK_CELLS)
        changed = store(link, link.file, _tidy(tabs))
        link.title, link.last_error = title[:300], ""
    except (SheetError, RegisterError) as exc:
        link.last_error, changed = str(exc)[:500], False
    link.synced_at = now()
    return changed


def lock(db: Session, file_id: uuid.UUID, wait: bool) -> SheetLink | None:
    """The one lock an operation on a sheet takes. `wait=False` gives None when it is busy."""
    q = select(SheetLink).where(SheetLink.file_id == file_id)
    return db.scalar(q.with_for_update(skip_locked=not wait))


def refresh_if_stale(db: Session, file_id: uuid.UUID, force: bool = False) -> None:
    if not force and reads_last_minute() >= AUTO_READS:
        return                             # the copy stays as it is; its "last checked" time says so
    link = lock(db, file_id, wait=False)
    if link is None:                       # someone is editing or refreshing right now
        return
    if force or link.synced_at is None or now() - link.synced_at > timedelta(seconds=FRESH_SECONDS):
        refresh(db, link)
    db.commit()


def process_due(file_id: uuid.UUID, at_once: bool = False) -> bool:
    """Runs search indexing, duplicate checks, the model check and contacts on the copy,
    once its content has changed and has then stayed still for a moment."""
    from .processing import process_file
    with SessionLocal() as db:
        link = db.get(SheetLink, file_id)
        if link is None or link.file.deleted_at is not None or link.processed_rev == link.rev:
            return False
        if not at_once and now() - link.changed_at < timedelta(seconds=QUIET_SECONDS):
            return False
        rev = link.rev
    process_file(file_id, resync=True)
    with SessionLocal() as db:
        link = db.get(SheetLink, file_id)
        if link is not None:
            link.processed_rev = rev
            db.commit()
    return True


def sync_all(at_once: bool = False) -> None:
    """The timer: every linked sheet is refreshed, then checked again if it changed."""
    with SessionLocal() as db:
        ids = list(db.scalars(select(SheetLink.file_id).join(File, File.id == SheetLink.file_id)
                              .order_by(SheetLink.synced_at.asc().nulls_first())     # longest waiting first
                              .where(File.deleted_at.is_(None), File.project_id.in_(
                                  select(Project.id).where(Project.deleted_at.is_(None))))))
    if not get_settings().google_service_account_json and make_client is _real_make_client:
        return
    for file_id in ids:
        try:
            with SessionLocal() as db:
                refresh_if_stale(db, file_id)
            process_due(file_id, at_once)
        except Exception:
            log.exception("sheet sync failed for %s", file_id)


_real_make_client = make_client
