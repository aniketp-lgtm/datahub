"""Search the main list of a project's spreadsheet: reading it, describing its columns, filtering and sorting."""
import re
import threading
from collections import OrderedDict
from datetime import date, datetime

from . import sheetutil as cm
from .contacts import mask_email, mask_phone
from .rows import Sheet, norm, parse_sheets

MAX_CHOICES = 25
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_COL = re.compile(r"\b(phone|mobile|tel|telephone|contact number|whatsapp)\b")
_EMAIL_COL = re.compile(r"e-?mail")
_cache: "OrderedDict[tuple, dict]" = OrderedDict()
_lock = threading.Lock()


def _main_sheet(sheets: list[Sheet]) -> tuple[Sheet, list[str], dict[str, str]]:
    """The tab that holds the main list, found from the content of the tabs; the names of the others; every tab's role."""
    roles, _ = cm.classify_tabs([(s.name, [s.headers] + [c for _, c in s.rows]) for s in sheets])
    main = next((s for s in sheets if roles.get(s.name) == "master"), None) or max(sheets, key=lambda s: len(s.rows))
    return main, [s.name for s in sheets if s is not main], roles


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


_GENERIC = re.compile(r"^column \d+$", re.I)
_PHONE = re.compile(r"^\+?[\d][\d\s().-]{6,}$")


def _guess_name(values: list[str]) -> str:
    """A name for a column that has no header, from what is in it."""
    if not values:
        return "Empty column"
    share = lambda test: sum(1 for v in values if test(v)) / len(values)
    if share(lambda v: bool(_EMAIL.match(v))) >= 0.6:
        return "Email"
    if share(lambda v: "linkedin.com" in v.lower()) >= 0.6:
        return "LinkedIn URL"
    if share(lambda v: bool(re.match(r"^(https?://|www\.)", v, re.I))) >= 0.6:
        return "Website"
    if len(values) >= 3 and share(lambda v: parse_date(v) is not None) >= 0.8:
        return "Date"
    if share(lambda v: bool(_PHONE.match(v))) >= 0.6:
        return "Phone"
    if len(values) >= 3 and all(cm._number(v) is not None for v in values):
        return "Number"
    if sum(len(v) for v in values) / len(values) > 80:
        return "Notes"
    return f"Unnamed (e.g. {values[0][:18]})"


def display_names(sheet: Sheet) -> list[str]:
    """The headers as the person sees them: a column the sheet left unnamed ('column 7') is named after what it holds."""
    used = {norm(h) for h in sheet.headers if not _GENERIC.match(h.strip())}
    out = []
    for i, h in enumerate(sheet.headers):
        if not _GENERIC.match(h.strip()):
            out.append(h)
            continue
        base = _guess_name([c[i] for _, c in sheet.rows[:300] if c[i]])
        name, n = base, 2
        while norm(name) in used:
            name, n = f"{base} ({n})", n + 1
        used.add(norm(name))
        out.append(name)
    return out


def _describe(sheet: Sheet) -> list[dict]:
    out = []
    names = display_names(sheet)
    for i, name in enumerate(names):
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


_DATE_FORMATS = ("%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%d-%b-%Y", "%d-%b-%y")


def parse_date(text: str) -> date | None:
    """ISO dates, day-first dates (12/09/2026, as written in India) and dates with a month name."""
    t = re.sub(r"^(\d{1,2})(st|nd|rd|th)\b", r"\1", (text or "").strip())  # "26th Feb 2026"
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", t)
    try:
        if m:
            return date(int(m[1]), int(m[2]), int(m[3]))
        m = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2}|\d{4})$", t)
        if m:
            y = int(m[3])
            return date(y + 2000 if y < 100 else y, int(m[2]), int(m[1]))
    except ValueError:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    return None


def _entity_columns(headers: list[str]) -> list[int]:
    return [i for i, h in enumerate(headers) if cm._ENTITY.search(norm(h)) and "linkedin" not in norm(h)]


def _row_keys(cells: list[str], entities: list[int]) -> tuple[set[str], set[str]]:
    """Who a row is about: its LinkedIn pages and its company names."""
    li = {m.group(1).rstrip("/").lower() for c in cells if (m := cm._LI.search(c))}
    names = {norm(cells[i]) for i in entities if i < len(cells) and len(norm(cells[i])) >= 3 and not norm(cells[i]).isdigit()}
    return li, names


