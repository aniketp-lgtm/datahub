"""Search the main list of a project's spreadsheet: reading it, describing its columns, filtering and sorting."""
import re
import threading
from collections import OrderedDict

from . import clientmodel as cm
from .contacts import mask_email, mask_phone
from .rows import Sheet, norm, parse_sheets

MAX_CHOICES = 25
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_COL = re.compile(r"\b(phone|mobile|tel|telephone|contact number|whatsapp)\b")
_EMAIL_COL = re.compile(r"e-?mail")
_cache: "OrderedDict[tuple, dict]" = OrderedDict()
_lock = threading.Lock()


def _main_sheet(sheets: list[Sheet]) -> tuple[Sheet, list[str]]:
    """The tab that holds the main list, found from the content of the tabs; the names of the others."""
    roles, _ = cm.classify_tabs([(s.name, [s.headers] + [c for _, c in s.rows]) for s in sheets])
    main = next((s for s in sheets if roles.get(s.name) == "master"), None) or max(sheets, key=lambda s: len(s.rows))
    return main, [s.name for s in sheets if s is not main]


def _kind(values: list[str], name: str) -> str:
    if not values:
        return "text"
    if cm._AS_TEXT.search(norm(name)) or cm._ID.search(norm(name)):
        return "text"
    distinct = {norm(v) for v in values}
    if len(values) >= 3 and all(cm._number(v) is not None for v in values):
        return "number"
    if 2 <= len(distinct) <= MAX_CHOICES and len(values) >= 2 * len(distinct):
        return "choice"
    return "text"


def _describe(sheet: Sheet) -> list[dict]:
    out = []
    for i, name in enumerate(sheet.headers):
        values = [c[i] for _, c in sheet.rows if c[i]]
        n = norm(name)
        sensitive = bool(_EMAIL_COL.search(n) or _PHONE_COL.search(n)) or \
            (len(values) >= 3 and sum(bool(_EMAIL.match(v)) for v in values[:200]) >= 0.6 * min(len(values), 200))
        kind = "text" if sensitive else _kind(values, name)
        col = {"i": i, "name": name, "group": sheet.groups[i] if i < len(sheet.groups) else "", "kind": kind,
               "filled": round(len(values) / max(len(sheet.rows), 1), 2), "sensitive": sensitive}
        if kind == "choice":
            col["values"] = sorted({v for v in values}, key=str.casefold)
            seen = {}
            for v in col["values"]:
                seen.setdefault(norm(v), v)
            col["values"] = list(seen.values())
        if kind == "number":
            nums = [cm._number(v) for v in values]
            col["min"], col["max"] = min(nums), max(nums)
        out.append(col)
    return out


def load(file, data_reader) -> dict:
    """The parsed main list of a file, kept in memory until the file changes."""
    key = (file.id, file.storage_key, file.updated_at.isoformat(), file.size_bytes)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    sheets = parse_sheets(file.name, data_reader())
    if not sheets:
        entry = {"sheet": None, "tab": "", "others": [], "columns": [], "nums": {}}
    else:
        main, others = _main_sheet(sheets)
        entry = {"sheet": main, "tab": main.name, "others": others, "columns": _describe(main)}
        entry["nums"] = {c["i"]: [cm._number(cells[c["i"]]) if cells[c["i"]] else None for _, cells in main.rows]
                         for c in entry["columns"] if c["kind"] == "number"}
    with _lock:
        _cache[key] = entry
        while len(_cache) > 3:
            _cache.popitem(last=False)
    return entry


def _show(col: dict, value: str, reveal: bool) -> str:
    if reveal or not value or not col["sensitive"]:
        return value
    if _EMAIL.match(value):
        return mask_email(value)
    return mask_phone(value) if re.search(r"\d", value) else value


def search(entry: dict, q: str, filters: list[dict], sort: dict | None, offset: int, limit: int, reveal: bool) -> dict:
    sheet: Sheet = entry["sheet"]
    cols = entry["columns"]
    if sheet is None:
        return {"total": 0, "rows": []}
    usable = [c for c in cols if reveal or not c["sensitive"]]  # what cannot be shown cannot be searched either
    words = [norm(w) for w in q.split() if w.strip()]
    keep = []
    for idx, (row_no, cells) in enumerate(sheet.rows):
        if words:
            text = norm(" ".join(cells[c["i"]] for c in usable))
            if not all(w in text for w in words):
                continue
        ok = True
        for f in filters:
            c = next((x for x in usable if x["i"] == f.get("col")), None)
            if c is None:
                continue
            cell = cells[c["i"]]
            op = f.get("op")
            if op == "in":
                vals = {norm(v) for v in f.get("values", [])}
                ok = norm(cell) in vals if vals else True
            elif op == "range":
                n = entry["nums"].get(c["i"], [None] * len(sheet.rows))[idx] if c["kind"] == "number" else None
                lo, hi = f.get("min"), f.get("max")
                ok = n is not None and (lo is None or n >= lo) and (hi is None or n <= hi)
            elif op == "contains":
                t = norm(str(f.get("text", "")).strip())
                ok = not t or t in norm(cell)
            elif op == "empty":
                ok = not cell
            elif op == "filled":
                ok = bool(cell)
            if not ok:
                break
        if ok:
            keep.append(idx)
    if sort and any(c["i"] == sort.get("col") for c in usable):
        i, desc = sort["col"], sort.get("dir") == "desc"
        numeric = next(c for c in usable if c["i"] == i)["kind"] == "number"
        nums = entry["nums"].get(i) if numeric else None
        def key(idx):
            cell = sheet.rows[idx][1][i]
            return (nums[idx] if numeric and nums[idx] is not None else 0) if numeric else norm(cell)
        blank = [x for x in keep if (sheet.rows[x][1][i] == "" or (numeric and nums[x] is None))]
        rest = [x for x in keep if x not in set(blank)]
        rest.sort(key=key, reverse=desc)
        keep = rest + blank  # empty cells last, whichever way it is sorted
    page = keep[offset:offset + limit]
    return {"total": len(keep), "rows": [
        {"row": sheet.rows[x][0], "cells": [_show(c, sheet.rows[x][1][c["i"]], reveal) for c in cols]} for x in page]}
