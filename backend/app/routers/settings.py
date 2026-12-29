"""My settings: profile, picture, password, appearance, notifications, and a read-only view of my access."""
import io
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, File as UploadField, HTTPException, Response, UploadFile
from fastapi.responses import StreamingResponse
from PIL import Image, UnidentifiedImageError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, notify, prefs
from .. import permissions as perm
from ..db import get_db
from ..models import AccessRequest, Project, ProjectAccess, User, now
from ..schemas import NotificationPrefsIn, PasswordIn, PreferencesIn, ProfileIn
from ..security import current_user, hash_password, start_session, verify_password
from ..storage import get_storage
from .auth import LOCK_MINUTES, MAX_FAILED, user_out

router = APIRouter(prefix="/api/settings", tags=["settings"])
MAX_AVATAR = 2 * 1024 * 1024
ROLE_WORDS = {"admin": "Administrator", "manager": "Manager", "user": "Employee"}


def _info(db: Session, u: User) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "department": u.department, "job_title": u.job_title,
            "phone": u.phone, "system_role": u.system_role, "role_label": ROLE_WORDS[u.system_role],
            "is_project_manager": user_out(db, u)["is_project_manager"],
            "status": "Active" if u.is_active else "Inactive", "created_at": u.created_at,
            "avatar": u.avatar_updated_at.timestamp() if u.avatar_key and u.avatar_updated_at else None,
            "email_verified": u.password_hash is not None}


@router.get("")
def my_settings(user: User = Depends(current_user), db: Session = Depends(get_db)):
    admins = db.execute(select(User.name, User.email).where(User.system_role == "admin", User.is_active)
                        .order_by(User.name)).all()
    return {"profile": _info(db, user), "prefs": prefs.display(user),
            "timezones": sorted(prefs.timezones()),
            "security": {"password_changed_at": user.password_changed_at, "last_login_at": user.last_login_at,
                         "previous_login_at": user.prev_login_at, "min_password": 10},
            "admins": [{"name": a.name, "email": a.email} for a in admins]}


# ---- profile ----

