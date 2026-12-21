"""Common contacts: one list of people gathered from the spreadsheets of every project the user can see."""
import hashlib
import uuid
from collections import Counter

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from .. import contacts as lib
from .. import permissions as perm
from ..db import get_db
from ..models import Contact, ContactSuppression, Project, User
from ..rows import norm
from ..security import current_user, require_admin

router = APIRouter(prefix="/api/contacts", tags=["contacts"])
SORTS = {"name": lambda p: norm(p["name"]), "company": lambda p: (not p["company"], norm(p["company"]), norm(p["name"])),
         "location": lambda p: (not p["location"], norm(p["location"]), norm(p["name"])),
         "projects": lambda p: (len({s["project"]["id"] for s in p["sources"]}), norm(p["name"])),
         "recent": lambda p: p["latest"]}


class KeyIn(BaseModel):
    key: str = Field(max_length=400)
    reason: str = Field(default="", max_length=300)


def _ref(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:8]


def _can_reveal(db: Session, user: User, person: dict, cache: dict) -> bool:
    """Contact details are for people who can upload to at least one of the projects the person was found in."""
    for s in person["sources"]:
        pid = s["project"]["id"]
        if pid not in cache:
            project = db.get(Project, pid)
            cache[pid] = project is not None and perm.can_upload(db, user, project)
        if cache[pid]:
            return True
    return False


@router.get("")
def list_contacts(q: str = "", project_id: uuid.UUID | None = None, company: str = "", has: str = "",
                  shared: bool = False, sort: str = "name", order: str = "asc", page: int = Query(1, ge=1),
                  page_size: int = Query(50, ge=1, le=200), user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    """Only contacts from projects the user has access to are read at all, so a project the user
    cannot see contributes nothing: not a contact, not a count, not a project name.
    Emails and phone numbers are shown masked; they are searchable and revealable only by people who may reveal them."""
    people = lib.gather(db, perm.visible_project_ids(db, user))
    cache: dict = {}
    for p in people:
        p["can_reveal"] = _can_reveal(db, user, p, cache)
    projects, companies = {}, Counter()
    for p in people:
        for s in p["sources"]:
            projects[s["project"]["id"]] = s["project"]["name"]
        if p["company"]:
            companies[p["company"]] += 1
    words = [norm(w) for w in q.split()]

    def keep(p):
        if project_id and all(s["project"]["id"] != project_id for s in p["sources"]):
            return False
        if company and norm(p["company"]) != norm(company):
            return False
        if has in ("email", "phone") and not p[has]:
            return False
        if shared and len({s["project"]["id"] for s in p["sources"]}) < 2:
            return False
        if words:
            parts = [p["name"], p["company"], p["title"], p["location"]]
            if p["can_reveal"]:
                parts += [p["email"], p["phone"], *[v for vs in p["also"].values() for v in vs]]
            else:
                parts += [v for f, vs in p["also"].items() if f != "phone" for v in vs]
            text = norm(" ".join(parts))
            return all(w in text for w in words)
        return True

    found = [p for p in people if keep(p)]
    found.sort(key=SORTS["name"])
    found.sort(key=SORTS.get(sort, SORTS["name"]), reverse=order == "desc")
    start = (page - 1) * page_size
    items = []
    for p in found[start:start + page_size]:
        items.append({**p, "key": lib.opaque(p["key"]), "email": lib.mask_email(p["email"]), "phone": lib.mask_phone(p["phone"]),
                      "also": {f: ([lib.mask_phone(v) for v in vs] if f == "phone" else vs) for f, vs in p["also"].items()},
                      "has_email": bool(p["email"]), "masked": True})
    return {"total": len(found), "page_size": page_size, "items": items, "can_remove": user.system_role == "admin",
            "facets": {"projects": sorted(({"id": i, "name": n} for i, n in projects.items()), key=lambda x: norm(x["name"])),
                       "companies": sorted(companies, key=norm)}}


@router.post("/reveal")
def reveal(body: KeyIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Shows one person's email and phone, and records that it was done."""
    p = next((x for x in lib.gather(db, perm.visible_project_ids(db, user)) if lib.opaque(x["key"]) == body.key), None)
    if p is None:
        raise HTTPException(404, "Not found")
    if not _can_reveal(db, user, p, {}):
        raise perm.forbidden("Contact details are shown to people who can upload to the project")
    audit.log(db, user, "Contact details viewed", project_id=p["sources"][0]["project"]["id"],
              detail=f"contact {_ref(p['key'])}" + (f", {p['company']}" if p["company"] else ""))
    db.commit()
    return {"key": body.key, "email": p["email"], "phone": p["phone"], "also": p["also"]}


@router.post("/remove")
def remove(body: KeyIn, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Takes a person out of Common contacts for good: they are not read in again from any file."""
    real = next((k for k in db.scalars(select(Contact.key).distinct()) if lib.opaque(k) == body.key), None)
    rows = list(db.scalars(select(Contact).where(Contact.key == real))) if real else []
    if not rows:
        raise HTTPException(404, "Not found")
    lib.suppress(db, rows, body.reason.strip(), admin)
    audit.log(db, admin, "Contact removed from Common contacts", detail=f"contact {_ref(real)}"
              + (f": {body.reason.strip()}" if body.reason.strip() else ""))
    db.commit()
    return {"removed": len(rows)}


@router.get("/removed")
def removed(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.execute(select(ContactSuppression.removal_id, func.min(ContactSuppression.label),
                             func.min(ContactSuppression.reason), func.min(ContactSuppression.created_at))
                      .group_by(ContactSuppression.removal_id).order_by(func.min(ContactSuppression.created_at).desc())).all()
    return [{"id": r[0], "label": r[1], "reason": r[2], "removed_at": r[3]} for r in rows]


@router.post("/removed/{removal_id}/restore")
def restore(removal_id: uuid.UUID, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Lets a person back in. The spreadsheets are read again so they reappear straight away."""
    gone = db.query(ContactSuppression).filter(ContactSuppression.removal_id == removal_id).delete()
    if not gone:
        raise HTTPException(404, "Not found")
    audit.log(db, admin, "Contact allowed back into Common contacts", detail=f"removal {str(removal_id)[:8]}")
    db.flush()
    lib.reindex(db)
    db.commit()
    return {"ok": True}
