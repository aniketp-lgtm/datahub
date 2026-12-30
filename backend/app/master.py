"""The master sheet of a project: every spreadsheet and tab of the project merged into one view-only table.

Columns with different names are matched by meaning (Name / Prospects / Contact person are all the person's name),
repeated rows are merged into one, and every message is kept in full and listed under its prospect. The original
spreadsheets are never touched."""
import ctypes
import hashlib
import io
import logging
import re
import threading
import time
import uuid

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from . import sheetutil as cm
from .config import get_settings
from .models import File, MasterOverride, MasterSheet, now
from .records import parse_date
from .rows import Sheet, norm, parse_sheets
from .storage import get_storage

log = logging.getLogger("datahub.master")

PERSON = [("name", "Name"), ("title", "Job title"), ("email", "Email"), ("phone", "Phone"), ("person_li", "LinkedIn (person)")]
FIRM = [("company", "Company"), ("company_li", "LinkedIn (company)"), ("website", "Website"), ("industry", "Industry / type"),
        ("location", "Location"), ("revenue", "Revenue"), ("size", "Size"), ("score", "Score")]
LABEL = dict(PERSON + FIRM + [("contact", "Email / phone"), ("first", "First name"), ("last", "Last name"), ("message", "Message"), ("msg_date", "Message date"), ("status", "Status")])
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


_ZERO = re.compile("[\u200b\u200c\u200d\ufeff]")
_GLUED = re.compile(r"(?<=[A-Za-z])N/A|N/A(?=[A-Za-z])")  # a hyphen that a find-and-replace turned into "N/A": "DirectorN/A Administration"
_EMPTY = {"n/a", "na", "n.a.", "n.a", "-", "–", "—", "--", "none", "nil", "null", "not found", "not available", "unknown", "tbd",
          "?", "nan", "no data", "not applicable", "no response", "no reply"}
_EMAILS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONES = re.compile(r"\+?\d[\d\s().-]{7,}\d")
_CONTACT = re.compile(r"\bcontact (info|information|details?|no|numbers?)\b|\bphone ?/ ?e-?mail\b|\be-?mail ?/ ?phone\b")
_NOTE = re.compile(r"\b(details?|remarks?|comments?|feedback|action items?|summary|notes?)\b")
_STEP = re.compile(r"(\b\d+\s*(st|nd|rd|th)\b.*\b(message|msg|follow ?up|touch|reminder|note)\b)|"
                   r"(\b(message|msg|follow ?up|touch|reminder)\s*(no\.?\s*)?#?\d+\b)")
_RATING = {"high", "medium", "low", "very high", "very low", "hot", "warm", "cold", "a", "b", "c"}


def clean(v: str) -> str:
    """A cell as it really is: invisible characters removed, "N/A" glued to a word repaired, and "N/A", "-" and the like
    read as empty."""
    v = _GLUED.sub("-", _ZERO.sub("", v)).strip()
    return "" if v.casefold() in _EMPTY else v


def contact(v: str) -> tuple[str, str]:
    """The emails and the phone numbers in one cell, each as text joined by "; "."""
    v = re.sub(r"(\d)\.0\b", r"\1", v)
    mails = list(dict.fromkeys(m.lower() for m in _EMAILS.findall(v)))
    body = re.sub(r"\b\d{4}-\d{1,2}-\d{1,2}\b|\b\d{1,2}[/.]\d{1,2}[/.]\d{2,4}\b", " ", _EMAILS.sub(" ", v))  # dates are not numbers to call
    phones = list(dict.fromkeys(re.sub(r"[^\d+]", "", t) for t in _PHONES.findall(body)))
    good = [p for p in phones if sum(c.isdigit() for c in p) >= (8 if p.startswith("+") else 10)]
    same = {}
    for p in good:  # 7419748953 and +917419748953 are one number
        key = re.sub(r"\D", "", p)[-10:]
        if key not in same or (p.startswith("+") and not same[key].startswith("+")):
            same[key] = p
    return "; ".join(mails), "; ".join(same.values())


def valid(field: str, v: str) -> str:
    """The value if it can be what the column says, else "" (a city in a LinkedIn column, the word "LinkedIn")."""
    low = v.lower()
    if field == "person_li":
        return v if "linkedin.com" in low and ("/in/" in low or "/pub/" in low) else ""
    if field == "company_li":
        return v if "linkedin.com/" in low and "/in/" not in low else ""
    if field == "email":
        return contact(v)[0]
    if field == "phone":
        return contact(v)[1]
    if field == "website":
        return v if re.match(r"^(https?://)?[\w.-]+\.[a-z]{2,}", v, re.I) else ""
    return v


