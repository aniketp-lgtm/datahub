"""In-site notifications. Each is addressed to one person and only says what that person may know."""
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import prefs
from .models import GroupManager, Notification, Project, ProjectAccess, User


def send(db: Session, user_ids, kind: str, title: str, body: str = "", link: str = "", skip=None) -> list[uuid.UUID]:
    """Adds notifications to the current transaction (the caller commits).
    People who switched this category off in Settings are skipped; security notices cannot be switched off. Returns who was told."""
    ids = {u for u in user_ids if u is not None and u != skip}
    category = prefs.category_of(kind)
    if ids and category != "security":
        off = {r.id for r in db.execute(select(User.id).where(User.id.in_(ids),
               User.prefs[("notify_" + category)].astext == "false"))}
        ids -= off
    for uid in ids:
        db.add(Notification(user_id=uid, kind=kind, title=title[:300], body=body[:500], link=link[:300]))
    return list(ids)


def deciders(db: Session, project: Project) -> list[uuid.UUID]:
    """The people who act on a project: its project manager and the managers of its group.
    Administrators are only used when there is nobody else."""
    ids = list(db.scalars(select(ProjectAccess.user_id).join(User, User.id == ProjectAccess.user_id).where(
        ProjectAccess.project_id == project.id, ProjectAccess.level == "project_manager", User.is_active)))
    ids += list(db.scalars(select(GroupManager.user_id).join(User, User.id == GroupManager.user_id).where(
        GroupManager.group_id == project.group_id, User.system_role == "manager", User.is_active)))
    if not ids:
        ids = list(db.scalars(select(User.id).where(User.system_role == "admin", User.is_active)))
    return ids
