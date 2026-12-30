"""Common contacts: people read from uploaded spreadsheets, gathered across projects.

A sheet counts as a contact list when it has a name column and an email or phone column.
Contacts belong to the file they were read from: a new version replaces them, a file in the
trash hides them, and deleting the file for good deletes them.
"""
import hashlib
import hmac
import re
import uuid

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import rows as rowlib
from .config import get_settings
from .models import Contact, ContactSuppression, File, Project
from .storage import get_storage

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


def _h(value: str) -> str:
    return hmac.new(get_settings().secret_key.encode(), value.encode(), hashlib.sha256).hexdigest()


def opaque(key: str) -> str:
    """What the website is given instead of the real key (which contains the email)."""
    return _h("k:" + key)


def fingerprints(email: str, key: str) -> set[str]:
    """Scrambled identifiers of a person: their email, and the key used to merge them."""
    out = {_h("k:" + key)}
    if email:
        out.add(_h("e:" + email.casefold()))
    return out


def mask_email(email: str) -> str:
    if "@" not in email:
        return email
    user, domain = email.split("@", 1)
    return (user[:1] + "•••" if user else "•••") + "@" + domain


def mask_phone(phone: str) -> str:
    total, seen = sum(c.isdigit() for c in phone), 0
    out = []
    for ch in phone:
        if ch.isdigit():
            seen += 1
            out.append(ch if seen > total - 3 else "•")
        else:
            out.append(ch)
    return "".join(out)


_IN_TEXT_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Left as they are: dates, and LinkedIn addresses (their ids are long numbers)
_KEEP = re.compile(r"(\b\d{4}-\d{1,2}-\d{1,2}\b|\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b|\S*linkedin\.com/\S*)", re.I)
_NUMBER = re.compile(r"(?<!\d)\+?\(?\d(?:[\d\s().-]*\d)?(?!\d)")


def hide_contacts(text: str, digits: int = 10) -> str:
    """Free text with any email address or phone number written in it partly hidden. A number counts as a phone
    number from `digits` digits (8 when it starts with +)."""
    if not text:
        return text
    if "@" in text:
        text = _IN_TEXT_EMAIL.sub(lambda m: mask_email(m.group()), text)
    if sum(c.isdigit() for c in text) < min(digits, 8):
        return text

    def number(m):
        found = m.group()
        n = sum(c.isdigit() for c in found)
        return mask_phone(found) if n >= (min(digits, 8) if found.startswith("+") else digits) else found

    parts = _KEEP.split(text)  # the kept parts are at the odd places
    return "".join(p if i % 2 else _NUMBER.sub(number, p) for i, p in enumerate(parts))


def suppressed_hashes(db: Session) -> set[str]:
    return set(db.scalars(select(ContactSuppression.hash)))


def suppress(db: Session, rows: list[Contact], reason: str, by) -> uuid.UUID:
    """Removes these rows (one person) and remembers not to read them again."""
    removal = uuid.uuid4()
    hashes: set[str] = set()
    for c in rows:
        hashes |= fingerprints(c.email, c.key)
    first = rows[0]
    initials = "".join(w[0].upper() + "." for w in first.name.split()[:3])
    label = f"{initials} {mask_email(first.email)}".strip()
    for h in hashes:
        db.add(ContactSuppression(removal_id=removal, hash=h, label=label[:200], reason=reason[:300],
                                  removed_by=getattr(by, "id", None)))
    db.execute(delete(Contact).where(Contact.id.in_([c.id for c in rows])))
    return removal


def reindex(db: Session) -> int:
    """Reads every spreadsheet again (used when someone is allowed back into the list)."""
    n = 0
    for f in db.scalars(select(File).where(File.file_type == "spreadsheet", File.deleted_at.is_(None), File.status == "ready",
                                           File.extraction_failed.is_(False))):
        try:
            with get_storage().open(f.storage_key) as src:
                extract(db, f, src.read())
            n += 1
        except Exception:
            continue
    return n


def extract(db: Session, f: File, data: bytes | None) -> int:
    """Replaces the contacts read from this file. Safe to run again."""
    db.execute(delete(Contact).where(Contact.file_id == f.id))
    if f.file_type != "spreadsheet" or data is None:
        return 0
    blocked = suppressed_hashes(db)
    found = [c for c in read(f.name, data) if not (fingerprints(c["email"], c["key"]) & blocked)]
    if found:
        db.bulk_insert_mappings(Contact, [{"id": uuid.uuid4(), "project_id": f.project_id, "file_id": f.id, **c}
                                          for c in found])
    return len(found)


def gather(db: Session, project_ids, key: str | None = None) -> list[dict]:
    """One entry per person across the given projects, with every place they were found.
    The details shown are those of the most recently uploaded file; other values are listed as 'also'."""
    q = (select(Contact, File.name, File.uploaded_at, Project.name)
         .join(File, File.id == Contact.file_id).join(Project, Project.id == Contact.project_id)
         .where(Contact.project_id.in_(project_ids), File.deleted_at.is_(None), File.status == "ready",
                *([Contact.key == key] if key else []))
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