def sequence(headers: list[str]) -> list[dict]:
    """Columns that repeat a step of an outreach sequence (1st-level message, Sent Date, Response, 2nd-level message, …):
    one block per message column, holding that message's date and the reply. Needs at least two message columns."""
    heads = [norm(h) for h in headers]
    starts = [i for i, h in enumerate(heads) if _STEP.search(h)]
    if len(starts) < 2:
        return []
    blocks = []
    for n, a in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(heads)
        b = {"stage": headers[a], "n": n + 1, "msg": a, "date": None, "reply": None, "conn": None}
        for j in range(a + 1, end):
            h = heads[j]
            if re.search(r"\bconnect", h):
                b["conn"] = b["conn"] if b["conn"] is not None else j
            elif re.search(r"\b(response|reply|answer)\b", h) and b["reply"] is None:
                b["reply"] = j
            elif re.search(r"\b(date|sent|on)\b", h) and b["date"] is None:
                b["date"] = j
        blocks.append(b)
    return blocks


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
    if vals and len(vals) >= 3 and avg < 80 and _share(vals, lambda v: bool(_EMAILS.search(v)) or bool(contact(v)[1])) >= 0.5 \
            and _share(vals, lambda v: bool(_EMAIL.match(v))) < 0.6 and not _PHONE.search(h):
        return "contact"  # numbers and addresses together in one column, whatever its name
    if _CONTACT.search(h) and (_share(vals, lambda v: bool(_EMAILS.search(v))) >= 0.2 or
                               _share(vals, lambda v: bool(contact(v)[1])) >= 0.2):
        return "contact"
    if _STATUS.search(h):
        return "status" if avg <= 40 else "message"  # a long "status" is a note about what happened
    if _MSG.search(h):
        return "message" if avg >= 20 else "status"
    if _PHONE.search(h) and _share(vals, lambda v: sum(c.isdigit() for c in v) >= 7) >= 0.5:
        return "phone"
    if _NOTE.search(h) and avg >= 20:
        return "message"
    if _TITLE.search(h):
        return "title"
    if _INDUSTRY.search(h):
        return "industry"
    if _COMPANY.search(h):
        return "company"
    if re.search(r"\b(first|given|fore)\b", h) and re.search(r"\bnames?\b", h):
        return "first"
    if re.search(r"\b(last|sur|family)\b ?names?\b|\bsurname\b", h):
        return "last"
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
    if _SCORE.search(h) and (_share(vals, lambda v: cm._number(v) is not None) >= 0.6 or
                             _share(vals, lambda v: v.lower() in _RATING) >= 0.6):
        return "score"
    if _share(vals, lambda v: bool(re.fullmatch(r"\+?[\d\s()-]{9,16}", v)) and sum(c.isdigit() for c in v) >= 10) >= 0.7 and len(vals) >= 3:
        return "phone"
    if len(vals) >= 3 and _share(vals, lambda v: parse_date(v) is not None) >= (0.5 if re.search(r"\bdate\b", h) else 0.8):
        return "date"
    return None


FIELDS = [(k, v) for k, v in LABEL.items()]  # what a person can pick for a column
KEEP, LEAVE = "other", "skip"                  # "keep under its own name" and "leave out"


def doubt(header: str, values: list[str], field: str | None, filled: float) -> str:
    """Why DataHub is not sure about a column, in plain words. Empty when it is."""
    h = norm(header)
    vals = values[:300]
    if field == "name" and not _person_like(vals):
        return "the values do not look like people's names"
    if field == "company" and _NAME.search(h) and not _COMPANY.search(h):
        return "the header says name, but the values look like companies"
    if field == "status" and _MSG.search(h):
        return "short text under a message header, read as a status"
    if field is None and filled >= 0.5 and values and sum(len(v) for v in values) / len(values) <= 20:
        return "well filled, but it matches no standard field"
    return ""


def _day(v: str) -> str:
    d = parse_date(v)
    return d.isoformat() if d else v


def _digits(v: str) -> str:
    return re.sub(r"\D", "", v)[-10:]


def _li_path(v: str) -> str:
    m = cm._LI.search(v or "")
    return m.group(1).rstrip("/").lower() if m else ""