def _link_activity(main: Sheet, tabs: list[Sheet]) -> tuple[list[dict], list[dict], dict]:
    """Turns each activity tab into columns of the main list: how many rows it has for the company, and, for its columns
    with a few set values or with dates, which values and dates those rows hold. The tab's rows are tied to the main
    list by LinkedIn page first, then by company name."""
    by_li: dict[str, list[int]] = {}
    by_name: dict[str, list[int]] = {}
    ents = _entity_columns(main.headers)
    for idx, (_, cells) in enumerate(main.rows):
        li, names = _row_keys(cells, ents)
        for k in li:
            by_li.setdefault(k, []).append(idx)
        for k in names:
            by_name.setdefault(k, []).append(idx)
    n, base = len(main.rows), len(main.headers)
    columns, report, virtual = [], [], {}
    for t in tabs:
        t_ents = _entity_columns(t.headers)
        li_cols = [i for i, h in enumerate(t.headers) if "linkedin" in norm(h)]
        if not t_ents and not li_cols:
            report.append({"tab": t.name, "rows": len(t.rows), "linked": 0, "note": "no company column was found, so it is not linked"})
            continue
        links: list[list[int]] = []
        for _, cells in t.rows:
            li, names = _row_keys(cells, t_ents)
            hit = sorted({x for k in li for x in by_li.get(k, [])}) or sorted({x for k in names for x in by_name.get(k, [])})
            links.append(hit)
        linked = sum(1 for h in links if h)
        report.append({"tab": t.name, "rows": len(t.rows), "linked": linked,
                       "note": "" if linked else "none of its companies are in the main list"})
        if not linked:
            continue
        counts = [0] * n
        for hit in links:
            for x in hit:
                counts[x] += 1
        k = base + len(columns)
        columns.append({"i": k, "name": f"{t.name}: number of rows", "group": t.name, "kind": "number", "activity": True,
                        "filled": round(sum(1 for c in counts if c) / max(n, 1), 2), "sensitive": False,
                        "min": 0, "max": max(counts)})
        virtual[k] = {"shown": [str(c) for c in counts], "nums": [float(c) for c in counts]}
        skip = set(t_ents) | set(li_cols)
        for j, h in enumerate(t.headers):
            if j in skip or _EMAIL_COL.search(norm(h)) or _PHONE_COL.search(norm(h)):
                continue
            vals = [c[j] for _, c in t.rows if c[j]]
            if len(vals) < 3:
                continue
            dates = [parse_date(v) for v in vals]
            if sum(d is not None for d in dates) >= 0.8 * len(vals):
                kind = "date"
            else:
                kind = _kind(vals, h)
                if kind != "choice":
                    continue  # long notes and free text are not filters
            k = base + len(columns)
            per: list[list[str]] = [[] for _ in range(n)]
            for (_, cells), hit in zip(t.rows, links):
                if cells[j]:
                    for x in hit:
                        per[x].append(cells[j])
            col = {"i": k, "name": f"{t.name}: {h}", "group": t.name, "kind": kind, "activity": True,
                   "filled": round(sum(1 for p in per if p) / max(n, 1), 2), "sensitive": False}
            if kind == "date":
                ds = [[d for v in p if (d := parse_date(v))] for p in per]
                every = [d for row in ds for d in row]
                if not every:
                    continue  # none of the rows tied to the main list has a date: nothing to filter on
                col["min"], col["max"] = min(every).isoformat(), max(every).isoformat()
                virtual[k] = {"shown": [max(r).isoformat() if r else "" for r in ds], "dates": ds}
            else:
                seen: dict[str, str] = {}
                for p in per:
                    for v in p:
                        seen.setdefault(norm(v), v)
                col["values"] = sorted(seen.values(), key=str.casefold)
                virtual[k] = {"shown": [", ".join(dict.fromkeys(p)) for p in per], "sets": [{norm(v) for v in p} for p in per]}
            columns.append(col)
    return columns, report, virtual


