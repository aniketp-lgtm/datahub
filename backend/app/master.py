"""The master sheet of a project: every spreadsheet and tab of the project merged into one view-only table.

Columns with different names are matched by meaning (Name / Prospects / Contact person are all the person's name),
repeated rows are merged into one, and every message is kept in full and listed under its prospect. The original
spreadsheets are never touched."""
import hashlib
import io
import logging
import re
import threading
import uuid

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from . import clientmodel as cm
from .config import get_settings
from .models import File, MasterSheet, now
from .records import parse_date
from .rows import Sheet, norm, parse_sheets
from .storage import get_storage

log = logging.getLogger("datahub.master")

PERSON = [("name", "Name"), ("title", "Job title"), ("email", "Email"), ("phone", "Phone"), ("person_li", "LinkedIn (person)")]
FIRM = [("company", "Company"), ("company_li", "LinkedIn (company)"), ("website", "Website"), ("industry", "Industry / type"),
        ("location", "Location"), ("revenue", "Revenue"), ("size", "Size"), ("score", "Score")]
LABEL = dict(PERSON + FIRM + [("message", "Message"), ("msg_date", "Message date"), ("status", "Status")])
MAX_OTHER = 40

_COMPANY = re.compile(r"\b(company|companies|institution|institute|campus|organi[sz]ation|org|account|firm|business|school|college|"
                      r"university|employer|client|brand|startup)\b")
