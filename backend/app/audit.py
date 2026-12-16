from sqlalchemy.orm import Session

from .models import AuditLog


def log(db: Session, user, action: str, *, project_id=None, file_id=None, detail: str = "") -> None:
    """Adds an audit entry to the current transaction (the caller commits)."""
    db.add(AuditLog(user_id=getattr(user, "id", None), action=action, project_id=project_id,
                    file_id=file_id, detail=detail[:2000]))
