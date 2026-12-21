"""Privacy: the notice people accept, the export of their data, erasure, and the clean-up of old data."""
from datetime import timedelta

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from . import audit, contacts
from .config import get_settings
from .models import (AccessRequest, AuditLog, ConsentRecord, Contact, DataRequest, File, Notification,
                     Project, ProjectAccess, User, now)
from .storage import get_storage

NOTICE_VERSION = "2026-12-b"
# Plain wording, one block per heading. A lawyer should review this before real data is stored.
NOTICE = [
    ("What we keep about you", "Your name, work email, department, job title, contact number and profile picture; your password "
     "(stored only in scrambled form); the projects you can reach and what you do in them (uploads, downloads, edits), recorded in "
     "an audit log; your notifications and your display choices."),
    ("Why", "To let you sign in, to give you the project files you are allowed to see, to keep a record of who did what, and "
     "to keep the system secure. We do not use it for anything else."),
    ("Other people's details in files", "Spreadsheets uploaded to DataHub may contain names, emails and phone numbers of clients "
     "and suppliers. DataHub reads these into the Common contacts list for use inside the company. Email addresses and phone numbers "
     "are hidden there unless someone with upload rights chooses to show them, and each time this is recorded. Anyone can ask to be "
     "removed from the list, and will not be read in again."),
    ("Who can see it", "Only people the administrators have given access to a project can see that project's files and contacts. "
     "Administrators can see account details."),
    ("How long", "Notifications are deleted after a few months. When an account is deactivated, its personal details are removed "
     "after a retention period. The audit log is kept for security and legal reasons."),
    ("Your rights", "You can see and correct your details in Settings, download a copy of your data, ask for your account and "
     "data to be erased, withdraw your consent, and complain. Requests are answered within the time stated on the request."),
]


def contact_email() -> str:
    return get_settings().grievance_email


def accept_notice(db: Session, user: User) -> None:
    user.notice_version, user.notice_at = NOTICE_VERSION, now()
    db.add(ConsentRecord(user_id=user.id, action="accepted", version=NOTICE_VERSION))
    audit.log(db, user, "Privacy notice accepted", detail=NOTICE_VERSION)


def export(db: Session, user: User) -> dict:
    """Everything held about one person, in a readable file. Never includes the password."""
    projects = {p.id: p.name for p in db.scalars(select(Project))}
    grants = db.scalars(select(ProjectAccess).where(ProjectAccess.user_id == user.id))
    reqs = db.scalars(select(AccessRequest).where(AccessRequest.user_id == user.id))
    own_audit = db.scalars(select(AuditLog).where(AuditLog.user_id == user.id).order_by(AuditLog.at.desc()).limit(2000))
    uploads = db.execute(select(File.name, File.project_id, File.uploaded_at).where(File.uploaded_by == user.id)
                         .order_by(File.uploaded_at.desc()))
    held_as_contact = db.scalars(select(Contact).where(func.lower(Contact.email) == user.email.lower())) if user.email else []
    return {
        "exported_at": now().isoformat(),
        "account": {"id": str(user.id), "name": user.name, "email": user.email, "department": user.department,
                    "job_title": user.job_title, "phone": user.phone, "role": user.system_role,
                    "active": user.is_active, "created_at": user.created_at.isoformat(),
                    "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
                    "password_changed_at": user.password_changed_at.isoformat() if user.password_changed_at else None,
                    "has_profile_picture": bool(user.avatar_key)},
        "preferences": user.prefs or {},
        "privacy": {"notice_version_accepted": user.notice_version,
                    "accepted_at": user.notice_at.isoformat() if user.notice_at else None,
                    "consent_history": [{"action": c.action, "version": c.version, "at": c.at.isoformat()}
                                        for c in db.scalars(select(ConsentRecord).where(ConsentRecord.user_id == user.id)
                                                            .order_by(ConsentRecord.at))],
                    "requests": [{"ref": r.ref, "kind": r.kind, "subject": r.subject, "status": r.status,
                                  "created_at": r.created_at.isoformat()}
                                 for r in db.scalars(select(DataRequest).where(DataRequest.user_id == user.id))]},
        "project_access": [{"project": projects.get(g.project_id, ""), "level": g.level,
                            "granted_at": g.granted_at.isoformat()} for g in grants],
        "access_requests": [{"project": projects.get(r.project_id, ""), "level": r.level, "reason": r.reason,
                             "status": r.status, "created_at": r.created_at.isoformat()} for r in reqs],
        "files_uploaded": [{"name": n, "project": projects.get(pid, ""), "uploaded_at": at.isoformat()}
                           for n, pid, at in uploads],
        "notifications": [{"title": n.title, "at": n.created_at.isoformat()} for n in db.scalars(
            select(Notification).where(Notification.user_id == user.id).order_by(Notification.created_at.desc()).limit(500))],
        "activity_log": [{"at": a.at.isoformat(), "action": a.action, "detail": a.detail} for a in own_audit],
        "appears_in_contact_lists": [{"name": c.name, "email": c.email, "phone": c.phone, "company": c.company,
                                      "project": projects.get(c.project_id, "")} for c in held_as_contact],
    }


