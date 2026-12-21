import hashlib
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .models import User

COOKIE = "dh_session"
_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(hashed: str | None, password: str) -> bool:
    if not hashed:
        return False
    try:
        return _hasher.verify(hashed, password)
    except (VerifyMismatchError, Exception):
        return False


def new_token() -> tuple[str, str]:
    """Returns (token to send by email, hash to store)."""
    token = secrets.token_urlsafe(32)
    return token, hashlib.sha256(token.encode()).hexdigest()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def make_jwt(payload: dict, seconds: int) -> str:
    t = datetime.now(timezone.utc)
    data = {**payload, "iat": int(t.timestamp()), "t": t.timestamp(), "exp": t + timedelta(seconds=seconds)}
    return jwt.encode(data, get_settings().secret_key, algorithm="HS256")


def read_jwt(token: str) -> dict | None:
    try:
        return jwt.decode(token, get_settings().secret_key, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Login check. The user is loaded fresh on every request, so deactivation is immediate."""
    data = read_jwt(request.cookies.get(COOKIE, ""))
    if not data or data.get("kind") != "session":
        raise HTTPException(401, "Please log in")
    user = db.get(User, data.get("sub"))
    if user is None or not user.is_active:
        raise HTTPException(401, "Please log in")
    if user.sessions_valid_from is not None and data.get("t", 0) < user.sessions_valid_from.timestamp():
        raise HTTPException(401, "Please log in")  # signed out from another device
    return user


def start_session(response, user: User) -> None:
    """Sets the sign-in cookie."""
    s = get_settings()
    token = make_jwt({"kind": "session", "sub": str(user.id)}, s.session_hours * 3600)
    response.set_cookie(COOKIE, token, max_age=s.session_hours * 3600, httponly=True,
                        secure=s.cookie_secure, samesite="lax", path="/")


def require_admin(user: User = Depends(current_user)) -> User:
    if user.system_role != "admin":
        raise HTTPException(403, "Administrators only")
    return user
