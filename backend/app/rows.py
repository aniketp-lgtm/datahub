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


class Table(list):
    """A tab as a list of rows (header first), remembering the group label above each column, if there was one."""
    groups: list[str] = []


class Sheet:
    def __init__(self, name: str, headers: list[str], rows: list[tuple[int, list[str]]], groups: list[str] | None = None):
        self.name, self.headers, self.rows = name, headers, rows
        self.groups = (groups or []) + [""] * (len(headers) - len(groups or []))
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


_URL = re.compile(r"https?://|www\.", re.I)
_EG = re.compile(r"^\s*(e\.?\s?g\.?|eg|example|ex)[\s.:,-]+", re.I)


def _header_like(cells: list[str]) -> bool:
    """Short labels, not sentences, links, numbers or examples."""
    filled = [c for c in cells if c]
    if not filled:
        return False
    if any(len(c) > 120 or _URL.search(c) or _EG.match(c) for c in filled):
        return False
    numbers = sum(1 for c in filled if re.fullmatch(r"[-+₹$€£]?[\d.,%\s]+", c))
    return numbers / len(filled) < 0.5 and len({norm(c) for c in filled}) == len(filled)


def _example_row(rows: list[tuple[int, list[str]]]) -> int | None:
    """The first row (of the top 30) in which several cells are examples ('e.g. …') rather than data."""
    return next((i for i, (_, cells) in enumerate(rows[:30]) if sum(bool(_EG.match(c)) for c in cells) >= 2), None)


def _find_header(rows: list[tuple[int, list[str]]], before: int | None = None) -> int | None:
    """Index of the row that holds the column names, or None when the sheet has no such row. The first row wins
    when it looks like one. Title lines, section labels and long text above the table are skipped."""
    if len(rows) < 2:
        return 0 if rows else None
    counts = sorted(sum(1 for c in cells if c) for _, cells in rows[1:12])
    ref = counts[len(counts) // 2]
    for i, (_, cells) in enumerate(rows[:before if before is not None else 30]):
        n = sum(1 for c in cells if c)
        if not _header_like(cells) or i == len(rows) - 1:
            continue
        if n >= (max(2, 0.3 * ref) if i == 0 else max(2, 0.6 * ref)) or ref <= 1:
            return i
    return None


_NUMBERISH = re.compile(r"[-+₹$€£]?[\d.,%\s]+")


def _band(cells: list[str], header: list[str]) -> list[str] | None:
    """A row just above the header that names groups of columns ('Primary data', 'Secondary data'): a few short labels
    spread over the width. Each label applies to the columns up to the next one. None when the row is not like that."""
    filled = [c for c in cells if c]
    if len(filled) < 2 or len({norm(c) for c in filled}) < 2:
        return None
    if len(filled) > 0.6 * max(1, sum(1 for h in header if h)):
        return None
    if any(len(c) > 60 or _URL.search(c) or _EG.match(c) or _NUMBERISH.fullmatch(c) for c in filled):
        return None
    out, cur = [], ""
    for i in range(len(header)):
        c = cells[i] if i < len(cells) else ""
        cur = c or cur
        out.append(cur)
    return out


def _lead(text: str) -> str:
    """'Institution / Campus Name, Bengaluru City University (BCU), …' -> 'Institution / Campus Name'."""
    return re.split(r"[,;\n]", text, maxsplit=1)[0].strip()[:60]


def _template_row(rows: list[tuple[int, list[str]]]) -> int | None:
    """A row near the top that describes the columns instead of holding data: most of its cells read
    'Field name, example, example'. The part before the first comma is the column's name."""
    for i, (_, cells) in enumerate(rows[:5]):
        filled = [c for c in cells if c]
        withcomma = [c for c in filled if "," in c and 1 <= len(_lead(c)) <= 60 and not _URL.match(_lead(c))]
        if len(withcomma) >= 3 and len(withcomma) >= 0.6 * len(filled):
            nxt = [c for c in (rows[i + 1][1] if i + 1 < len(rows) else []) if c]
            if not (nxt and sum("," in c for c in nxt) >= 0.6 * len(nxt)):  # data full of commas is not a description
                return i
    return None


def _example_name(text: str) -> str:
    """'e.g. Campus Type, University, Deemed University' -> 'Campus Type'."""
    t = _EG.sub("", text, count=1)
    return re.split(r"[,;:\n]| - | – ", t, maxsplit=1)[0].strip()[:60]


def _build(name: str, raw_rows) -> Sheet | None:
    rows, width = [], 0
    for row_no, raw in raw_rows:
        cells = [display(c) for c in raw]
        while cells and cells[-1] == "":
            cells.pop()
        if not cells:
            continue
        rows.append((row_no, cells))
        width = max(width, len(cells))
        if len(rows) >= MAX_ROWS + 31:
            break
    groups: list[str] = []
    tpl = _template_row(rows)
    eg = _example_row(rows)
    at = None if tpl is not None else _find_header(rows, eg)  # a header comes before the examples that explain it
    if tpl is not None:  # a row of "Field name, example, example" cells names the columns and is not a record
        headers = [(_lead(c) if "," in c else (c if len(c) <= 60 and not _URL.search(c) else "")) for c in rows[tpl][1]]
        headers += [""] * (width - len(headers))
        rows = rows[tpl + 1:]
    elif at is None:  # no row of column names: the columns are named from the examples, or numbered
        headers, rows = [""] * width, (rows[eg:] if eg is not None else rows)
    else:
        headers = rows[at][1] + [""] * (width - len(rows[at][1]))
        groups = (_band(rows[at - 1][1], headers) if at >= 1 else None) or []
        rows = rows[at + 1:]
    drop = set()
    for i, h in enumerate(headers):  # an empty column name is taken from an "e.g. …" example under it
        if h:
            continue
        for k, (row_no, cells) in enumerate(rows[:12]):
            if i < len(cells) and _EG.match(cells[i]) and _example_name(cells[i]):
                headers[i] = _example_name(cells[i])
                drop.add(k)
                break
    if drop:  # the example rows only explain the columns; they are not records
        rows = [r for k, r in enumerate(rows) if k not in drop and not (k < 12 and sum(bool(_EG.match(c)) for c in r[1]) >= 2)]
    headers = [h or f"column {i + 1}" for i, h in enumerate(headers)]
    seen = {}
    for i, h in enumerate(headers):  # repeated column names get a number
        n = seen.get(norm(h), 0)
        seen[norm(h)] = n + 1
        if n:
            headers[i] = f"{h} ({n + 1})"
    rows = rows[:MAX_ROWS]
    width = len(headers)
    out = []
    for row_no, cells in rows:
        if len(cells) > width:
            headers += [f"column {i + 1}" for i in range(width, len(cells))]
            width = len(headers)
        out.append((row_no, cells))
    if not out:
        return None
    return Sheet(name, headers, [(n, c + [""] * (width - len(c))) for n, c in out], groups)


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