def erase(db: Session, user: User, by: User | None) -> None:
    """Removes the personal details of a person but keeps the records that others rely on
    (who uploaded what stays, under a neutral name). The caller commits."""
    old_email, tag = user.email, str(user.id)[:8]
    if user.avatar_key:
        try:
            get_storage().delete(user.avatar_key)
        except Exception:
            pass
    user.name, user.email = "Deleted user", f"deleted-{tag}@erased.invalid"
    user.department = user.job_title = user.phone = ""
    user.avatar_key = user.avatar_updated_at = user.password_hash = None
    user.verify_token_hash = user.verify_expires = None
    user.prefs, user.is_active, user.erased_at = {}, False, now()
    user.deactivated_at = user.deactivated_at or now()
    user.sessions_valid_from = now()
    db.execute(delete(ProjectAccess).where(ProjectAccess.user_id == user.id))
    db.execute(delete(AccessRequest).where(AccessRequest.user_id == user.id))
    db.execute(delete(Notification).where(Notification.user_id == user.id))
    # their details as a contact in spreadsheets, and their email inside audit text
    mine = list(db.scalars(select(Contact).where(func.lower(Contact.email) == old_email.lower()))) if old_email else []
    for key in {c.key for c in mine}:
        contacts.suppress(db, [c for c in mine if c.key == key], "Account erased", by)
    if old_email:
        db.execute(update(AuditLog).where(AuditLog.detail.ilike(f"%{old_email}%")).values(
            detail=func.replace(func.lower(AuditLog.detail), old_email.lower(), "[erased]")))
    db.execute(update(DataRequest).where(DataRequest.user_id == user.id, DataRequest.kind == "grievance").values(body=""))
    audit.log(db, by or user, "Personal data erased", detail=f"account {tag}")


def clean_up(db: Session) -> dict:
    """Runs daily: removes old notifications and erases accounts deactivated long ago."""
    s = get_settings()
    n1 = db.execute(delete(Notification).where(
        Notification.read_at.is_not(None), Notification.created_at < now() - timedelta(days=s.retention_read_notifications_days))).rowcount
    n2 = db.execute(delete(Notification).where(
        Notification.created_at < now() - timedelta(days=s.retention_notifications_days))).rowcount
    old = db.scalars(select(User).where(User.is_active.is_(False), User.erased_at.is_(None), User.deactivated_at.is_not(None),
                                        User.deactivated_at < now() - timedelta(days=s.retention_deactivated_days)))
    erased = 0
    for u in list(old):
        erase(db, u, None)
        erased += 1
    db.commit()
    return {"notifications": (n1 or 0) + (n2 or 0), "accounts": erased}
