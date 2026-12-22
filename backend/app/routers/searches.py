"""A person's own recent file searches. Nobody else can see or change them."""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .. import permissions as perm
from ..db import get_db
from ..models import Project, SearchHistory, User, now
from ..security import current_user

router = APIRouter(prefix="/api/search-history", tags=["search history"])
KEEP = 30


class SearchIn(BaseModel):
    query: str = Field(max_length=200)
    project_id: uuid.UUID | None = None


@router.get("")
def recent(project_id: uuid.UUID | None = None, limit: int = 10, user: User = Depends(current_user),
           db: Session = Depends(get_db)):
    """Newest first. With a project, searches made in that project; without, searches made across all files."""
    where = [SearchHistory.user_id == user.id,
             SearchHistory.project_id == project_id if project_id else SearchHistory.project_id.is_(None)]
    rows = db.scalars(select(SearchHistory).where(*where).order_by(SearchHistory.last_used_at.desc())
                      .limit(max(1, min(limit, 30))))
    return [{"id": r.id, "query": r.query, "uses": r.uses, "last_used_at": r.last_used_at} for r in rows]


@router.post("")
def remember(body: SearchIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    text = " ".join(body.query.split())
    if len(text) < 2:
        return {"saved": False}
    if body.project_id:
        perm.get_project(db, user, body.project_id)
    same = db.scalar(select(SearchHistory).where(
        SearchHistory.user_id == user.id, func.lower(SearchHistory.query) == text.lower(),
        SearchHistory.project_id == body.project_id if body.project_id else SearchHistory.project_id.is_(None)))
    if same:
        same.uses, same.last_used_at, same.query = same.uses + 1, now(), text
    else:
        db.add(SearchHistory(user_id=user.id, query=text, project_id=body.project_id))
    db.flush()
    old = db.scalars(select(SearchHistory.id).where(SearchHistory.user_id == user.id)
                     .order_by(SearchHistory.last_used_at.desc()).offset(KEEP)).all()
    if old:
        db.execute(delete(SearchHistory).where(SearchHistory.id.in_(old)))
    db.commit()
    return {"saved": True}


@router.delete("/{item_id}")
def forget(item_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = db.get(SearchHistory, item_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(404, "Not found")
    db.delete(row)
    db.commit()
    return {"ok": True}


@router.delete("")
def forget_all(user: User = Depends(current_user), db: Session = Depends(get_db)):
    n = db.execute(delete(SearchHistory).where(SearchHistory.user_id == user.id)).rowcount
    db.commit()
    return {"removed": n}
