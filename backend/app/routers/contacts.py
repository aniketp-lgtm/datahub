"""Common contacts: one list of people gathered from the spreadsheets of every project the user can see."""
import uuid
from collections import Counter

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from .. import contacts as lib
from .. import permissions as perm
from ..db import get_db
from ..models import User
from ..rows import norm
from ..security import current_user

router = APIRouter(prefix="/api/contacts", tags=["contacts"])
SORTS = {"name": lambda p: norm(p["name"]), "company": lambda p: (not p["company"], norm(p["company"]), norm(p["name"])),
         "location": lambda p: (not p["location"], norm(p["location"]), norm(p["name"])),
         "projects": lambda p: (len({s["project"]["id"] for s in p["sources"]}), norm(p["name"])),
         "recent": lambda p: p["latest"]}


@router.get("")
def list_contacts(q: str = "", project_id: uuid.UUID | None = None, company: str = "", has: str = "",
                  shared: bool = False, sort: str = "name", order: str = "asc", page: int = Query(1, ge=1),
                  page_size: int = Query(50, ge=1, le=200), user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    """Only contacts from projects the user has access to are read at all, so a project the user
    cannot see contributes nothing: not a contact, not a count, not a project name."""
    people = lib.gather(db, perm.visible_project_ids(db, user))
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
            text = norm(" ".join([p["name"], p["email"], p["phone"], p["company"], p["title"], p["location"],
                                  *[v for vs in p["also"].values() for v in vs]]))
            return all(w in text for w in words)
        return True

    found = [p for p in people if keep(p)]
    found.sort(key=SORTS["name"])
    found.sort(key=SORTS.get(sort, SORTS["name"]), reverse=order == "desc")
    start = (page - 1) * page_size
    return {"total": len(found), "page_size": page_size, "items": found[start:start + page_size],
            "facets": {"projects": sorted(({"id": i, "name": n} for i, n in projects.items()), key=lambda x: norm(x["name"])),
                       "companies": sorted(companies, key=norm)}}