def _read_sources(db: Session, project_ids: list, overrides_by: dict | None = None,
                  names: dict | None = None) -> tuple[list[dict], list[dict], list[str], int]:
    """Every row of every usable tab of the project's spreadsheets, with its columns matched to standard fields."""
    overrides_by, names = overrides_by or {}, names or {}
    ignored = [0]
    rows: list[dict] = []
    mapping: list[dict] = []
    notes: list[str] = []
    files = db.scalars(select(File).where(*_ready(project_ids)).order_by(File.name, File.id))
    for f in files:
        overrides = overrides_by.get(f.project_id, {})            # a person's column choices count only within their project
        project = names.get(f.project_id, "")                     # set when several projects are combined
        label = f"{project} / {f.name}" if project else f.name
        try:
            with get_storage().open(f.storage_key) as src:
                sheets = parse_sheets(f.name, src.read())
        except Exception:
            notes.append(f"“{label}” could not be read (it may be gone from the test setup's temporary storage)")
            continue
        roles, _ = cm.classify_tabs([(s.name, [s.headers] + [c for _, c in s.rows]) for s in sheets]) if sheets else ({}, [])
        for s in sheets:
            if roles.get(s.name) == "reference":
                mapping.append({"file": label, "tab": s.name, "column": "(whole tab)", "field": "", "group": "Skipped",
                                "note": "not a table of records"})
                continue
            cols = [[clean(c[i]) for _, c in s.rows] for i in range(len(s.headers))]
            blocks = sequence(s.headers)
            in_seq = {j for b in blocks for j in (b["msg"], b["date"], b["reply"], b["conn"]) if j is not None}
            kinds, taken, doubts, chosen = [], set(), {}, set()
            for i, h in enumerate(s.headers):
                vals = [v for v in cols[i] if v]
                if i in in_seq:
                    kinds.append("seq")
                    continue
                if h and norm(h) in overrides:  # a person chose this column's meaning: that is final
                    o = overrides[norm(h)]
                    k = LEAVE if o == LEAVE else None if o == KEEP else o
                    if k and k not in (LEAVE, "date"):
                        taken.add(k)
                    kinds.append(k)
                    chosen.add(i)
                    continue
                if _SERIAL.match(norm(h)):
                    kinds.append("skip")
                    continue
                k = detect(h, vals)
                if k and k != "date" and k in taken:
                    k = None  # a second column of the same kind keeps its own name
                if k and k != "date":
                    taken.add(k)
                kinds.append(k)
                why = doubt(h, vals, k, len(vals) / len(s.rows) if s.rows else 0)
                if why and k != "date":
                    doubts[i] = why
            has_msg = bool({"message", "status"} & taken) or bool(blocks)
            for i, k in enumerate(kinds):
                if k == "date":
                    kinds[i] = "msg_date" if has_msg and _DATE.search(norm(s.headers[i])) and "msg_date" not in taken else None
                    if kinds[i]:
                        taken.add("msg_date")
            for i, h in enumerate(s.headers):
                k = kinds[i]
                group = "Skipped" if k == "skip" else "Person" if k in dict(PERSON) or k in ("first", "last", "contact") else \
                    "Firmographics" if k in dict(FIRM) else "Messages" if k in ("message", "msg_date", "status", "seq") else "Other"
                note = "serial number, left out" if k == "skip" and i not in chosen else "left out by choice" if k == "skip" else \
                    "chosen by a person" if i in chosen else "step of the outreach sequence" if k == "seq" else ""
                mapping.append({"file": label, "tab": s.name, "column": h, "key": norm(h), "field": "Message sequence" if k == "seq" else
                                LABEL.get(k, "") if k and k != "skip" else "",
                                "choice": overrides.get(norm(h), ""), "group": group, "note": note, "doubt": doubts.get(i, ""),
                                "samples": list(dict.fromkeys(v for v in cols[i] if v))[:3]})
            for r_i, (row_no, cells) in enumerate(s.rows):
                fields, other = {}, {}
                for i, k in enumerate(kinds):
                    v = cols[i][r_i]
                    if not v or k in ("skip", "seq") or norm(v) == norm(s.headers[i]):  # empty, or the header word again
                        continue
                    if k == "contact":
                        mail, phone = contact(v)
                        if mail:
                            fields.setdefault("email", mail)
                        if phone:
                            fields.setdefault("phone", phone)
                        continue
                    if k and k not in ("msg_date",) and k in ("person_li", "company_li", "email", "phone", "website"):
                        good = valid(k, v)
                        if not good and k == "company_li" and re.match(r"https?://", v) and "website" not in fields:
                            fields["website"] = v  # a web address in the LinkedIn column is the company's own site
                            continue
                        if not good:
                            ignored[0] += 1
                            continue
                        v = good
                    if k:
                        fields[k] = _day(v) if k == "msg_date" else v
                    else:
                        other[s.headers[i]] = v
                if "first" in fields or "last" in fields:  # a first and a last name column make one name
                    joined = " ".join(x for x in (fields.pop("first", ""), fields.pop("last", "")) if x)
                    fields["name"] = f"{fields['name']}" if fields.get("name") else joined
                events = []
                for b in blocks:
                    text = cols[b["msg"]][r_i]
                    reply = cols[b["reply"]][r_i] if b["reply"] is not None else ""
                    if text or reply:
                        date = cols[b["date"]][r_i] if b["date"] is not None else ""
                        conn = cols[b["conn"]][r_i] if b["conn"] is not None else ""
                        events.append({"stage": b["stage"], "n": b["n"], "date": _day(date) if date else "", "message": text,
                                       "reply": reply, "status": "replied" if reply else "sent", "note": conn})
                if fields or other or events:
                    rows.append({"file": label, "tab": s.name, "row": row_no, "fields": fields, "other": other, "events": events,
                             "projects": [project] if project else []})
    return rows, mapping, notes, ignored[0]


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


_TITLES = {"dr", "prof", "mr", "mrs", "ms", "shri", "smt", "sri", "er", "ca", "mx", "late"}


def _who(name: str) -> frozenset:
    """The words of a person's name, without titles and dots, to compare two spellings of it."""
    return frozenset(w for w in re.findall(r"[a-z]+", name.casefold()) if w not in _TITLES and len(w) > 1)


def _clash(a: set, b: set, names: bool) -> bool:
    """True when both sides say who they are and nobody on one side can be the same as anybody on the other."""
    if not a or not b:
        return False
    if not names:
        return not (a & b)
    return not any(x <= y or y <= x or len(x & y) >= 2 for x in a for y in b)