@router.patch("/profile")
def update_profile(body: ProfileIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Only what a person may change about themselves. Email, department and role stay with the administrator."""
    if body.department is not None and body.department.strip() != user.department:
        if user.system_role != "admin":
            raise HTTPException(403, "Only an administrator can change a department")
        user.department = body.department.strip()
    user.name, user.job_title, user.phone = body.name.strip(), body.job_title.strip(), body.phone.strip()
    if not user.name:
        raise HTTPException(422, "Name cannot be empty")
    audit.log(db, user, "Profile updated")
    db.commit()
    return _info(db, user)


def _drop_avatar(user: User) -> None:
    if user.avatar_key:
        try:
            get_storage().delete(user.avatar_key)
        except Exception:
            pass
    user.avatar_key = user.avatar_updated_at = None


@router.post("/avatar")
async def upload_avatar(file: UploadFile = UploadField(...), user: User = Depends(current_user),
                        db: Session = Depends(get_db)):
    data = await file.read(MAX_AVATAR + 1)
    if len(data) > MAX_AVATAR:
        raise HTTPException(413, "The picture is larger than 2 MB")
    try:
        img = Image.open(io.BytesIO(data))
        if img.format not in ("PNG", "JPEG"):
            raise ValueError
        img.load()
    except (UnidentifiedImageError, ValueError, OSError, Image.DecompressionBombError):
        raise HTTPException(415, "Choose a PNG or JPG picture")
    # Re-drawn as a small square PNG: this also strips hidden data (location, etc.) from the photo.
    img = img.convert("RGBA")
    side = min(img.size)
    left, top = (img.width - side) // 2, (img.height - side) // 2
    img = img.crop((left, top, left + side, top + side)).resize((256, 256), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "PNG")
    out.seek(0)
    key = f"avatars/{user.id}/{uuid.uuid4().hex}.png"
    get_storage().put(key, out)
    _drop_avatar(user)
    user.avatar_key, user.avatar_updated_at = key, now()
    audit.log(db, user, "Profile picture changed")
    db.commit()
    return _info(db, user)


@router.delete("/avatar")
def remove_avatar(user: User = Depends(current_user), db: Session = Depends(get_db)):
    _drop_avatar(user)
    audit.log(db, user, "Profile picture removed")
    db.commit()
    return _info(db, user)


@router.get("/avatar")
def get_avatar(user: User = Depends(current_user)):
    """Always the signed-in person's own picture."""
    if not user.avatar_key:
        raise HTTPException(404, "No picture")
    try:
        body = get_storage().open(user.avatar_key)
    except Exception:
        raise HTTPException(404, "No picture")
    return StreamingResponse(body, media_type="image/png",
                             headers={"Cache-Control": "private, max-age=86400", "Content-Disposition": "inline"})


# ---- password and sessions ----

@router.post("/password")
def change_password(body: PasswordIn, response: Response, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    """Only ever changes the signed-in person's own password, after checking the current one."""
    if user.locked_until and user.locked_until > now():
        raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")
    if not verify_password(user.password_hash, body.current):
        user.failed_logins += 1
        if user.failed_logins >= MAX_FAILED:
            user.locked_until, user.failed_logins = now() + timedelta(minutes=LOCK_MINUTES), 0
        audit.log(db, user, "Password change failed", detail="Wrong current password")
        db.commit()
        raise HTTPException(400, "Your current password is not correct")
    if body.new == body.current:
        raise HTTPException(422, "Choose a password that is different from your current one")
    if user.email.split("@")[0].lower() in body.new.lower() and len(user.email.split("@")[0]) >= 4:
        raise HTTPException(422, "The password must not contain your email name")
    user.failed_logins = 0
    user.password_hash = hash_password(body.new)
    user.password_changed_at = user.sessions_valid_from = now()
    audit.log(db, user, "Password changed")
    notify.send(db, [user.id], "security", "Your password was changed",
                "If this was not you, tell an administrator straight away.", "/settings/security")
    db.commit()
    start_session(response, user)  # this device stays signed in, every other one is signed out
    return {"ok": True}


@router.post("/sign-out-others")
def sign_out_others(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    user.sessions_valid_from = now()
    audit.log(db, user, "Signed out of other devices")
    db.commit()
    start_session(response, user)
    return {"ok": True}


# ---- preferences ----

@router.put("/preferences")
def save_preferences(body: PreferencesIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if body.timezone and body.timezone not in prefs.timezones():
        raise HTTPException(422, "Unknown time zone")
    user.prefs = {**(user.prefs or {}), **body.model_dump()}
    db.commit()
    return prefs.display(user)


@router.put("/notifications")
def save_notifications(body: NotificationPrefsIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    user.prefs = {**(user.prefs or {}), "notify_access": body.access, "notify_files": body.files}
    db.commit()
    return prefs.display(user)


# ---- my access (read-only) ----

def _can(db: Session, user: User, p: Project) -> list[dict]:
    viewer = user
    """What this person can do in a project, worked out by the same rules the rest of the site uses."""
    lv = perm.level(db, user, p)
    upload = perm.can_upload(db, user, p)
    pm = lv >= perm.PROJECT_MANAGER
    return [
        {"key": "view", "label": "View", "on": lv >= perm.MEMBER, "note": "See the project and search its files."},
        {"key": "download", "label": "Download", "on": viewer.system_role == "admin",
         "note": "Administrators download freely. Everyone else asks for approval first (Downloads page)."},
        {"key": "upload", "label": "Upload", "on": upload, "note": "Add files and new versions."},
        {"key": "edit", "label": "Edit", "on": upload,
         "note": "Rename, tag and move " + ("any file." if pm else "your own uploads.")},
        {"key": "delete", "label": "Delete", "on": upload,
         "note": "Move " + ("any file" if pm else "your own uploads") + " to the trash. Only administrators delete permanently."},
        {"key": "manage", "label": "Manage", "on": pm,
         "note": "Give access to people below your role and decide access requests."},
    ]


@router.get("/access")
def my_access(user: User = Depends(current_user), db: Session = Depends(get_db)):
    projects = db.scalars(select(Project).where(Project.id.in_(perm.visible_project_ids(db, user)))
                          .order_by(Project.archived, Project.name))
    out = []
    for p in projects:
        grant = perm.grant_of(db, user.id, p.id)
        out.append({"id": p.id, "name": p.name, "description": p.description, "archived": p.archived,
                    "group": p.group.name, "role": perm.role_label(db, user, p),
                    "granted_at": grant.granted_at if grant else None,
                    "via": "Granted to you" if grant else ("Administrator" if user.system_role == "admin"
                                                           else "Manager of this project's group"),
                    "can": _can(db, user, p)})
    reqs = db.execute(select(AccessRequest, Project).join(Project, Project.id == AccessRequest.project_id)
                      .where(AccessRequest.user_id == user.id, Project.deleted_at.is_(None)).order_by(AccessRequest.created_at.desc()).limit(20)).all()
    return {"role": ROLE_WORDS[user.system_role], "is_project_manager": user_out(db, user)["is_project_manager"],
            "status": "Active", "department": user.department, "created_at": user.created_at,
            "projects": out,
            "requests": [{"id": r.id, "project": pr.name, "level": r.level, "reason": r.reason, "status": r.status,
                          "created_at": r.created_at, "decided_at": r.decided_at} for r, pr in reqs],
            "can_request": user.system_role != "admin"}
