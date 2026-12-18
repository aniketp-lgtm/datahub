"""Common contacts: people read from uploaded spreadsheets, gathered across projects.

A sheet counts as a contact list when it has a name column and an email or phone column.
Contacts belong to the file they were read from: a new version replaces them, a file in the
trash hides them, and deleting the file for good deletes them.
"""
import re
import uuid

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import rows as rowlib
from .models import Contact, File, Project

MAX_PER_FILE = 5_000
MAX_READ = 20_000          # rows gathered for one listing
FIELDS = ("email", "phone", "company", "title", "location", "name")   # checked in this order
_WORDS = {
    "email": {"email", "mail", "emailaddress"},
    "phone": {"phone", "mobile", "tel", "telephone", "cell", "whatsapp", "phonenumber", "contactnumber", "mobilenumber"},
    "company": {"company", "organisation", "organization", "firm", "employer", "business", "companyname"},
    "title": {"title", "jobtitle", "role", "position", "designation"},
    "location": {"city", "town", "location", "country", "region"},
    "name": {"name", "fullname", "contact", "contactname", "contactperson", "person"},
}
_FIRST = {"firstname", "givenname", "forename"}
_LAST = {"lastname", "surname", "familyname"}
_split = re.compile(r"[^a-z0-9]+")


def _field_of(header: str) -> str | None:
    words = [w for w in _split.split(header.casefold().replace("e-mail", "email")) if w]
    joined = "".join(words)
    if joined in _FIRST:
        return "first"
    if joined in _LAST:
        return "last"
    for field in FIELDS:
        if joined in _WORDS[field] or (field != "name" and any(w in _WORDS[field] for w in words)):
            return field
    return None


def columns(headers: list[str]) -> dict[str, list[int]] | None:
    """Which columns hold what, or None when the sheet is not a contact list."""
    found: dict[str, list[int]] = {}
    for i, h in enumerate(headers):
        field = _field_of(h)
        if field:
            found.setdefault(field, []).append(i)
    has_name = "name" in found or "first" in found
    return found if has_name and ("email" in found or "phone" in found) else None


def _key(name: str, email: str, phone: str) -> str:
    """Two rows are the same person when the email matches, or (without one) the name and phone."""
    if email:
        return "e:" + email.casefold()
    return "p:" + rowlib.norm(name) + "|" + re.sub(r"\D", "", phone)


def read(filename: str, data: bytes) -> list[dict]:
    out, seen = [], set()
    for sheet in rowlib.parse_sheets(filename, data):
        cols = columns(sheet.headers)
        if cols is None:
            continue

        def cell(cells, field, sep=", "):
            return sep.join(v for v in (cells[i] for i in cols.get(field, [])) if v)

        for row_no, cells in sheet.rows:
            name = cell(cells, "name", " ") or " ".join(v for v in (cell(cells, "first", " "), cell(cells, "last", " ")) if v)
            email = next((v for v in (cells[i] for i in cols.get("email", [])) if "@" in v), "")
            phone = next((v for v in (cells[i] for i in cols.get("phone", [])) if sum(c.isdigit() for c in v) >= 5), "")
            if not name or not (email or phone):
                continue
            key = _key(name, email, phone)
            if key in seen:            # the same person twice in one file is kept once
                continue
            seen.add(key)
            out.append({"sheet": sheet.name[:200], "row_no": row_no, "key": key[:400], "name": name[:300],
                        "email": email[:300], "phone": phone[:100], "company": cell(cells, "company")[:300],
                        "title": cell(cells, "title")[:300], "location": cell(cells, "location")[:300]})
            if len(out) >= MAX_PER_FILE:
                return out
    return out


def extract(db: Session, f: File, data: bytes | None) -> int:
    """Replaces the contacts read from this file. Safe to run again."""
    db.execute(delete(Contact).where(Contact.file_id == f.id))
    if f.file_type != "spreadsheet" or data is None:
        return 0
    found = read(f.name, data)
    if found:
        db.bulk_insert_mappings(Contact, [{"id": uuid.uuid4(), "project_id": f.project_id, "file_id": f.id, **c}
                                          for c in found])
    return len(found)


def gather(db: Session, project_ids) -> list[dict]:
    """One entry per person across the given projects, with every place they were found.
    The details shown are those of the most recently uploaded file; other values are listed as 'also'."""
    q = (select(Contact, File.name, File.uploaded_at, Project.name)
         .join(File, File.id == Contact.file_id).join(Project, Project.id == Contact.project_id)
         .where(Contact.project_id.in_(project_ids), File.deleted_at.is_(None), File.status == "ready")
         .order_by(File.uploaded_at.desc(), Contact.row_no).limit(MAX_READ))
    people: dict[str, dict] = {}
    for c, file_name, uploaded_at, project_name in db.execute(q):
        p = people.get(c.key)
        if p is None:
            p = people[c.key] = {"key": c.key, "name": c.name, "email": c.email, "phone": c.phone, "company": c.company,
                                 "title": c.title, "location": c.location, "latest": uploaded_at, "sources": [],
                                 "also": {}}
        for field in ("phone", "company", "title", "location"):
            value = getattr(c, field)
            if not value:
                continue
            if not p[field]:
                p[field] = value                                   # filled in from an older file
            elif rowlib.norm(value) != rowlib.norm(p[field]):
                seen = p["also"].setdefault(field, [])
                if all(rowlib.norm(value) != rowlib.norm(v) for v in seen):
                    seen.append(value)
        p["sources"].append({"project": {"id": c.project_id, "name": project_name},
                             "file": {"id": c.file_id, "name": file_name}, "sheet": c.sheet, "row": c.row_no})
    return list(people.values())
