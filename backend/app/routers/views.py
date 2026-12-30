"""Saved views of the searchable tables: each person's own, and the ones shared with everyone on the project(s).
A shared view is cut down, on the server, to what the person opening it may see."""
import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from .. import permissions as perm
from .. import records
from ..contacts import hide_contacts
from ..db import get_db
from ..models import Project, SavedView, User
from ..rows import norm
from ..security import current_user

router = APIRouter(prefix="/api", tags=["saved views"])

SCOPE = "^(people|companies|firmographics|messages|records)$"
MAX_VIEWS = 30
OWN = ""          # the name under which a person's own highlight rules are kept


class ViewIn(BaseModel):
    scope: str = Field(pattern=SCOPE)
    name: str = Field(max_length=60)
    state: dict
    shared: bool = False


def _hidden_column(name: str) -> bool:
    n = norm(str(name))
    return bool(records._EMAIL_COL.search(n) or records._PHONE_COL.search(n))


def discreet(state: dict) -> tuple[dict, bool]:
    """A view as someone who may not see contact details gets it: nothing that asks what a hidden column holds, and
    any address or number typed into it hidden. Returns the view and whether anything was taken out or changed."""
    def presence(conds) -> bool:
        return bool(conds) and all(isinstance(c, dict) and c.get("op") in records.PRESENCE for c in conds)

    def clean(x):
        if isinstance(x, str):
            return hide_contacts(x, digits=7)
        if isinstance(x, list):
            return [clean(v) for v in x]
        if isinstance(x, dict):
            return {k: clean(v) for k, v in x.items()}
        return x

    out = dict(state)
    lists = lambda key: [x for x in out.get(key) or [] if isinstance(x, dict)]
    out["filters"] = [f for f in lists("filters") if not _hidden_column(f.get("col")) or presence(f.get("conds"))]
    out["highlights"] = [h for h in lists("highlights") if not _hidden_column(h.get("col")) or h.get("op") in records.PRESENCE]
    groups = [{**g, "rules": [r for r in g.get("rules") or [] if not _hidden_column(r.get("col")) or r.get("op") in records.PRESENCE]}
              for g in lists("groups")]
    out["groups"] = [g for g in groups if g["rules"]]
    out["sorts"] = [s for s in lists("sorts") if not _hidden_column(s.get("col"))]
    if _hidden_column(out.get("groupBy") or ""):
        out["groupBy"] = None
    out["collapsed"] = out.get("collapsed") or []
    words = [w for w in str(out.get("q") or "").split() if not (":" in w and _hidden_column(w.split(":")[0].lstrip("-")))]
    if len(words) != len(str(out.get("q") or "").split()):
        out["q"] = " ".join(words)
    cleaned = clean(out)
    before = {**{k: [] for k in ("filters", "highlights", "groups", "sorts", "collapsed")}, **state}
    return cleaned, any(cleaned.get(k) != before.get(k) for k in ("filters", "highlights", "groups", "sorts", "q", "exclude", "groupBy", "collapsed"))


def _projects(db: Session, user: User, projects: str) -> tuple[list[Project], str]:
    """The project(s) of the table, each checked, and how several are written down ("" for one)."""
    try:
        ids = sorted({uuid.UUID(x) for x in projects.split(",") if x}, key=str)
    except ValueError:
        raise HTTPException(400, "Choose the projects again")
    if not ids or len(ids) > 100:
        raise HTTPException(400, "Choose the projects again")
    ps = [perm.get_project(db, user, i) for i in ids]   # 404 for any the person cannot see
    return ps, "" if len(ps) == 1 else ",".join(str(i) for i in ids)


def _rows(db: Session, ps: list[Project], key: str, scope: str):
    return select(SavedView).where(SavedView.project_id == ps[0].id, SavedView.projects_key == key, SavedView.scope == scope)


@router.get("/views")
def list_views(projects: str = Query(max_length=8000), scope: str = Query(pattern=SCOPE), user: User = Depends(current_user),
               db: Session = Depends(get_db)):
    ps, key = _projects(db, user, projects)
    reveal = all(perm.can_upload(db, user, p) for p in ps)
    manager = all(perm.level(db, user, p) >= perm.PROJECT_MANAGER for p in ps)
    found = db.execute(_rows(db, ps, key, scope).add_columns(User.name).join(User, User.id == SavedView.user_id)
                       .where((SavedView.user_id == user.id) | SavedView.shared).order_by(SavedView.name, User.name)).all()
    out, own = [], {}
    for view, owner in found:
        mine = view.user_id == user.id
        if view.name == OWN:
            if mine:
                own = view.state
            continue
        state, partial, name = view.state, False, view.name
        if not mine and not reveal:
            state, partial = discreet(state)
            name, owner = hide_contacts(name, digits=7), hide_contacts(owner, digits=7)
        out.append({"name": name, "state": state, "shared": view.shared, "mine": mine, "partial": partial,
                    "owner": view.user_id, "by": "" if mine else owner, "can_delete": mine or manager})
    return {"views": out, "own": own}


@router.put("/views")
def save_view(body: ViewIn, projects: str = Query(max_length=8000), user: User = Depends(current_user), db: Session = Depends(get_db)):
    ps, key = _projects(db, user, projects)
    name = body.name.strip()
    if len(json.dumps(body.state)) > 200_000:
        raise HTTPException(400, "This view has too many ticked values to save")
    shared = body.shared and name != OWN
    row = db.get(SavedView, (user.id, ps[0].id, body.scope, name, key))
    was = bool(row and row.shared)
    if row is None:
        if name != OWN and len(db.scalars(_rows(db, ps, key, body.scope).where(SavedView.user_id == user.id, SavedView.name != OWN)).all()) >= MAX_VIEWS:
            raise HTTPException(409, f"You can keep {MAX_VIEWS} views here. Delete one first.")
        db.add(SavedView(user_id=user.id, project_id=ps[0].id, projects_key=key, scope=body.scope, name=name, state=body.state, shared=shared))
    else:
        row.state, row.shared = body.state, shared
    if shared or was:
        what = "Shared view saved" if shared and was else "View shared" if shared else "View no longer shared"
        audit.log(db, user, what, project_id=ps[0].id, detail=f"{name} · {', '.join(p.name for p in ps)}"[:2000])
    db.commit()
    return {"ok": True}


@router.delete("/views")
def delete_view(projects: str = Query(max_length=8000), scope: str = Query(pattern=SCOPE), name: str = Query(max_length=60),
                owner: uuid.UUID | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ps, key = _projects(db, user, projects)
    who = owner or user.id
    row = db.get(SavedView, (who, ps[0].id, scope, name, key))
    if row is None:
        return {"ok": True}
    if who != user.id and not (row.shared and all(perm.level(db, user, p) >= perm.PROJECT_MANAGER for p in ps)):
        raise perm.forbidden()
    if row.shared:
        audit.log(db, user, "Shared view deleted", project_id=ps[0].id, detail=f"{name} · {', '.join(p.name for p in ps)}"[:2000])
    db.delete(row)
    db.commit()
    return {"ok": True}