def _cn(company: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\(.*?\)", "", company.casefold())).strip(" .,-")


def _keys(r: dict, grain: str) -> list[str]:
    f = r["fields"]
    name, company = norm(f.get("name", "")), norm(f.get("company", ""))
    keys: list[str] = []
    if grain == "person":
        if f.get("person_li"):
            keys.append("pli:" + _li_path(f["person_li"]))
        if f.get("email"):
            keys.append("em:" + f["email"].lower())
        for ph in f.get("phone", "").split(";"):
            if len(_digits(ph)) >= 8:
                keys.append("ph:" + _digits(ph))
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


PROJECT_COLUMN = "From project"


def _union(*lists) -> list[str]:
    return list(dict.fromkeys(x for items in lists for x in items))


def build_data(db: Session, project_id, names: dict | None = None) -> dict:
    """The merged data of one project, or of several (`project_id` a list and `names` their names)."""
    ids = project_id if isinstance(project_id, list) else [project_id]
    rows, mapping, notes, ignored = _read_sources(db, ids, {p: overrides_of(db, p) for p in ids}, names)
    total_in = len(rows)
    seen, unique = {}, []
    for r in rows:  # a row that is an exact copy of an earlier one adds nothing
        sig = hashlib.md5(repr((sorted((k, norm(v)) for k, v in {**r["fields"], **{"o:" + a: b for a, b in r["other"].items()}}.items()),
                                [(e["n"], e["message"], e["date"], e["reply"]) for e in r["events"]])).encode()).hexdigest()
        if sig in seen:  # an exact copy in another project: the row still belongs to both
            seen[sig]["projects"] = _union(seen[sig]["projects"], r["projects"])
            continue
        seen[sig] = r
        unique.append(r)
    exact = total_in - len(unique)
    persons = sum(1 for r in unique if r["fields"].get("name"))
    companies = sum(1 for r in unique if r["fields"].get("company") and not r["fields"].get("name"))
    grain = "person" if persons and persons >= companies else "company"
    usable, nokey, left_out = [], 0, []
    for r in unique:
        ks = _keys(r, grain)
        if ks:
            r["keys"] = ks
            usable.append(r)
        else:
            nokey += 1
            if len(left_out) < 30:
                shown = [v for v in [*r["fields"].values(), *r["other"].values()] if v][:3]
                left_out.append({"file": r["file"], "tab": r["tab"], "row": r["row"], "seen": shown})
    uf = _Union(len(usable))
    names = [{_who(r["fields"]["name"])} if r["fields"].get("name") else set() for r in usable]
    plis = [{_li_path(r["fields"]["person_li"])} if r["fields"].get("person_li") else set() for r in usable]
    first: dict[str, int] = {}
    apart = 0
    for i, r in enumerate(usable):
        for k in r["keys"]:
            if k not in first:
                first[k] = i
                continue
            ra, rb = uf.find(i), uf.find(first[k])
            if ra == rb:
                continue
            if k[:3] in ("em:", "ph:") and (_clash(names[ra], names[rb], True) or _clash(plis[ra], plis[rb], False)):
                apart += 1  # a shared phone or email (a switchboard, a shared inbox) does not make two different people one
                continue
            uf.join(ra, rb)
            root = uf.find(ra)
            other = rb if root == ra else ra
            names[root] = names[ra] | names[rb]
            plis[root] = plis[ra] | plis[rb]
    groups: dict[int, list[int]] = {}
    for i in range(len(usable)):
        groups.setdefault(uf.find(i), []).append(i)
    attached_rows = 0
    attach: dict[int, list[int]] = {}
    if grain == "person":  # what is known about a company alone is added to each of its people
        def ckeys(g):
            out = set()
            for i in g:
                f = usable[i]["fields"]
                if f.get("company"):
                    out.add("n:" + _cn(f["company"]))
                if f.get("company_li") and _li_path(f["company_li"]):
                    out.add("l:" + _li_path(f["company_li"]))
            return out

        def about_a_person(g):
            return any(usable[i]["fields"].get(k) for i in g for k in ("name", "person_li", "email", "phone"))

        people = {root: g for root, g in groups.items() if about_a_person(g)}
        by_company: dict[str, list[int]] = {}
        for root, g in people.items():
            for ck in ckeys(g):
                by_company.setdefault(ck, []).append(root)
        for root, g in list(groups.items()):
            if root in people:
                continue
            targets = {t for ck in ckeys(g) for t in by_company.get(ck, [])}
            if targets:
                for t in targets:
                    attach.setdefault(t, []).extend(g)
                attached_rows += len(g)
                del groups[root]
    std = [k for k, _ in PERSON + FIRM]

    def filled(root, g):  # how many of the standard fields at least one row of the group (or of its company) knows
        rows_ = [usable[i] for i in g + attach.get(root, [])]
        return sum(1 for k in std if any(m["fields"].get(k) for m in rows_))

    merged = sorted(groups.items(), key=lambda kv: (-filled(*kv), kv[1][0]))  # the most complete people come first
    top = max((filled(*kv) for kv in merged), default=0) or 1

    def richness(r):
        return -(len(r["fields"]) + len(r["other"]))

    out_rows, messages, trace = [], {}, {}
    other_cols: dict[str, str] = {}
    for n, (root, g) in enumerate(merged, 1):
        pid = f"P{n:05d}"
        own = sorted((usable[i] for i in g), key=richness)  # the most complete row first
        members = own + [usable[i] for i in attach.get(root, [])]  # then what is known about the company alone
        merged_fields: dict[str, str] = {}
        for key in [k for k, _ in PERSON + FIRM]:
            vals = [m["fields"][key] for m in members if m["fields"].get(key)]
            if not vals:
                continue
            if grain == "company" and key in dict(PERSON):
                merged_fields[key] = "; ".join(dict.fromkeys(vals))[:300]
            elif key == "phone":
                merged_fields[key] = contact(" ".join(vals))[1][:300] or vals[0]
            else:
                merged_fields[key] = vals[0]
        other = {}
        for m in members:
            for h, v in m["other"].items():
                other.setdefault(norm(h), (h, v))
                other_cols.setdefault(norm(h), h)
        msgs = []
        seen_ev = {}
        for m in sorted(own, key=lambda r: (r["file"], r["tab"], r["row"])):
            f = m["fields"]
            if f.get("message") or f.get("status"):
                msgs.append({"projects": m["projects"], "stage": "", "n": 0, "date": f.get("msg_date", ""), "status": f.get("status", ""),
                             "message": f.get("message", ""), "reply": "", "note": "", "file": m["file"], "tab": m["tab"], "row": m["row"]})
            for e in m["events"]:
                sig = (e["n"], e["message"], e["date"], e["reply"])
                if sig in seen_ev:  # the same step recorded again in another tab: one message, with its other place noted
                    seen_ev[sig].setdefault("also", []).append(f"{m['tab']} #{m['row']}")
                    seen_ev[sig]["projects"] = _union(seen_ev[sig]["projects"], m["projects"])
                    continue
                entry = {**e, "projects": m["projects"], "file": m["file"], "tab": m["tab"], "row": m["row"]}
                seen_ev[sig] = entry
                msgs.append(entry)
        msgs.sort(key=lambda x: (0, x["n"], 0) if x["n"] else (1, x["date"] == "", x["date"]))  # the sequence first, then calls and meetings
        if msgs:
            messages[pid] = msgs
        trace[pid] = [[m["file"], m["tab"], m["row"]] for m in sorted(members, key=lambda r: (r["file"], r["tab"], r["row"]))]
        out_rows.append({"id": pid, "complete": round(100 * filled(root, g) / top), "fields": merged_fields, "other": other,
                         "msgs": msgs, "trace": trace[pid], "projects": _union(*(m["projects"] for m in members))})

    present = lambda key: any(r["fields"].get(key) for r in out_rows)
    cols: list[dict] = [{"name": "ID", "group": ""}] + ([{"name": PROJECT_COLUMN, "group": ""}] if names else [])
    person_keys = [k for k, _ in PERSON if present(k)]
    firm_keys = [k for k, _ in FIRM if present(k)]
    cols += [{"name": LABEL[k], "group": "Person"} for k in person_keys]
    cols += [{"name": LABEL[k], "group": "Firmographics"} for k in firm_keys]
    has_msgs = bool(messages)
    if has_msgs:
        cols += [{"name": n, "group": "Messages"} for n in ("Messages", "Replies", "Latest message", "Latest message date", "Latest status", "First message date")]
    other_names = [h for k, h in other_cols.items() if any(k in r["other"] for r in out_rows)][:MAX_OTHER]
    cols += [{"name": h, "group": "Other"} for h in other_names]
    cols += [{"name": "Completeness %", "group": ""}, {"name": "Sources", "group": ""}]
    table = []
    for r in out_rows:
        row = [r["id"]] + ([r["projects"]] if names else []) + [r["fields"].get(k, "") for k in person_keys + firm_keys]
        if has_msgs:
            m = r["msgs"]
            last = m[-1] if m else None
            dated = [x["date"] for x in m if x["date"]]
            row += [str(len(m)) if m else "0", str(sum(1 for x in m if x["reply"] or x["status"] == "replied")),
                    ((last["message"] or last["reply"])[:200] if last else ""), (dated[-1] if dated else ""),
                    (last["status"] if last else ""), (dated[0] if dated else "")]
        row += [r["other"].get(norm(h), ("", ""))[1] for h in other_names]
        t = r["trace"]
        row.append(str(r["complete"]))
        row.append(f"{t[0][0]} › {t[0][1]} #{t[0][2]}" + (f" (+{len(t) - 1} more)" if len(t) > 1 else ""))
        table.append(row)
    sources: dict[tuple, int] = {}
    for r in unique:
        sources[(r["file"], r["tab"])] = sources.get((r["file"], r["tab"]), 0) + 1
    stats = {"grain": grain, "rows_read": total_in, "exact_copies_removed": exact, "no_identity": nokey,
             "prospects": len(table), "merged_rows": len(usable) - len(groups) - attached_rows, "company_rows_attached": attached_rows,
             "kept_apart": apart, "ignored_values": ignored, "messages": sum(len(v) for v in messages.values())}
    c_cols, c_rows, c_members = company_view(out_rows, other_names, bool(names)) if grain == "person" else ([], [], {})
    stats["companies"] = len(c_rows)
    return {"columns": cols, "rows": table, "messages": messages, "trace": trace, "grain": grain,
            "company_columns": c_cols, "company_rows": c_rows, "company_members": c_members,
            "report": {"mapping": mapping, "sources": [{"file": a, "tab": b, "rows": n} for (a, b), n in sources.items()],
                       "stats": stats, "notes": notes, "left_out": left_out}}


ENGAGEMENT = ["Replied", "Messaged, no reply", "Not messaged", "No contacts yet"]


def company_view(out_rows: list[dict], other_names: list[str], combined: bool = False) -> tuple[list[dict], list[list[str]], dict[str, list[str]]]:
    """The same data one row per company: its details, how many people DataHub knows there and how far the outreach got."""
    by: dict[str, list[dict]] = {}
    uf_keys: dict[str, int] = {}
    parent: list[int] = []

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    comp_rows = []
    for r in out_rows:
        f = r["fields"]
        ks = []
        if f.get("company_li") and _li_path(f["company_li"]):
            ks.append("l:" + _li_path(f["company_li"]))
        if f.get("company") and _cn(f["company"]):
            ks.append("n:" + _cn(f["company"]))
        if not ks:
            continue
        i = len(parent)
        parent.append(i)
        comp_rows.append((r, ks))
        for k in ks:
            if k in uf_keys:
                parent[find(i)] = find(uf_keys[k])
            else:
                uf_keys[k] = i
    groups: dict[int, list[dict]] = {}
    for i, (r, _) in enumerate(comp_rows):
        groups.setdefault(find(i), []).append(r)
    firm_keys = [k for k, _ in FIRM if any(r["fields"].get(k) for r in out_rows)]
    built = []
    for members in groups.values():
        f = {}
        for k in firm_keys:
            vals = [m["fields"][k] for m in members if m["fields"].get(k)]
            if vals:
                f[k] = vals[0]
        people = [m for m in members if m["fields"].get("name") or m["fields"].get("person_li") or m["fields"].get("email")]
        contacted = [m for m in people if m["msgs"]]
        replied = [m for m in people if any(x["reply"] or x["status"] == "replied" for x in m["msgs"])]
        state = ENGAGEMENT[0] if replied else ENGAGEMENT[1] if contacted else ENGAGEMENT[2] if people else ENGAGEMENT[3]
        other = {}
        for m in members:
            for k, (h, v) in m["other"].items():
                other.setdefault(k, v)
        names = [m["fields"].get("name") or m["fields"].get("person_li", "") for m in people]
        built.append({"projects": _union(*(m["projects"] for m in members)), "f": f, "other": other, "people": people, "contacted": len(contacted), "replied": len(replied), "state": state,
                      "messages": sum(len(m["msgs"]) for m in people), "names": names})
    built.sort(key=lambda b: (ENGAGEMENT.index(b["state"]), -len(b["people"]), norm(b["f"].get("company", ""))))
    cols = [{"name": "ID", "group": ""}] + ([{"name": PROJECT_COLUMN, "group": ""}] if combined else [])
    cols += [{"name": LABEL[k], "group": "Firmographics"} for k in firm_keys]
    cols += [{"name": n, "group": "Outreach"} for n in ("Engagement", "Contacts", "Contacted", "Replied", "Messages")]
    cols += [{"name": "People", "group": "Person"}]
    o_names = [h for h in other_names if any(norm(h) in b["other"] for b in built)]
    cols += [{"name": h, "group": "Other"} for h in o_names]
    table, members_of = [], {}
    for n, b in enumerate(built, 1):
        cid = f"C{n:05d}"
        row = [cid] + ([b["projects"]] if combined else []) + [b["f"].get(k, "") for k in firm_keys]
        row += [b["state"], str(len(b["people"])), str(b["contacted"]), str(b["replied"]), str(b["messages"])]
        row += ["; ".join(b["names"][:6]) + (f" (+{len(b['names']) - 6} more)" if len(b["names"]) > 6 else "")]
        row += [b["other"].get(norm(h), "") for h in o_names]
        table.append(row)
        members_of[cid] = [p["id"] for p in b["people"]]
    return cols, table, members_of


def overrides_of(db: Session, project_id) -> dict[str, str]:
    return {o.column_norm: o.field for o in db.scalars(select(MasterOverride).where(MasterOverride.project_id == project_id))}


def _sig(files: list, overrides: dict[str, str]) -> str:
    return hashlib.sha256(repr([[(str(i), c, u.isoformat()) for i, c, u in files], sorted(overrides.items())]).encode()).hexdigest()


def _ready(project_ids):
    return (File.project_id.in_(project_ids), File.file_type == "spreadsheet", File.status == "ready",
            File.deleted_at.is_(None), File.extraction_failed.is_(False))


def signature(db: Session, project_id) -> str:
    return signatures(db, [project_id])[project_id]


def signatures(db: Session, project_ids: list) -> dict:
    """What each project's spreadsheets (and the column choices) look like now, in two queries for any number of projects."""
    files: dict = {p: [] for p in project_ids}
    for pid, i, c, u in db.execute(select(File.project_id, File.id, File.checksum, File.updated_at).where(*_ready(project_ids))
                                   .order_by(File.project_id, File.id)):
        files[pid].append((i, c, u))
    over: dict = {p: {} for p in project_ids}
    for o in db.scalars(select(MasterOverride).where(MasterOverride.project_id.in_(project_ids))):
        over[o.project_id][o.column_norm] = o.field
    return {p: _sig(files[p], over[p]) for p in project_ids}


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
    m.company_columns, m.company_rows, m.company_members = data["company_columns"], data["company_rows"], data["company_members"]
    db.add(m)
    db.commit()
    _entries.clear()
    return m


# ---- keeping it up to date ----
_pending: set = set()
_lock = threading.Lock()


_last: dict = {}


def request(project_id, soft: bool = False) -> None:
    """Rebuilds the master a few seconds from now (changes that come close together are rebuilt once). `soft`: a page noticed
    the master is out of date; that is not retried within two minutes of the last try, so a failing build cannot keep the
    small server busy."""
    if not get_settings().master_auto:
        return
    with _lock:
        if project_id in _pending or (soft and time.monotonic() - _last.get(project_id, -1e9) < 120):
            return
        _pending.add(project_id)
    t = threading.Timer(4.0, _run, args=(project_id,))
    t.daemon = True
    t.start()


def _run(project_id) -> None:
    from .db import SessionLocal, engine
    with _lock:
        _pending.discard(project_id)
        _last[project_id] = time.monotonic()
    key = {"k": f"master:{project_id}"}
    try:
        # The lock belongs to a database connection, so it is taken and released on one kept just for it: the build
        # commits, and a session may go on with a different connection, which would leave the lock held for good.
        with engine.connect() as held:
            if not held.execute(text("select pg_try_advisory_lock(hashtext(:k))"), key).scalar():
                return
            try:
                with SessionLocal() as db:
                    build(db, project_id)
                    db.commit()
            finally:
                held.execute(text("select pg_advisory_unlock(hashtext(:k))"), key)
                held.commit()
    except Exception:
        log.exception("building the master sheet failed for %s", project_id)


_entries: dict = {}


MAX_ENTRIES = 3
VIEWS = {"people": "People", "companies": "Companies", "firmographics": "Firmographics", "messages": "Messages"}


def _firmographics(m: MasterSheet) -> tuple[list[dict], list[list[str]]]:
    """One row per company with its company details only."""
    keep = [i for i, c in enumerate(m.company_columns) if c["group"] == "Firmographics" or c["name"] == PROJECT_COLUMN]
    keep.sort(key=lambda i: m.company_columns[i]["name"] != LABEL["company"])  # the company's name first
    return ([{"name": m.company_columns[i]["name"], "group": ""} for i in keep],
            [[r[i] for i in keep] for r in m.company_rows])


def _message_rows(m: MasterSheet) -> tuple[list[dict], list[list[str]]]:
    """One row per message, with who it went to."""
    ix = {c["name"]: i for i, c in enumerate(m.columns)}
    names = ("ID", PROJECT_COLUMN, "Person", "Job title", "Company", "Stage", "Date", "Status", "Message", "Reply")
    rows = []
    for r in m.rows:
        get = lambda n: (r[ix[n]] or "") if n in ix else ""
        who = get(LABEL["name"]) or get(LABEL.get("person_li", "")) or r[0]
        for x in m.messages.get(r[0], []):
            rows.append([r[0], x.get("projects") or "", who, get(LABEL.get("title", "")), get(LABEL["company"]), x.get("stage") or "", x.get("date") or "",
                         x.get("status") or "", x.get("message") or "", x.get("reply") or ""])
    used = [i for i in range(len(names)) if any(r[i] for r in rows)]
    return [{"name": names[i], "group": ""} for i in used], [[r[i] for i in used] for r in rows]


def entry(m: MasterSheet, view: str = "people") -> dict:
    """The master as a searchable table (the same shape the project search page uses). `view`: one row per person
    ("people"), per company ("companies", or "firmographics" for the company details alone) or per message ("messages")."""
    from . import records
    stats = (m.report or {}).get("stats", {})  # without reading the big columns
    needs = {"companies": "companies", "firmographics": "companies", "messages": "messages"}
    if view not in needs or not stats.get(needs[view], 0):
        view = "people"
    key = (m.project_id, m.built_at.isoformat(), view)
    if key not in _entries:
        while len(_entries) >= MAX_ENTRIES:   # a big table is tens of megabytes: keep only the last few
            _entries.pop(next(iter(_entries)))
        if view == "firmographics":
            cols, rows = _firmographics(m)
        elif view == "messages":
            cols, rows = _message_rows(m)
        else:
            cols, rows = (m.company_columns, m.company_rows) if view == "companies" else (m.columns, m.rows)
        # the project cell of a combined master holds a list: shown joined, but each project is filtered on its own
        at = next((i for i, c in enumerate(cols) if c["name"] == PROJECT_COLUMN), None)
        parts = [list(r[at] or []) for r in rows] if at is not None else []
        seen: dict[str, str] = {}   # repeated values (statuses, cities, dates) are kept once
        sheet = Sheet(VIEWS[view] if view != "people" else "Master", [c["name"] for c in cols],
                      [(i + 1, [seen.setdefault(x, x) for x in ("; ".join(c) if isinstance(c, list) else c if c is not None else "" for c in r)])
                       for i, r in enumerate(rows)], [c["group"] for c in cols])
        columns = records._describe(sheet)
        virtual = {} if at is None else {at: {"shown": [", ".join(x) for x in parts], "parts": parts,
                                              "sets": [{norm(v) for v in x} for x in parts]}}
        _entries[key] = {"sheet": sheet, "tab": sheet.name, "others": [], "columns": columns, "activity": [], "virtual": virtual,
                         "nums": {c["i"]: [cm._number(cells[c["i"]]) if cells[c["i"]] else None for _, cells in sheet.rows]
                                  for c in columns if c["kind"] == "number"}}
        out = _entries[key]
        _hand_back_memory()
        return out
    return _entries[key]


def talk(m: MasterSheet, table: dict) -> list[list[str]] | None:
    """For each row of the people or companies view, its messages, replies and notes (for searching)."""
    name = table["sheet"].name
    if name not in ("Master", VIEWS["companies"]):
        return None
    at = next((c["i"] for c in table["columns"] if c["name"] == "ID"), None)
    if at is None:
        return None
    messages, members = m.messages, m.company_members if name != "Master" else None
    out = []
    for _, cells in table["sheet"].rows:
        people = [cells[at]] if members is None else members.get(cells[at], [])
        out.append([x[k] for p in people for x in messages.get(p, []) for k in ("message", "reply", "note") if x.get(k)])
    return out


def _hand_back_memory() -> None:
    """Returns freed memory to the system after building a big table (the free host has little of it)."""
    try:
        ctypes.CDLL(None).malloc_trim(0)
    except (OSError, AttributeError):  # not on Linux with glibc
        pass


def workbook(m: MasterSheet) -> bytes:
    from openpyxl import Workbook
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Master")
    ws.append([c["group"] for c in m.columns])
    ws.append([c["name"] for c in m.columns])
    for r in m.rows:
        ws.append(["; ".join(c) if isinstance(c, list) else c for c in r])
    if m.company_rows:
        ws = wb.create_sheet("Companies")
        ws.append([c["group"] for c in m.company_columns])
        ws.append([c["name"] for c in m.company_columns])
        for r in m.company_rows:
            ws.append(["; ".join(c) if isinstance(c, list) else c for c in r])
    ws = wb.create_sheet("Messages")
    ws.append(["ID", "Step", "Date", "Status", "Message", "Reply", "Note", "Source file", "Source tab", "Source row"])
    for pid, msgs in m.messages.items():
        for x in msgs:
            ws.append([pid, x.get("stage", ""), x["date"], x["status"], x["message"], x.get("reply", ""), x.get("note", ""),
                       x["file"], x["tab"], x["row"]])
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


# ---- several projects in one master ----
# Built when someone asks for it and held in memory only: nothing about a combination is stored in the database.
_combined: "dict[str, MasterSheet]" = {}
_building: set = set()
_failed: dict = {}
MAX_COMBINED = 2


def _combined_key(ids: list) -> str:
    return "+".join(sorted(str(i) for i in ids))


def _build_combined(db: Session, key: str, ids: list, names: dict, sig: str) -> None:
    data = build_data(db, ids, names)
    m = MasterSheet(project_id=key)  # never added to the session
    m.built_at, m.signature, m.status, m.note = now(), sig, "ready", "; ".join(data["report"]["notes"])[:300]
    m.grain, m.columns, m.rows, m.messages, m.trace, m.report = (data["grain"], data["columns"], data["rows"], data["messages"],
                                                               data["trace"], data["report"])
    m.company_columns, m.company_rows, m.company_members = data["company_columns"], data["company_rows"], data["company_members"]
    with _lock:
        _combined.pop(key, None)
        _combined[key] = m
        while len(_combined) > MAX_COMBINED:
            _combined.pop(next(iter(_combined)))


def _run_combined(key: str, ids: list, names: dict, sig: str) -> None:
    from .db import SessionLocal
    try:
        with SessionLocal() as db:
            _build_combined(db, key, ids, names, sig)
        _failed.pop(key, None)
    except Exception:
        log.exception("building a combined master sheet failed")
        _failed[key] = sig
    finally:
        with _lock:
            _building.discard(key)


def combined(db: Session, projects: list) -> tuple[MasterSheet | None, bool, bool]:
    """The master of several projects: (the sheet if there is one, whether a newer one is being built, whether the
    last try failed). While a changed one is being built the earlier one is still shown."""
    ids = sorted((p.id for p in projects), key=str)
    names = {p.id: p.name for p in projects}
    sigs = signatures(db, ids)
    sig = hashlib.sha256(repr([(str(i), names[i], sigs[i]) for i in ids]).encode()).hexdigest()
    key = _combined_key(ids)
    m = _combined.get(key)
    if m is not None and m.signature == sig:
        return m, False, False
    if not get_settings().master_auto:  # tests: build right away
        _build_combined(db, key, ids, names, sig)
        return _combined[key], False, False
    if _failed.get(key) == sig:
        return m, False, True
    with _lock:
        start = key not in _building
        _building.add(key)
    if start:
        threading.Thread(target=_run_combined, args=(key, ids, names, sig), daemon=True).start()
    return m, True, False
