"""Record search: filters built from a project's client model, applied to the rows of its mapped spreadsheets.

The model holds definitions only. The values are read from the spreadsheets themselves when someone searches
(they are not copied into the database). Parsed sheets are kept in memory for a short while, per file version."""
import re
import threading
from collections import OrderedDict
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clientmodel as cm
from .models import File, FileMapping
from .rows import norm, parse_sheets
from .storage import get_storage

MAX_FILES = 60
SHOWN = 6  # variables shown on each result besides the key ones
_cache: OrderedDict = OrderedDict()
_lock = threading.Lock()


def _load(f: File, mapping: FileMapping) -> list[dict]:
    """Rows of one mapped spreadsheet as {sheet, row, values: {variable: text}, text}."""
    key = (f.id, f.updated_at, mapping.updated_at)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    with get_storage().open(f.storage_key) as src:
        sheets = {s.name: s for s in parse_sheets(f.name, src.read())}
    out = []
    for info in mapping.detail.get("sheets", []):
        s = sheets.get(info["sheet"])
        if s is None:
            continue
        cols = {c["column"]: c["variable"] for c in info["columns"] if c["variable"]}
        idx = {i: cols[h] for i, h in enumerate(s.headers) if h in cols}
        for row_no, cells in s.rows:
            out.append({"sheet": s.name, "row": row_no, "values": {v: cells[i] for i, v in idx.items()},
                        "text": " ".join(cells).casefold()})
    with _lock:
        _cache[key] = out
        while len(_cache) > 40:
            _cache.popitem(last=False)
    return out


def _date(text: str) -> date | None:
    for fmt in cm._DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    return None


def _yes(text: str) -> bool | None:
    n = norm(text)
    if n in cm._YES - {""}:
        return True
    return False if n in cm._NO else None


def _passes(v: dict, want: dict, text: str) -> bool:
    t = v["type"]
    if t == "choice":
        chosen = {norm(x) for x in want.get("any", [])}
        return not chosen or norm(text) in chosen
    if t in ("number", "integer"):
        lo, hi = want.get("min"), want.get("max")
        if lo is None and hi is None:
            return True
        n = cm._number(text)
        return n is not None and (lo is None or n >= lo) and (hi is None or n <= hi)
    if t == "date":
        lo, hi = want.get("from"), want.get("to")
        if not lo and not hi:
            return True
        d = _date(text)
        if d is None:
            return False
        try:
            return (not lo or d >= date.fromisoformat(lo)) and (not hi or d <= date.fromisoformat(hi))
        except ValueError:
            return False
    if t == "yes/no":
        w = want.get("is")
        return w not in ("yes", "no") or _yes(text) == (w == "yes")
    needle = str(want.get("contains", "")).strip().casefold()
    return not needle or needle in text.casefold()


def active(v: dict, want: dict) -> bool:
    t = v["type"]
    if t == "choice":
        return bool(want.get("any"))
    if t in ("number", "integer"):
        return want.get("min") is not None or want.get("max") is not None
    if t == "date":
        return bool(want.get("from") or want.get("to"))
    if t == "yes/no":
        return want.get("is") in ("yes", "no")
    return bool(str(want.get("contains", "")).strip())


def search(db: Session, project_id, q: str, filters: dict, page: int, page_size: int = 25) -> dict:
    model = cm.current(db, project_id)
    if model is None:
        return {"model": None}
    variables = {v["name"]: v for v in model.variables}
    chosen = {n: w for n, w in (filters or {}).items() if n in variables and isinstance(w, dict) and active(variables[n], w)}
    files = db.scalars(select(File).where(File.project_id == project_id, File.file_type == "spreadsheet",
                                          File.status == "ready", File.deleted_at.is_(None))
                       .order_by(File.updated_at.desc())).all()
    maps = {m.file_id: m for m in db.scalars(select(FileMapping).where(FileMapping.project_id == project_id))}
    for f in files[:MAX_FILES]:  # a file checked by older matching rules is matched again first
        m = maps.get(f.id)
        if m is not None and m.detail.get("matching") != cm.MATCHING:
            cm.map_file(db, f)
            db.commit()
            maps[f.id] = db.get(FileMapping, f.id)
    maps = {k: v for k, v in maps.items() if v is not None}
    usable = [f for f in files if f.id in maps]  # columns not matched yet are simply not searchable
    review = [f for f in usable if maps[f.id].status == "needs_review"]
    skipped = [f for f in files if f.id not in maps]
    q = q.strip().casefold()
    counts = {n: {} for n, v in variables.items() if v["type"] == "choice"}
    hits, total_rows, unreadable = [], 0, []
    for f in usable[:MAX_FILES]:
        try:
            rows = _load(f, maps[f.id])
        except Exception:
            unreadable.append({"id": f.id, "name": f.name})
            continue
        for r in rows:
            total_rows += 1
            if q and q not in r["text"]:
                continue
            failed = [n for n, w in chosen.items() if not _passes(variables[n], w, r["values"].get(n, ""))]
            if len(failed) <= 1:
                for n, c in counts.items():  # counts ignore the variable's own filter, so options stay visible
                    if not failed or failed == [n]:
                        val = r["values"].get(n, "")
                        if val:
                            c[val] = c.get(val, 0) + 1
            if not failed:
                hits.append((f, r))
    start = (max(page, 1) - 1) * page_size
    shown = list(variables)[:SHOWN + 1]  # the model is already ordered by importance
    results = [{"file_id": f.id, "file": f.name, "sheet": r["sheet"], "row": r["row"],
                "values": {n: r["values"].get(n, "") for n in shown}} for f, r in hits[start:start + page_size]]
    facets = []
    for n, v in variables.items():
        facets.append({"name": n, "label": v["label"] or n, "type": v["type"], "unit": v["unit"], "min": v["min"],
                       "max": v["max"], "key": v["key"],
                       "options": ([{"value": a, "count": counts[n].get(a, 0)} for a in v["allowed"]]
                                   if v["type"] == "choice" else [])})
    return {"model": {"version_no": model.version_no}, "facets": facets, "columns": shown,
            "labels": {n: variables[n]["label"] or n for n in shown},
            "total": len(hits), "records_searched": total_rows, "page": page, "page_size": page_size,
            "results": results,
            "files": {"searched": min(len(usable), MAX_FILES) - len(unreadable), "unreadable": unreadable, "needs_review": [{"id": f.id, "name": f.name} for f in review],
                      "not_checked": len(skipped), "too_many": max(0, len(usable) - MAX_FILES)}}
