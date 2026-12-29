"""The single place that decides access.

Level of a person on a project:
  4 admin · 3 manager of the project's group · 2 project manager · 1 View or Upload grant · 0 nothing
At level 0 the project is reported as "not found", so its existence is not confirmed.
"""
import uuid

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .models import GroupManager, Project, ProjectAccess, User

ADMIN, MANAGER, PROJECT_MANAGER, MEMBER, NONE = 4, 3, 2, 1, 0
LEVEL_NAMES = {4: "Administrator", 3: "Manager", 2: "Project manager", 1: "Member", 0: "No access"}


def not_found():
    return HTTPException(404, "Not found")


def forbidden(msg="Your role does not allow this"):
    return HTTPException(403, msg)


def manages_group(db: Session, user: User, group_id: uuid.UUID) -> bool:
    if user.system_role != "manager":
        return False
    return db.get(GroupManager, (user.id, group_id)) is not None


def grant_of(db: Session, user_id: uuid.UUID, project_id: uuid.UUID) -> ProjectAccess | None:
    return db.get(ProjectAccess, (user_id, project_id))


def level(db: Session, user: User, project: Project) -> int:
    if not user.is_active or project.deleted_at is not None:  # in the trash: gone for everyone until restored
        return NONE
    if user.system_role == "admin":
        return ADMIN
    if manages_group(db, user, project.group_id):
        return MANAGER
    g = grant_of(db, user.id, project.id)
    if g is None:
        return NONE
    return PROJECT_MANAGER if g.level == "project_manager" else MEMBER


def can_upload(db: Session, user: User, project: Project) -> bool:
    lv = level(db, user, project)
    if lv >= PROJECT_MANAGER:
        return True
    return lv == MEMBER and grant_of(db, user.id, project.id).level == "upload"


def role_label(db: Session, user: User, project: Project) -> str:
    lv = level(db, user, project)
    if lv == MEMBER:
        return grant_of(db, user.id, project.id).level.capitalize()
    return LEVEL_NAMES[lv]


def get_project(db: Session, user: User, project_id: uuid.UUID, minimum: int = MEMBER) -> Project:
    """Loads a project, or raises 404 (no access at all) / 403 (level too low)."""
    project = db.get(Project, project_id)
    if project is None:
        raise not_found()
    lv = level(db, user, project)
    if lv == NONE:
        raise not_found()
    if lv < minimum:
        raise forbidden()
    return project


def live_project_ids():
    """Every project that is not in the trash."""
    return select(Project.id).where(Project.deleted_at.is_(None))


def visible_project_ids(db: Session, user: User):
    """A selectable of project ids the user can see, for use inside other queries."""
    if user.system_role == "admin":
        return live_project_ids()
    wanted = Project.id.in_(select(ProjectAccess.project_id).where(ProjectAccess.user_id == user.id))
    if user.system_role == "manager":
        wanted = or_(wanted, Project.group_id.in_(select(GroupManager.group_id).where(GroupManager.user_id == user.id)))
    return live_project_ids().where(wanted)


def managed_project_ids(db: Session, user: User):
    """Project ids where the user is level 2 or above."""
    if user.system_role == "admin":
        return live_project_ids()
    wanted = Project.id.in_(select(ProjectAccess.project_id).where(ProjectAccess.user_id == user.id,
                                                                   ProjectAccess.level == "project_manager"))
    if user.system_role == "manager":
        wanted = or_(wanted, Project.group_id.in_(select(GroupManager.group_id).where(GroupManager.user_id == user.id)))
    return live_project_ids().where(wanted)


def allowed_grant_levels(actor_level: int) -> tuple[str, ...]:
    """Grant only below yourself."""
    if actor_level >= MANAGER:
        return ("view", "upload", "project_manager")
    if actor_level == PROJECT_MANAGER:
        return ("view", "upload")
    return ()


def check_can_change_grant(db: Session, actor: User, target: User, project: Project,
                           existing: ProjectAccess | None, new_level: str | None) -> None:
    """Raises unless the hierarchy allows `actor` to grant, change or revoke `target`'s access.

    Rules: no self-service · target must be below the actor · the level given must be
    below the actor's own · a grant made by someone above the actor cannot be changed.
    """
    actor_level = level(db, actor, project)
    if actor_level < PROJECT_MANAGER:
        raise forbidden()
    if actor.id == target.id:
        raise forbidden("You cannot change your own access")
    if level(db, target, project) >= actor_level:
        raise forbidden("You can only change access for people below your role")
    if new_level is not None and new_level not in allowed_grant_levels(actor_level):
        raise forbidden("You cannot grant that level")
    if existing is not None:
        granter = db.get(User, existing.granted_by)
        if granter is not None and granter.id != actor.id and level(db, granter, project) > actor_level:
            raise forbidden("This access was set by someone above your role")
