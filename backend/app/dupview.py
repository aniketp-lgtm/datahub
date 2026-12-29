"""Seeing a possible duplicate as sheets with the matching rows marked, and taking rows out of a file.

Rows are only ever removed because a person asked, only rows DataHub flagged, and always as a new version of
the file, so the earlier content stays in the version history."""
import csv
import io
import re
import zipfile

from .rows import Sheet, norm, parse_sheets

MAX_SHOWN = 1500  # rows sent per tab
AROUND = 2        # unmarked rows shown before and after a marked one


def _key(s: Sheet, cells: list[str]) -> tuple[str, str]:
    return s.header_hash, s.row_hash(cells)


def repeats(sheets: list[Sheet]) -> dict:
    """{(tab, row): mark} for rows repeated inside one file: the first copy stays, later ones are flagged."""
    first, marks = {}, {}
    for s in sheets:
        for no, cells in s.rows:
            k = _key(s, cells)
            if k not in first:
                first[k] = (s.name, no)
                continue
            tab, row = first[k]
            marks[(s.name, no)] = {"mark": "dup", "note": f"Same as row {row}" + ("" if tab == s.name else f" in “{tab}”"),
                                   "group": row if tab == s.name else no}
            marks.setdefault((tab, row), {"mark": "keep", "note": "Stays", "group": row})
    return marks


def shared(mine: list[Sheet], theirs: list[Sheet]) -> tuple[dict, dict]:
    """Rows that are identical in two files, marked on both sides."""
    a = {_key(s, c) for s in mine for _, c in s.rows}
    b = {_key(s, c) for s in theirs for _, c in s.rows}
    both = a & b
    return tuple({(s.name, no): {"mark": "same"} for s in sheets for no, c in s.rows if _key(s, c) in both}
                 for sheets in (mine, theirs))


def conflicts(mine: list[Sheet], theirs: list[Sheet]) -> list[dict]:
    """Same record, different values: matched on a column that identifies records in both files."""
    out, used = [], set()
    for a in mine:
        for b in theirs:
            if a.header_hash != b.header_hash:
                continue
            b_col = {h: i for i, h in enumerate(b.norm_headers)}
            b_unique = {b.norm_headers[i] for i in b.unique_columns()}
            key = next((i for i in a.unique_columns() if a.norm_headers[i] in b_unique), None)
            if key is None:
                continue
            b_key = b_col[a.norm_headers[key]]
            b_rows = {norm(cells[b_key]): (no, cells) for no, cells in b.rows}
            for no, cells in a.rows:
                hit = b_rows.get(norm(cells[key]))
                if hit is None or (a.name, no) in used:
                    continue
                other = [hit[1][b_col[h]] for h in a.norm_headers]  # in this file's column order
                diff = [i for i in range(len(a.headers)) if norm(cells[i]) != norm(other[i])]
                if diff:
                    used.add((a.name, no))
                    out.append({"headers": a.headers, "diff": diff,
                                "file": {"tab": a.name, "no": no, "cells": cells},
                                "other": {"tab": b.name, "no": hit[0], "cells": other}})
    return out


def tabs(sheets: list[Sheet], marks: dict, everything: bool) -> list[dict]:
    """The tabs that hold a marked row: repeats grouped with their first copy, other marked rows with a few around them,
    or the whole tab."""
    out = []
    for s in sheets:
        at = [i for i, (no, _) in enumerate(s.rows) if (s.name, no) in marks]
        if not at:
            continue
        grouped = any("group" in marks[(s.name, s.rows[i][0])] for i in at)
        if everything:
            wanted = range(len(s.rows))
        elif grouped:  # repeats: each first copy with its repeats right under it, nothing in between
            wanted = sorted(at, key=lambda i: (marks[(s.name, s.rows[i][0])]["group"], s.rows[i][0]))
        else:
            wanted = sorted({j for i in at for j in range(max(0, i - AROUND), min(len(s.rows), i + AROUND + 1))})
        rows = [{"no": s.rows[i][0], "cells": [c[:300] for c in s.rows[i][1]], "mark": "", "note": "",
                 **marks.get((s.name, s.rows[i][0]), {})} for i in list(wanted)[:MAX_SHOWN]]
        out.append({"name": s.name, "headers": s.headers, "total": len(s.rows), "rows": rows, "cut": len(wanted) > MAX_SHOWN,
                    "removable": sum(1 for i in at if marks[(s.name, s.rows[i][0])]["mark"] != "keep")})
    return out


def read(name: str, data: bytes) -> list[Sheet]:
    return parse_sheets(name, data)


def why_not(name: str, linked: bool) -> str:
    """Why rows cannot be removed from this file here. Empty when they can."""
    if linked:
        return "This is a linked Google Sheet. Delete the rows in Google Sheets and DataHub will pick up the change."
    if name.rsplit(".", 1)[-1].lower() not in ("csv", "xlsx", "xlsm"):
        return "Rows cannot be removed from this kind of file. Delete them in the original and upload it again."
    return ""


def warning(name: str, data: bytes) -> str:
    """What may not survive rewriting the file."""
    if not name.lower().endswith((".xlsx", ".xlsm")):
        return ""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            found = [word for folder, word in (("xl/charts/", "charts"), ("xl/media/", "pictures"), ("xl/pivotTables/", "pivot tables"))
                     if any(n.startswith(folder) for n in names)]
            for n in names:
                if n.startswith("xl/worksheets/") and n.endswith(".xml") and z.getinfo(n).file_size < 50 * 1024 * 1024 \
                        and re.search(rb"<f[ >]", z.read(n)):
                    found.append("formulas that refer to rows")
                    break
    except Exception:
        return ""
    return f"This file has {', '.join(found)}. They may not come through unchanged; check the new version." if found else ""


def without_rows(name: str, data: bytes, gone: set[tuple[str, int]]) -> bytes:
    """The file's content with the given (tab, row number) rows taken out."""
    if name.lower().endswith(".csv"):
        text = data.decode("utf-8-sig", errors="surrogateescape")
        drop = {no for _, no in gone}
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\r\n" if "\r\n" in text else "\n")
        writer.writerows(row for no, row in enumerate(csv.reader(io.StringIO(text, newline="")), start=1) if no not in drop)
        bom = b"\xef\xbb\xbf" if data.startswith(b"\xef\xbb\xbf") else b""
        return bom + out.getvalue().encode("utf-8", errors="surrogateescape")

    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(data), keep_vba=name.lower().endswith(".xlsm"))
    for ws in wb.worksheets:
        drop = sorted((no for tab, no in gone if tab == ws.title), reverse=True)
        if not drop:
            continue
        merged = [(r.min_row, r.max_row, r.min_col, r.max_col) for r in ws.merged_cells.ranges]
        for r in list(ws.merged_cells.ranges):
            ws.unmerge_cells(str(r))
        for no in drop:
            ws.delete_rows(no)
        for top, bottom, left, right in merged:  # merged blocks move up with their rows
            top2 = top - sum(1 for n in drop if n < top)
            bottom2 = bottom - sum(1 for n in drop if n <= bottom)
            if bottom2 >= top2 and (bottom2 > top2 or right > left):
                ws.merge_cells(start_row=top2, end_row=bottom2, start_column=left, end_column=right)
        for row in ws.iter_rows():
            for cell in row:
                if cell.hyperlink is not None:  # the link moved with its cell; its address inside the sheet must too
                    cell.hyperlink.ref = cell.coordinate
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
