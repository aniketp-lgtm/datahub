from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, prefs, privacy
from ..db import get_db
from ..models import GroupManager, ProjectAccess, User, now
from ..schemas import LoginIn, VerifyIn
from ..security import COOKIE, current_user, hash_password, hash_token, start_session, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])
MAX_FAILED, LOCK_MINUTES = 5, 15


def user_out(db: Session, u: User) -> dict:
    is_pm = db.scalar(select(ProjectAccess.project_id).where(
        ProjectAccess.user_id == u.id, ProjectAccess.level == "project_manager").limit(1)) is not None
    return {"id": u.id, "email": u.email, "name": u.name, "department": u.department,
            "system_role": u.system_role, "is_project_manager": is_pm,
            "avatar": u.avatar_updated_at.timestamp() if u.avatar_key and u.avatar_updated_at else None,
            "prefs": prefs.display(u), "notice_needed": u.notice_version != privacy.NOTICE_VERSION,
            "group_ids": list(db.scalars(select(GroupManager.group_id).where(GroupManager.user_id == u.id)))}


@router.post("/login")
def login(body: LoginIn, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    bad = HTTPException(401, "Wrong email or password")
    if user is None:
        verify_password("$argon2id$v=19$m=65536,t=3,p=4$c29tZXNhbHRzb21lc2FsdA$0000000000000000000000", body.password)
        raise bad
    if user.locked_until and user.locked_until > now():
        raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")
    if not user.is_active or not verify_password(user.password_hash, body.password):
        user.failed_logins += 1
        if user.failed_logins >= MAX_FAILED:
            user.locked_until, user.failed_logins = now() + timedelta(minutes=LOCK_MINUTES), 0
        audit.log(db, user, "Login failed")
        db.commit()
        raise bad
    user.failed_logins, user.locked_until = 0, None
    user.prev_login_at, user.last_login_at = user.last_login_at, now()
    audit.log(db, user, "Logged in")
    db.commit()
    start_session(response, user)
    return user_out(db, user)


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return user_out(db, user)


@router.post("/verify-email")
def verify_email(body: VerifyIn, db: Session = Depends(get_db)):
    """The person opens the emailed link, proves they own the address, and sets a password."""
    user = db.scalar(select(User).where(User.verify_token_hash == hash_token(body.token)))
    if user is None or user.verify_expires is None or user.verify_expires < now() or not user.is_active:
        raise HTTPException(400, "This link is not valid or has expired. Ask an administrator for a new one.")
    user.password_hash = hash_password(body.password)
    user.verify_token_hash = user.verify_expires = None
    user.password_changed_at = now()
    audit.log(db, user, "Email verified")
    db.commit()
    return {"ok": True, "email": user.email}
