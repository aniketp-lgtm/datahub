"""Who may download what. Administrators download freely. Everyone else needs a granted request.

A request climbs: project manager, then manager, then administrator. A step with nobody to decide it is
skipped, and a person's own request starts above their own role. Only the administrator's approval grants."""
import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import DownloadItem, File, GroupManager, Project, ProjectAccess, User, now

STAGES = ["project_manager", "manager", "admin"]
STAGE_LABEL = {"project_manager": "Project manager", "manager": "Manager", "admin": "Administrator"}
DAYS = (1, 7, 30)


def approver_ids(db: Session, project: Project, stage: str, requester_id: uuid.UUID) -> list[uuid.UUID]:
    """The active people who can decide at this step (never the requester)."""
    if stage == "project_manager":
        q = select(ProjectAccess.user_id).join(User, User.id == ProjectAccess.user_id).where(
            ProjectAccess.project_id == project.id, ProjectAccess.level == "project_manager", User.is_active)
    elif stage == "manager":
        q = select(GroupManager.user_id).join(User, User.id == GroupManager.user_id).where(
            GroupManager.group_id == project.group_id, User.system_role == "manager", User.is_active)
    else:
        q = select(User.id).where(User.system_role == "admin", User.is_active)
    return [i for i in db.scalars(q) if i != requester_id]


def first_stage(db: Session, user: User, project: Project) -> str:
    """Where a new request starts: above the requester's own role, skipping steps nobody can decide."""
    if user.system_role == "manager":
        start = 2
    elif db.scalar(select(ProjectAccess.user_id).where(
            ProjectAccess.project_id == project.id, ProjectAccess.user_id == user.id,
            ProjectAccess.level == "project_manager")) is not None:
        start = 1
    else:
        start = 0
    return _from(db, project, start, user.id)


def next_stage(db: Session, project: Project, current: str, requester_id: uuid.UUID) -> str:
    return _from(db, project, STAGES.index(current) + 1, requester_id)


def _from(db: Session, project: Project, index: int, requester_id: uuid.UUID) -> str:
    for stage in STAGES[index:-1]:
        if approver_ids(db, project, stage, requester_id):
            return stage
    return "admin"


def may_decide(db: Session, user: User, project: Project, stage: str, requester_id: uuid.UUID) -> bool:
    return user.id != requester_id and user.is_active and user.id in approver_ids(db, project, stage, requester_id)


def active_grant(db: Session, user: User, file_id: uuid.UUID) -> DownloadItem | None:
    return db.scalar(select(DownloadItem).join(DownloadItem.request).where(
        DownloadItem.file_id == file_id, DownloadItem.state == "granted", DownloadItem.revoked_at.is_(None),
        DownloadItem.expires_at > now(), DownloadItem.request.has(user_id=user.id)).limit(1))


def can_download(db: Session, user: User, file: File) -> bool:
    return user.system_role == "admin" or active_grant(db, user, file.id) is not None


def states(db: Session, user: User, file_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """For each file: free (administrator), granted, pending (a request is on its way) or none."""
    if user.system_role == "admin":
        return {i: "free" for i in file_ids}
    out = {i: "none" for i in file_ids}
    if not file_ids:
        return out
    rows = db.execute(select(DownloadItem.file_id, DownloadItem.state, DownloadItem.expires_at, DownloadItem.revoked_at)
                      .join(DownloadItem.request).where(DownloadItem.file_id.in_(file_ids),
                      DownloadItem.request.has(user_id=user.id), DownloadItem.state.in_(("pending", "granted")))).all()
    for fid, state, exp, revoked in rows:
        if state == "granted" and revoked is None and exp and exp > now():
            out[fid] = "granted"
        elif state == "pending" and out[fid] != "granted":
            out[fid] = "pending"
    return out


def expiry(days: int):
    return now() + timedelta(days=days)