_NAME = re.compile(r"\b(name|names|prospect|prospects|contact|contacts|person|people|lead|leads|poc|spoc|decision maker|candidate)\b")
_TITLE = re.compile(r"\b(title|designation|role|position|occupation|job|profession)\b")
_PHONE = re.compile(r"\b(phone|mobile|tel|telephone|whatsapp|cell|contact number)\b")
_MSG = re.compile(r"\b(message|messages|msg|template|pitch|body|conversation|reply|response|follow ?up|outreach|inmail|dm)\b")
_STATUS = re.compile(r"\b(status|stage|outcome|disposition|interest|result|sentiment)\b")
_DATE = re.compile(r"\b(date|sent|contacted|replied|called|reached|on|when|time|scheduled)\b")
_INDUSTRY = re.compile(r"\b(industry|sector|vertical|category|type|segment)\b")
_LOCATION = re.compile(r"\b(location|hq|headquarters?|city|state|region|country|address|place|geography|district)\b")
_REVENUE = re.compile(r"\b(revenue|turnover|arr|sales)\b")
_SIZE = re.compile(r"\b(employees?|headcount|team size|size|strength|students?|members?)\b")
_SCORE = re.compile(r"\b(score|scoring|rating|icp|intent|priority|fit)\b")
_SERIAL = re.compile(r"^(s\.? ?no\.?|sr\.? ?no\.?|serial( no\.?)?|#|no\.?|sl\.? ?no\.?)$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_URL = re.compile(r"^(https?://|www\.)", re.I)
_PERSON = re.compile(r"^[A-Za-z][A-Za-z.'’-]*( [A-Za-z][A-Za-z.'’-]*){0,3}$")
_FIRM_WORDS = re.compile(r"\b(ltd|limited|pvt|private|inc|llp|llc|corp|company|technologies|solutions|services|university|college|school|"
                         r"institute|academy|group|industries|systems|bank|hospital|foundation|trust|enterprises|labs|ventures|"
                         r"consulting|association|campus|international|public|residential)\b", re.I)


def _share(values: list[str], test) -> float:
    return sum(1 for v in values if test(v)) / len(values) if values else 0.0


def _person_like(values: list[str]) -> bool:
    ok = [v for v in values if len(v) <= 40 and _PERSON.match(v) and not _FIRM_WORDS.search(v)]
    return bool(values) and len(ok) / len(values) >= 0.6 and sum(len(v.split()) for v in ok) / max(len(ok), 1) >= 1.4


def detect(header: str, values: list[str]) -> str | None:
    """What a column holds, from its header and its values. None when it matches no standard field."""
    h = norm(header)
    vals = values[:300]
    avg = sum(len(v) for v in vals) / len(vals) if vals else 0
    if vals:
        if _share(vals, lambda v: "linkedin.com" in v.lower()) >= 0.6:
            return "person_li" if _share(vals, lambda v: "/in/" in v.lower()) >= 0.5 else "company_li"
        if _share(vals, lambda v: bool(_EMAIL.match(v))) >= 0.6:
            return "email"
        if _share(vals, lambda v: bool(_URL.match(v))) >= 0.6:
            return "website"
    if _STATUS.search(h) and avg <= 40:
        return "status"
    if _MSG.search(h):
        return "message" if avg >= 20 else "status"
    if _PHONE.search(h) and _share(vals, lambda v: sum(c.isdigit() for c in v) >= 7) >= 0.5:
        return "phone"
    if _TITLE.search(h):
        return "title"
    if _INDUSTRY.search(h):
        return "industry"
    if _COMPANY.search(h):
        return "company"
    if _NAME.search(h):
        if _person_like(vals):
            return "name"
        return "name" if re.search(r"\b(prospect|prospects|contact|contacts|person|people|lead|leads|poc|spoc|candidate)\b", h) \
            else "company"
    if _LOCATION.search(h):
        return "location"
    if _REVENUE.search(h):
        return "revenue"
    if _SIZE.search(h):
        return "size"
    if _SCORE.search(h) and _share(vals, lambda v: cm._number(v) is not None) >= 0.6:
        return "score"
    if len(vals) >= 3 and _share(vals, lambda v: parse_date(v) is not None) >= 0.8:
        return "date"
    return None


def _day(v: str) -> str:
    d = parse_date(v)
    return d.isoformat() if d else v


def _digits(v: str) -> str:
    return re.sub(r"\D", "", v)[-10:]


def _li_path(v: str) -> str:
    m = cm._LI.search(v or "")
    return m.group(1).rstrip("/").lower() if m else ""


def _read_sources(db: Session, project_id) -> tuple[list[dict], list[dict], list[str]]:
    """Every row of every usable tab of the project's spreadsheets, with its columns matched to standard fields."""
    rows: list[dict] = []
    mapping: list[dict] = []
    notes: list[str] = []
    files = db.scalars(select(File).where(File.project_id == project_id, File.file_type == "spreadsheet", File.status == "ready",
                                          File.deleted_at.is_(None), File.extraction_failed.is_(False)).order_by(File.name))
    for f in files:
        try:
            with get_storage().open(f.storage_key) as src:
                sheets = parse_sheets(f.name, src.read())
        except Exception:
            notes.append(f"“{f.name}” could not be read (it may be gone from the test setup's temporary storage)")
            continue
        roles, _ = cm.classify_tabs([(s.name, [s.headers] + [c for _, c in s.rows]) for s in sheets]) if sheets else ({}, [])
        for s in sheets:
            if roles.get(s.name) == "reference":
                mapping.append({"file": f.name, "tab": s.name, "column": "(whole tab)", "field": "", "group": "Skipped",
                                "note": "not a table of records"})
                continue
            kinds, taken = [], set()
            for i, h in enumerate(s.headers):
                if _SERIAL.match(norm(h)):
                    kinds.append("skip")
                    continue
                k = detect(h, [c[i] for _, c in s.rows if c[i]])
                if k and k != "date" and k in taken:
                    k = None  # a second column of the same kind keeps its own name
                if k and k != "date":
                    taken.add(k)
                kinds.append(k)
            has_msg = bool({"message", "status"} & taken)
            for i, k in enumerate(kinds):
                if k == "date":
                    kinds[i] = "msg_date" if has_msg and _DATE.search(norm(s.headers[i])) and "msg_date" not in taken else None
                    if kinds[i]:
                        taken.add("msg_date")
            for i, h in enumerate(s.headers):
                k = kinds[i]
                group = "Skipped" if k == "skip" else "Person" if k in dict(PERSON) else "Firmographics" if k in dict(FIRM) else \
                    "Messages" if k in ("message", "msg_date", "status") else "Other"
                mapping.append({"file": f.name, "tab": s.name, "column": h, "field": LABEL.get(k, "") if k and k != "skip" else "",
                                "group": group, "note": "serial number, left out" if k == "skip" else ""})
            for row_no, cells in s.rows:
                fields, other = {}, {}
                for i, k in enumerate(kinds):
                    v = cells[i].strip()
                    if not v or k == "skip":
                        continue
                    if k:
                        fields[k] = _day(v) if k == "msg_date" else v
                    else:
                        other[s.headers[i]] = v
                if fields or other:
                    rows.append({"file": f.name, "tab": s.name, "row": row_no, "fields": fields, "other": other})
    return rows, mapping, notes


class _Union:
    def __init__(self, n: int):
        self.p = list(range(n))

    def find(self, x: int) -> int:
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def join(self, a: int, b: int) -> None:
        self.p[self.find(a)] = self.find(b)


def _keys(r: dict, grain: str) -> list[str]:
    f = r["fields"]
    name, company = norm(f.get("name", "")), norm(f.get("company", ""))
    keys: list[str] = []
    if grain == "person":
        if f.get("person_li"):
            keys.append("pli:" + _li_path(f["person_li"]))
        if f.get("email"):
            keys.append("em:" + f["email"].lower())
        if len(_digits(f.get("phone", ""))) >= 8:
            keys.append("ph:" + _digits(f["phone"]))
        if name and company:
            keys.append(f"np:{name}|{company}")
        elif not name and company:
            keys.append("co:" + company)  # company-level rows (no person named) are merged among themselves
    else:
        if f.get("company_li"):
            keys.append("cli:" + _li_path(f["company_li"]))
        if company:
            keys.append("co:" + company)
    return [k for k in keys if not k.endswith(":")]


def build_data(db: Session, project_id) -> dict:
    rows, mapping, notes = _read_sources(db, project_id)
    total_in = len(rows)
    seen, unique = set(), []
    for r in rows:  # a row that is an exact copy of an earlier one adds nothing
        sig = hashlib.md5(repr(sorted((k, norm(v)) for k, v in {**r["fields"], **{"o:" + a: b for a, b in r["other"].items()}}.items())).encode()).hexdigest()
        if sig in seen:
            continue
        seen.add(sig)
        unique.append(r)
    exact = total_in - len(unique)
    persons = sum(1 for r in unique if r["fields"].get("name"))
    companies = sum(1 for r in unique if r["fields"].get("company") and not r["fields"].get("name"))
    grain = "person" if persons and persons >= companies else "company"
    usable, nokey = [], 0
    for r in unique:
        ks = _keys(r, grain)
        if ks:
            r["keys"] = ks
            usable.append(r)
        else:
            nokey += 1
    uf = _Union(len(usable))
    first: dict[str, int] = {}
    for i, r in enumerate(usable):
        for k in r["keys"]:
            if k in first:
                uf.join(i, first[k])
            else:
                first[k] = i
    groups: dict[int, list[int]] = {}
    for i in range(len(usable)):
        groups.setdefault(uf.find(i), []).append(i)
    std = [k for k, _ in PERSON + FIRM]

    def filled(g):  # how many of the standard fields at least one row of the group knows
        return sum(1 for k in std if any(usable[i]["fields"].get(k) for i in g))

    merged = sorted(groups.values(), key=lambda g: (-filled(g), g[0]))  # the most complete people come first
    top = max((filled(g) for g in merged), default=0) or 1

    def richness(r):
        return -(len(r["fields"]) + len(r["other"]))

    out_rows, messages, trace = [], {}, {}
    other_cols: dict[str, str] = {}
    for n, g in enumerate(merged, 1):
        pid = f"P{n:05d}"
        members = sorted((usable[i] for i in g), key=richness)  # the most complete row first
        merged_fields: dict[str, str] = {}
        for key in [k for k, _ in PERSON + FIRM]:
            vals = [m["fields"][key] for m in members if m["fields"].get(key)]
            if not vals:
                continue
            if grain == "company" and key in dict(PERSON):
                merged_fields[key] = "; ".join(dict.fromkeys(vals))[:300]
            else:
                merged_fields[key] = vals[0]
        other = {}
        for m in members:
            for h, v in m["other"].items():
                other.setdefault(norm(h), (h, v))
                other_cols.setdefault(norm(h), h)
        msgs = []
        for m in sorted((usable[i] for i in g), key=lambda r: (r["file"], r["tab"], r["row"])):
            f = m["fields"]
            if f.get("message") or f.get("status") or f.get("msg_date"):
                msgs.append({"date": f.get("msg_date", ""), "status": f.get("status", ""), "message": f.get("message", ""),
                             "file": m["file"], "tab": m["tab"], "row": m["row"]})
        msgs.sort(key=lambda x: (x["date"] == "", x["date"]))
        if msgs:
            messages[pid] = msgs
        trace[pid] = [[m["file"], m["tab"], m["row"]] for m in sorted((usable[i] for i in g), key=lambda r: (r["file"], r["tab"], r["row"]))]
        out_rows.append({"id": pid, "complete": round(100 * filled(g) / top), "fields": merged_fields, "other": other, "msgs": msgs, "trace": trace[pid]})

    present = lambda key: any(r["fields"].get(key) for r in out_rows)
    cols: list[dict] = [{"name": "ID", "group": ""}]
    person_keys = [k for k, _ in PERSON if present(k)]
    firm_keys = [k for k, _ in FIRM if present(k)]
    cols += [{"name": LABEL[k], "group": "Person"} for k in person_keys]
    cols += [{"name": LABEL[k], "group": "Firmographics"} for k in firm_keys]
    has_msgs = bool(messages)
    if has_msgs:
        cols += [{"name": n, "group": "Messages"} for n in ("Messages", "Latest message", "Latest message date", "Latest status", "First message date")]
    other_names = [h for k, h in other_cols.items() if any(k in r["other"] for r in out_rows)][:MAX_OTHER]
    cols += [{"name": h, "group": "Other"} for h in other_names]
    cols += [{"name": "Completeness %", "group": ""}, {"name": "Sources", "group": ""}]
    table = []
    for r in out_rows:
        row = [r["id"]] + [r["fields"].get(k, "") for k in person_keys + firm_keys]
        if has_msgs:
            m = r["msgs"]
            last = m[-1] if m else None
            row += [str(len(m)) if m else "0", (last["message"][:200] if last else ""), (last["date"] if last else ""),
                    (last["status"] if last else ""), (m[0]["date"] if m else "")]
        row += [r["other"].get(norm(h), ("", ""))[1] for h in other_names]
        t = r["trace"]
        row.append(str(r["complete"]))
        row.append(f"{t[0][0]} › {t[0][1]} #{t[0][2]}" + (f" (+{len(t) - 1} more)" if len(t) > 1 else ""))
        table.append(row)
    sources: dict[tuple, int] = {}
    for r in unique:
        sources[(r["file"], r["tab"])] = sources.get((r["file"], r["tab"]), 0) + 1
    stats = {"grain": grain, "rows_read": total_in, "exact_copies_removed": exact, "no_identity": nokey,
             "prospects": len(table), "merged_rows": len(usable) - len(table), "messages": sum(len(v) for v in messages.values())}
    return {"columns": cols, "rows": table, "messages": messages, "trace": trace, "grain": grain,
            "report": {"mapping": mapping, "sources": [{"file": a, "tab": b, "rows": n} for (a, b), n in sources.items()],
                       "stats": stats, "notes": notes}}


def signature(db: Session, project_id) -> str:
    files = db.execute(select(File.id, File.checksum, File.updated_at).where(
        File.project_id == project_id, File.file_type == "spreadsheet", File.status == "ready",
        File.deleted_at.is_(None), File.extraction_failed.is_(False)).order_by(File.id)).all()
    return hashlib.sha256(repr([(str(i), c, u.isoformat()) for i, c, u in files]).encode()).hexdigest()


def build(db: Session, project_id) -> MasterSheet | None:
    """Builds the master of a project from its spreadsheets and saves it. With no spreadsheet at all there is no master.
    If spreadsheets exist but none can be read (gone from temporary storage), the earlier master is kept."""
    sig = signature(db, project_id)
    current = db.get(MasterSheet, project_id)
    data = build_data(db, project_id)
    notes = data["report"]["notes"]
    if not data["rows"]:
        if current is not None and notes:  # the files are there but unreadable: do not throw the master away
            current.note = "; ".join(notes)[:300]
            db.commit()
            return current
        if current is not None:
            db.delete(current)
            db.commit()
            _entries.clear()
        return None
    m = current or MasterSheet(project_id=project_id)
    m.built_at, m.signature, m.status, m.note = now(), sig, "ready", "; ".join(notes)[:300]
    m.grain, m.columns, m.rows, m.messages, m.trace, m.report = (data["grain"], data["columns"], data["rows"], data["messages"],
                                                               data["trace"], data["report"])
    db.add(m)
    db.commit()
    _entries.clear()
    return m


# ---- keeping it up to date ----
_pending: set = set()
_lock = threading.Lock()


def request(project_id) -> None:
    """Rebuilds the master a few seconds from now (changes that come close together are rebuilt once)."""
    if not get_settings().master_auto:
        return
    with _lock:
        if project_id in _pending:
            return
        _pending.add(project_id)
    t = threading.Timer(4.0, _run, args=(project_id,))
    t.daemon = True
    t.start()


def _run(project_id) -> None:
    from .db import SessionLocal
    with _lock:
        _pending.discard(project_id)
    try:
        with SessionLocal() as db:
            got = db.execute(text("select pg_try_advisory_lock(hashtext(:k))"), {"k": f"master:{project_id}"}).scalar()
            if not got:
                return
            try:
                build(db, project_id)
            finally:
                db.execute(text("select pg_advisory_unlock(hashtext(:k))"), {"k": f"master:{project_id}"})
                db.commit()
    except Exception:
        log.exception("building the master sheet failed for %s", project_id)


_entries: dict = {}


def entry(m: MasterSheet) -> dict:
    """The master as a searchable table (the same shape the project search page uses)."""
    from . import records
    key = (m.project_id, m.built_at.isoformat())
    if key not in _entries:
        _entries.clear()
        names = [c["name"] for c in m.columns]
        groups = [c["group"] for c in m.columns]
        sheet = Sheet("Master", names, [(i + 1, [c if c is not None else "" for c in r]) for i, r in enumerate(m.rows)], groups)
        columns = records._describe(sheet)
        _entries[key] = {"sheet": sheet, "tab": "Master", "others": [], "columns": columns, "activity": [], "virtual": {},
                         "nums": {c["i"]: [cm._number(cells[c["i"]]) if cells[c["i"]] else None for _, cells in sheet.rows]
                                  for c in columns if c["kind"] == "number"}}
    return _entries[key]


def workbook(m: MasterSheet) -> bytes:
    from openpyxl import Workbook
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Master")
    ws.append([c["group"] for c in m.columns])
    ws.append([c["name"] for c in m.columns])
    for r in m.rows:
        ws.append(r)
    ws = wb.create_sheet("Messages")
    ws.append(["ID", "Date", "Status", "Message", "Source file", "Source tab", "Source row"])
    for pid, msgs in m.messages.items():
        for x in msgs:
            ws.append([pid, x["date"], x["status"], x["message"], x["file"], x["tab"], x["row"]])
    ws = wb.create_sheet("Sources")
    ws.append(["ID", "Source file", "Source tab", "Source row"])
    for pid, rows in m.trace.items():
        for f, t, n in rows:
            ws.append([pid, f, t, n])
    ws = wb.create_sheet("Column mapping")
    ws.append(["File", "Tab", "Column", "Merged into", "Group", "Note"])
    for x in m.report["mapping"]:
        ws.append([x["file"], x["tab"], x["column"], x["field"], x["group"], x["note"]])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
