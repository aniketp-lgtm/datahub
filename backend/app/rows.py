"""Spreadsheet rows: reading, normalising and fingerprinting (spreadsheets only)."""
import csv
import hashlib
import io
import re
from datetime import date, datetime

MAX_ROWS = 50_000
_ws = re.compile(r"\s+")
_ID_NAME = re.compile(r"(^|[^a-z])(id|code|ref|reference|number|no|key|sku|email|e-mail)([^a-z]|$)")


def display(cell) -> str:
    if cell is None:
        return ""
    if isinstance(cell, bool):
        return "true" if cell else "false"
    if isinstance(cell, float):
        return str(int(cell)) if cell.is_integer() else repr(round(cell, 10))
    if isinstance(cell, datetime):
        return cell.date().isoformat() if cell.time().isoformat() == "00:00:00" else cell.isoformat(sep=" ")
    if isinstance(cell, date):
        return cell.isoformat()
    return _ws.sub(" ", str(cell)).strip()


def norm(text: str) -> str:
    """Two cells are 'the same' when they match after this: case, spacing and number format ignored."""
    t = text.casefold()
    if re.fullmatch(r"-?\d+\.0+", t):
        t = t.split(".")[0]
    return t


def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8", "replace")).hexdigest()


class Sheet:
    def __init__(self, name: str, headers: list[str], rows: list[tuple[int, list[str]]]):
        self.name, self.headers, self.rows = name, headers, rows
        self.norm_headers = [norm(h) for h in headers]
        self.header_hash = _md5("|".join(sorted(self.norm_headers)))

    def unique_columns(self) -> list[int]:
        """Columns whose values are all filled in and all different: possible record identifiers.
        Columns that look like identifiers by name come first."""
        # Exact repeats of a whole row are ignored here: they are reported separately.
        rows = list({tuple(norm(c) for c in cells) for _, cells in self.rows})
        if len(rows) < 2:
            return []
        found = []
        for i in range(len(self.headers)):
            values = [r[i] for r in rows]
            if all(values) and len(set(values)) == len(values):
                found.append(i)
        return sorted(found, key=lambda i: (not _ID_NAME.search(self.norm_headers[i]), i))

    def row_hash(self, cells: list[str]) -> str:
        # Sorted by column name, so the same data with columns in another order still matches.
        return _md5("|".join(f"{h}={norm(c)}" for h, c in sorted(zip(self.norm_headers, cells))))


def _build(name: str, raw_rows) -> Sheet | None:
    headers, rows, width = None, [], 0
    for row_no, raw in raw_rows:
        cells = [display(c) for c in raw]
        while cells and cells[-1] == "":
            cells.pop()
        if not cells:
            continue
        if headers is None:
            headers = [c or f"column {i + 1}" for i, c in enumerate(cells)]
            seen = {}
            for i, h in enumerate(headers):  # repeated column names get a number
                n = seen.get(norm(h), 0)
                seen[norm(h)] = n + 1
                if n:
                    headers[i] = f"{h} ({n + 1})"
            width = len(headers)
            continue
        if len(cells) > width:
            headers += [f"column {i + 1}" for i in range(width, len(cells))]
            width = len(headers)
        rows.append((row_no, cells))
        if len(rows) >= MAX_ROWS:
            break
    if headers is None or not rows:
        return None
    rows = [(n, c + [""] * (width - len(c))) for n, c in rows]
    return Sheet(name, headers, rows)


def parse_sheets(filename: str, data: bytes) -> list[Sheet]:
    ext = filename.rsplit(".", 1)[-1].lower()
    sheets = []
    if ext == "csv":
        reader = csv.reader(io.StringIO(data.decode("utf-8-sig", errors="replace")))
        s = _build("Sheet", enumerate(reader, start=1))
        if s:
            sheets.append(s)
    else:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        budget = MAX_ROWS
        for ws in wb.worksheets:
            s = _build(ws.title, enumerate(ws.iter_rows(values_only=True), start=1))
            if s:
                s.rows = s.rows[:budget]
                budget -= len(s.rows)
                sheets.append(s)
            if budget <= 0:
                break
    return sheets