def load(file, data_reader) -> dict:
    """The parsed main list of a file, kept in memory until the file changes."""
    key = (file.id, file.storage_key, file.updated_at.isoformat(), file.size_bytes)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    sheets = parse_sheets(file.name, data_reader())
    if not sheets:
        entry = {"sheet": None, "tab": "", "others": [], "columns": [], "nums": {}, "activity": [], "virtual": {}}
    else:
        main, others, roles = _main_sheet(sheets)
        columns = _describe(main)
        entry = {"sheet": main, "tab": main.name, "others": others, "columns": columns, "activity": [], "virtual": {},
                 "nums": {c["i"]: [cm._number(cells[c["i"]]) if cells[c["i"]] else None for _, cells in main.rows]
                          for c in columns if c["kind"] == "number"}}
        try:
            extra, report, virtual = _link_activity(main, [x for x in sheets if roles.get(x.name) == "activity" and x is not main])
        except Exception:  # the main list can still be searched without the activity filters
            extra, report, virtual = [], [{"tab": "", "rows": 0, "linked": 0, "note": "the activity tabs could not be read, so they are not used as filters"}], {}
        entry["columns"] = columns + extra
        entry["activity"], entry["virtual"] = report, virtual
        for c in extra:
            if c["kind"] == "number":
                entry["nums"][c["i"]] = virtual[c["i"]]["nums"]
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


def _text(entry: dict, idx: int, c: dict) -> str:
    v = entry["virtual"].get(c["i"])
    return v["shown"][idx] if v else entry["sheet"].rows[idx][1][c["i"]]


def _matches(entry: dict, idx: int, c: dict, f: dict) -> bool:
    op, cell = f.get("op"), _text(entry, idx, c)
    v = entry["virtual"].get(c["i"])
    if op == "in":
        vals = {norm(x) for x in f.get("values", [])}
        if not vals:
            return True
        return bool(v["sets"][idx] & vals) if v and "sets" in v else norm(cell) in vals
    if op == "range":
        n = entry["nums"].get(c["i"], [None] * len(entry["sheet"].rows))[idx] if c["kind"] == "number" else None
        lo, hi = f.get("min"), f.get("max")
        return n is not None and (lo is None or n >= lo) and (hi is None or n <= hi)
    if op == "dates":
        lo, hi = parse_date(f.get("after", "")), parse_date(f.get("before", ""))
        return bool(v) and "dates" in v and any((lo is None or d >= lo) and (hi is None or d <= hi) for d in v["dates"][idx])
    if op == "contains":
        t = norm(str(f.get("text", "")).strip())
        return not t or t in norm(cell)
    if op == "empty":
        return not cell
    if op == "filled":
        return bool(cell)
    return True


def search(entry: dict, q: str, filters: list[dict], sort: dict | None, offset: int, limit: int, reveal: bool) -> dict:
    sheet: Sheet = entry["sheet"]
    cols = entry["columns"]
    if sheet is None:
        return {"total": 0, "rows": []}
    usable = [c for c in cols if reveal or not c["sensitive"]]  # what cannot be shown cannot be searched either
    own = [c for c in usable if not c.get("activity")]
    words = [norm(w) for w in q.split() if w.strip()]
    keep = []
    for idx, (_, cells) in enumerate(sheet.rows):
        if words:
            text = norm(" ".join(cells[c["i"]] for c in own))
            if not all(w in text for w in words):
                continue
        ok = True
        for f in filters:
            c = next((x for x in usable if x["i"] == f.get("col")), None)
            if c is not None and not _matches(entry, idx, c, f):
                ok = False
                break
        if ok:
            keep.append(idx)
    c = next((x for x in usable if sort and x["i"] == sort.get("col")), None)
    if c is not None:
        desc = sort.get("dir") == "desc"
        v = entry["virtual"].get(c["i"])
        nums = entry["nums"].get(c["i"]) if c["kind"] == "number" else None
        if c["kind"] == "date" and v:
            order = [max(d).toordinal() if d else None for d in v["dates"]]
        elif nums is not None:
            order = nums
        else:
            order = [norm(_text(entry, x, c)) or None for x in range(len(sheet.rows))]
        blank = [x for x in keep if order[x] is None]
        rest = [x for x in keep if order[x] is not None]
        rest.sort(key=lambda x: order[x], reverse=desc)
        keep = rest + blank  # empty cells last, whichever way it is sorted
    page = keep[offset:offset + limit]
    def hits(x: int) -> list[int]:  # the columns of this row where a searched word was found
        if not words:
            return []
        cells = sheet.rows[x][1]
        return [c["i"] for c in own if any(w in norm(cells[c["i"]]) for w in words)]
    return {"total": len(keep), "rows": [
        {"row": sheet.rows[x][0], "cells": [_show(c, _text(entry, x, c), reveal) for c in cols], "hits": hits(x)} for x in page]}
