from sqlalchemy import or_, update
from sqlalchemy.orm import Session

from .models import AuditLog, Register


def log(db: Session, user, action: str, *, project_id=None, file_id=None, detail: str = "") -> None:
    """Adds an audit entry to the current transaction (the caller commits)."""
    db.add(AuditLog(user_id=getattr(user, "id", None), action=action, project_id=project_id,
                    file_id=file_id, detail=detail[:2000]))
    # Anything worth logging also means the Google Sheets registers are out of date.
    db.execute(update(Register).where(Register.dirty.is_(False),
                                      or_(Register.project_id.is_(None), Register.project_id == project_id))
               .values(dirty=True))
