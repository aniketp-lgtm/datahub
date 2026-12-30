"""Database tables."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import (BigInteger, Boolean, CheckConstraint, Computed, DateTime, ForeignKey, Index, Integer, LargeBinary,
                        String, Text, UniqueConstraint, text)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

SYSTEM_ROLES = ("admin", "manager", "user")
ACCESS_LEVELS = ("view", "upload", "project_manager")
FILE_TYPES = ("spreadsheet", "presentation", "pdf", "word", "audio")
FILE_STATUSES = ("processing", "ready", "rejected")


def now() -> datetime:
    return datetime.now(timezone.utc)


def pk():
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def fk(target: str, **kw):
    return mapped_column(UUID(as_uuid=True), ForeignKey(target, ondelete=kw.pop("ondelete", "RESTRICT")), **kw)


def in_list(col: str, values) -> str:
    return f"{col} in ({', '.join(repr(v) for v in values)})"


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = pk()
    email: Mapped[str] = mapped_column(String(320), unique=True)  # stored lower-case
    name: Mapped[str] = mapped_column(String(200))
    department: Mapped[str] = mapped_column(String(200), default="")
    password_hash: Mapped[str | None] = mapped_column(String(300))
    system_role: Mapped[str] = mapped_column(String(20), default="user")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    verify_token_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    verify_expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    phone: Mapped[str] = mapped_column(String(40), default="")
    job_title: Mapped[str] = mapped_column(String(200), default="")
    avatar_key: Mapped[str | None] = mapped_column(String(300))
    avatar_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    prev_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sessions_valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # older sign-ins are refused
    notice_version: Mapped[str | None] = mapped_column(String(20))  # privacy notice this person accepted
    notice_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    prefs: Mapped[dict] = mapped_column(JSONB, default=dict)  # theme, time zone, formats, notification choices
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (CheckConstraint(in_list("system_role", SYSTEM_ROLES), name="ck_users_role"),)


class ProjectGroup(Base):
    __tablename__ = "project_groups"
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(200), unique=True)


class GroupManager(Base):
    __tablename__ = "group_managers"
    user_id: Mapped[uuid.UUID] = fk("users.id", primary_key=True, ondelete="CASCADE")
    group_id: Mapped[uuid.UUID] = fk("project_groups.id", primary_key=True, ondelete="CASCADE")


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    group_id: Mapped[uuid.UUID] = fk("project_groups.id", index=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[uuid.UUID] = fk("users.id")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # A deleted project sits in the trash: nobody can reach it or anything in it, and an administrator can restore it.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    group: Mapped[ProjectGroup] = relationship()
    __table_args__ = (Index("uq_projects_group_name", "group_id", "name", unique=True,
                            postgresql_where=text("deleted_at IS NULL")),)


class ProjectPin(Base):
    """A project a person keeps at the top of their own list."""
    __tablename__ = "project_pins"
    user_id: Mapped[uuid.UUID] = fk("users.id", primary_key=True, ondelete="CASCADE")
    project_id: Mapped[uuid.UUID] = fk("projects.id", primary_key=True, ondelete="CASCADE")


class SavedView(Base):
    """A named set of filters and sorts a person keeps for one table of a project."""
    __tablename__ = "saved_views"
    user_id: Mapped[uuid.UUID] = fk("users.id", primary_key=True, ondelete="CASCADE")
    project_id: Mapped[uuid.UUID] = fk("projects.id", primary_key=True, ondelete="CASCADE")
    scope: Mapped[str] = mapped_column(String(20), primary_key=True)  # people, companies or records
    name: Mapped[str] = mapped_column(String(60), primary_key=True)
    projects_key: Mapped[str] = mapped_column(String(4000), primary_key=True, default="", server_default="")  # several projects in one table
    state = mapped_column(JSONB, nullable=False)
    shared: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))


class RecordComment(Base):
    """A comment on a person or company of the master sheet, kept against who they are (see identity.py)."""
    __tablename__ = "record_comments"
    id: Mapped[uuid.UUID] = pk()
    project_id: Mapped[uuid.UUID] = fk("projects.id", ondelete="CASCADE", index=True)
    kind: Mapped[str] = mapped_column(String(10))          # "person" or "company"
    strong = mapped_column(JSONB, nullable=False)           # digests of what the record is known by
    weak = mapped_column(JSONB, nullable=False)
    label: Mapped[str] = mapped_column(String(200))
    text: Mapped[str] = mapped_column(Text)
    user_id: Mapped[uuid.UUID] = fk("users.id")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[uuid.UUID | None] = fk("users.id", nullable=True)
    user: Mapped["User"] = relationship(foreign_keys=[user_id])


class ProjectAccess(Base):
    __tablename__ = "project_access"
    user_id: Mapped[uuid.UUID] = fk("users.id", primary_key=True, ondelete="CASCADE")
    project_id: Mapped[uuid.UUID] = fk("projects.id", primary_key=True, ondelete="CASCADE")
    level: Mapped[str] = mapped_column(String(20))
    granted_by: Mapped[uuid.UUID] = fk("users.id")
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (CheckConstraint(in_list("level", ACCESS_LEVELS), name="ck_access_level"),)


class AccessRequest(Base):
    __tablename__ = "access_requests"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id", ondelete="CASCADE")
    project_id: Mapped[uuid.UUID] = fk("projects.id", ondelete="CASCADE", index=True)
    level: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(20), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    decided_by: Mapped[uuid.UUID | None] = fk("users.id", nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint("level in ('view', 'upload')", name="ck_request_level"),
        CheckConstraint("status in ('pending', 'approved', 'declined')", name="ck_request_status"),
        Index("uq_request_pending", "user_id", "project_id", unique=True, postgresql_where="status = 'pending'"),
    )


class Folder(Base):
    __tablename__ = "folders"
    id: Mapped[uuid.UUID] = pk()
    project_id: Mapped[uuid.UUID] = fk("projects.id", ondelete="CASCADE", index=True)
    parent_id: Mapped[uuid.UUID | None] = fk("folders.id", nullable=True, ondelete="CASCADE")
    name: Mapped[str] = mapped_column(String(200))
    created_by: Mapped[uuid.UUID | None] = fk("users.id", nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, server_default=text("now()"))
    updated_by: Mapped[uuid.UUID | None] = fk("users.id", nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_by: Mapped[uuid.UUID | None] = fk("users.id", nullable=True)
    trash_batch: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)  # items deleted together


class File(Base):
    __tablename__ = "files"
    id: Mapped[uuid.UUID] = pk()
    project_id: Mapped[uuid.UUID] = fk("projects.id", index=True)
    folder_id: Mapped[uuid.UUID | None] = fk("folders.id", nullable=True, ondelete="SET NULL")
    name: Mapped[str] = mapped_column(String(300))
    file_type: Mapped[str] = mapped_column(String(20))
    mime_type: Mapped[str] = mapped_column(String(200), default="application/octet-stream")
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    checksum: Mapped[str] = mapped_column(String(64), index=True)
    storage_key: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), default="processing")
    status_note: Mapped[str] = mapped_column(String(300), default="")
    extraction_failed: Mapped[bool] = mapped_column(Boolean, default=False)
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    uploaded_by: Mapped[uuid.UUID] = fk("users.id")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_by: Mapped[uuid.UUID | None] = fk("users.id", nullable=True)
    updated_by: Mapped[uuid.UUID | None] = fk("users.id", nullable=True)
    trash_batch: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)  # deleted with a folder
    extracted_text: Mapped[str | None] = mapped_column(Text)
    text_sketch = mapped_column(ARRAY(BigInteger))  # fingerprint of the text, for "similar content" checks
    search_vector = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', name || ' ' || coalesce(extracted_text, ''))", persisted=True))
    project: Mapped[Project] = relationship()
    uploader: Mapped[User] = relationship(foreign_keys=[uploaded_by])
    editor: Mapped[User | None] = relationship(foreign_keys=[updated_by])
    tags: Mapped[list["Tag"]] = relationship(secondary="file_tags", order_by="Tag.name")
    versions: Mapped[list["FileVersion"]] = relationship(order_by="FileVersion.version_no", cascade="all, delete-orphan")
    link: Mapped["SheetLink | None"] = relationship(back_populates="file", uselist=False, cascade="all, delete-orphan")
    __table_args__ = (
        CheckConstraint(in_list("file_type", FILE_TYPES), name="ck_files_type"),
        CheckConstraint(in_list("status", FILE_STATUSES), name="ck_files_status"),
        Index("ix_files_search", "search_vector", postgresql_using="gin"),
        # The same content cannot be live twice in one project, even if two uploads arrive together.
        Index("uq_files_project_checksum", "project_id", "checksum", unique=True,
              postgresql_where="deleted_at IS NULL AND status <> 'rejected'"),
    )


class FileVersion(Base):
    __tablename__ = "file_versions"
    id: Mapped[uuid.UUID] = pk()
    file_id: Mapped[uuid.UUID] = fk("files.id", ondelete="CASCADE", index=True)
    version_no: Mapped[int] = mapped_column(Integer)
    storage_key: Mapped[str] = mapped_column(String(300))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    checksum: Mapped[str] = mapped_column(String(64))
    uploaded_by: Mapped[uuid.UUID] = fk("users.id")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    uploader: Mapped[User] = relationship()
    __table_args__ = (UniqueConstraint("file_id", "version_no", name="uq_file_version"),)


class Tag(Base):
    __tablename__ = "tags"
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(60), unique=True)  # stored lower-case


class FileTag(Base):
    __tablename__ = "file_tags"
    file_id: Mapped[uuid.UUID] = fk("files.id", primary_key=True, ondelete="CASCADE")
    tag_id: Mapped[uuid.UUID] = fk("tags.id", primary_key=True, ondelete="CASCADE")


class FileRow(Base):
    """Fingerprints of spreadsheet rows (never the values), used for row-level duplicate checks."""
    __tablename__ = "file_rows"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    file_id: Mapped[uuid.UUID] = fk("files.id", ondelete="CASCADE", index=True)
    sheet: Mapped[str] = mapped_column(String(200))
    row_no: Mapped[int] = mapped_column(Integer)
    header_hash: Mapped[str] = mapped_column(String(32))
    row_hash: Mapped[str] = mapped_column(String(32))
    __table_args__ = (Index("ix_file_rows_row", "header_hash", "row_hash"),)


class SheetLink(Base):
    """A Google Sheet linked into a project. Google holds the master copy; `data` is DataHub's copy of it.
    Editing one sheet locks this one row for a moment, which is what keeps simultaneous edits in order."""
    __tablename__ = "sheet_links"
    file_id: Mapped[uuid.UUID] = fk("files.id", primary_key=True, ondelete="CASCADE")
    sheet_id: Mapped[str] = mapped_column(String(200), index=True)
    sheet_url: Mapped[str] = mapped_column(String(500))
    title: Mapped[str] = mapped_column(String(300), default="")
    data = mapped_column(JSONB, default=dict)                        # {"tabs": [{title, rows, formulas}]}
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    rev: Mapped[int] = mapped_column(Integer, default=0)             # goes up each time the content changes
    processed_rev: Mapped[int] = mapped_column(Integer, default=0)   # the rev the checks last ran on
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str] = mapped_column(String(500), default="")
    file: Mapped[File] = relationship(back_populates="link")


class Contact(Base):
    """A person read from a spreadsheet. Belongs to the file: removed with it, replaced by a new version."""
    __tablename__ = "contacts"
    id: Mapped[uuid.UUID] = pk()
    project_id: Mapped[uuid.UUID] = fk("projects.id", ondelete="CASCADE", index=True)
    file_id: Mapped[uuid.UUID] = fk("files.id", ondelete="CASCADE", index=True)
    sheet: Mapped[str] = mapped_column(String(200))
    row_no: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(String(400), index=True)  # the same person in two files has the same key
    name: Mapped[str] = mapped_column(String(300))
    email: Mapped[str] = mapped_column(String(300), default="")
    phone: Mapped[str] = mapped_column(String(100), default="")
    company: Mapped[str] = mapped_column(String(300), default="")
    title: Mapped[str] = mapped_column(String(300), default="")
    location: Mapped[str] = mapped_column(String(300), default="")


class ContactSuppression(Base):
    """People who asked not to be reused in Common contacts. Only scrambled fingerprints are kept, so the
    list can stop a person coming back without holding their email in the clear."""
    __tablename__ = "contact_suppressions"
    id: Mapped[uuid.UUID] = pk()
    removal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)  # one removal can hold several fingerprints
    hash: Mapped[str] = mapped_column(String(64), index=True)
    label: Mapped[str] = mapped_column(String(200), default="")      # initials and a masked email, for the administrator
    reason: Mapped[str] = mapped_column(String(300), default="")
    removed_by: Mapped[uuid.UUID | None] = fk("users.id", nullable=True, ondelete="SET NULL")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


FINDING_KINDS = ("similar_content", "repeated_rows", "row_overlap", "row_conflict")


class DuplicateFinding(Base):
    """A possible duplicate that a person has to decide on. Nothing is removed automatically."""
    __tablename__ = "duplicate_findings"
    id: Mapped[uuid.UUID] = pk()
    project_id: Mapped[uuid.UUID] = fk("projects.id", ondelete="CASCADE", index=True)
    file_id: Mapped[uuid.UUID] = fk("files.id", ondelete="CASCADE", index=True)
    other_file_id: Mapped[uuid.UUID | None] = fk("files.id", nullable=True, ondelete="CASCADE")
    kind: Mapped[str] = mapped_column(String(30))
    count: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[int] = mapped_column(Integer, default=0)
    detail: Mapped[str] = mapped_column(Text, default="")  # JSON examples
    status: Mapped[str] = mapped_column(String(20), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    decided_by: Mapped[uuid.UUID | None] = fk("users.id", nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    file: Mapped[File] = relationship(foreign_keys=[file_id])
    other_file: Mapped[File | None] = relationship(foreign_keys=[other_file_id])
    __table_args__ = (
        CheckConstraint(in_list("kind", FINDING_KINDS), name="ck_finding_kind"),
        CheckConstraint("status in ('open', 'kept', 'resolved')", name="ck_finding_status"),
    )


class MasterSheet(Base):
    """The master of a project: all its spreadsheets and tabs merged into one view-only table. Rebuilt by DataHub only."""
    __tablename__ = "master_sheets"
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    built_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    signature: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(20), default="ready")
    note: Mapped[str] = mapped_column(String(300), default="")
    grain: Mapped[str] = mapped_column(String(20), default="person")
    columns = mapped_column(JSONB, default=list, nullable=False)
    rows = mapped_column(JSONB, default=list, nullable=False)
    messages = mapped_column(JSONB, default=dict, nullable=False)
    trace = mapped_column(JSONB, default=dict, nullable=False)
    report = mapped_column(JSONB, default=dict, nullable=False)
    company_columns = mapped_column(JSONB, default=list, nullable=False, server_default=text("'[]'::jsonb"))
    company_rows = mapped_column(JSONB, default=list, nullable=False, server_default=text("'[]'::jsonb"))
    company_members = mapped_column(JSONB, default=dict, nullable=False, server_default=text("'{}'::jsonb"))


class MasterOverride(Base):
    """A column meaning chosen by a person for the master sheet of one project (by header name). "other" keeps the
    column under its own name, "skip" leaves it out."""
    __tablename__ = "master_overrides"
    project_id: Mapped[uuid.UUID] = fk("projects.id", primary_key=True, ondelete="CASCADE")
    column_norm: Mapped[str] = mapped_column(String(300), primary_key=True)
    field: Mapped[str] = mapped_column(String(30))
    set_by: Mapped[uuid.UUID | None] = fk("users.id", nullable=True)
    set_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id", ondelete="CASCADE")
    kind: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(String(500), default="")
    link: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (Index("ix_notifications_user", "user_id", "created_at"),)


class Register(Base):
    """A Google Sheet that DataHub keeps filled with a read-only mirror of its registers.
    project_id empty = the company-wide register; otherwise the register of one project."""
    __tablename__ = "registers"
    id: Mapped[uuid.UUID] = pk()
    project_id: Mapped[uuid.UUID | None] = fk("projects.id", nullable=True, ondelete="CASCADE", unique=True)
    sheet_url: Mapped[str] = mapped_column(String(500))
    sheet_id: Mapped[str] = mapped_column(String(200), unique=True)  # one sheet holds one register
    dirty: Mapped[bool] = mapped_column(Boolean, default=True)  # something changed since the last sync
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str] = mapped_column(String(500), default="")
    set_by: Mapped[uuid.UUID | None] = fk("users.id", nullable=True)
    project: Mapped[Project | None] = relationship()


class AuditLog(Base):
    """Append-only. The API has no endpoint that updates or deletes rows here."""
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    user_id: Mapped[uuid.UUID | None] = fk("users.id", nullable=True)
    action: Mapped[str] = mapped_column(String(60), index=True)
    project_id: Mapped[uuid.UUID | None] = fk("projects.id", nullable=True, ondelete="SET NULL", index=True)
    file_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    detail: Mapped[str] = mapped_column(Text, default="")
    user: Mapped[User | None] = relationship()
    project: Mapped[Project | None] = relationship()


class SearchHistory(Base):
    """A person's own recent file searches, so they can run one again. Visible to nobody else."""
    __tablename__ = "search_history"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id", ondelete="CASCADE")
    query: Mapped[str] = mapped_column(String(200))
    project_id: Mapped[uuid.UUID | None] = fk("projects.id", nullable=True, ondelete="CASCADE")
    uses: Mapped[int] = mapped_column(Integer, default=1)
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (Index("ix_search_history_user", "user_id", "last_used_at"),)


class DownloadRequest(Base):
    """A request to download files. It climbs project manager, manager, administrator; each file in it
    is decided on its own, so approvers can approve some and refuse others."""
    __tablename__ = "download_requests"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id", ondelete="CASCADE", index=True)
    project_id: Mapped[uuid.UUID] = fk("projects.id", ondelete="CASCADE", index=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    days: Mapped[int] = mapped_column(Integer, default=7)  # how long a granted download stays open
    whole_project: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    user: Mapped[User] = relationship()
    project: Mapped[Project] = relationship()
    items: Mapped[list["DownloadItem"]] = relationship(cascade="all, delete-orphan", back_populates="request")


class DownloadItem(Base):
    __tablename__ = "download_items"
    id: Mapped[uuid.UUID] = pk()
    request_id: Mapped[uuid.UUID] = fk("download_requests.id", ondelete="CASCADE", index=True)
    file_id: Mapped[uuid.UUID] = fk("files.id", ondelete="CASCADE", index=True)
    stage: Mapped[str] = mapped_column(String(20))   # who has to decide next: project_manager, manager, admin
    state: Mapped[str] = mapped_column(String(20), default="pending")  # pending, granted, denied, cancelled
    trail: Mapped[list] = mapped_column(JSONB, default=list)  # [{stage, by, name, decision, note, at}]
    granted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[uuid.UUID | None] = fk("users.id", nullable=True)
    request: Mapped[DownloadRequest] = relationship(back_populates="items")
    file: Mapped[File] = relationship()
    __table_args__ = (
        CheckConstraint("state in ('pending', 'granted', 'denied', 'cancelled')", name="ck_download_item_state"),
        CheckConstraint("stage in ('project_manager', 'manager', 'admin')", name="ck_download_item_stage"),
        Index("ix_download_items_file_state", "file_id", "state"),
    )


class ConsentRecord(Base):
    """Append-only record of notices accepted and consent withdrawn."""
    __tablename__ = "consent_records"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id", ondelete="CASCADE", index=True)
    action: Mapped[str] = mapped_column(String(20))  # accepted | withdrawn
    version: Mapped[str] = mapped_column(String(20))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (CheckConstraint("action in ('accepted', 'withdrawn')", name="ck_consent_action"),)


class SheetComment(Base):
    """A note on one cell of a linked sheet. Kept by DataHub; Google does not see it."""
    __tablename__ = "sheet_comments"
    id: Mapped[uuid.UUID] = pk()
    file_id: Mapped[uuid.UUID] = fk("files.id", ondelete="CASCADE", index=True)
    tab: Mapped[str] = mapped_column(String(200))
    row: Mapped[int] = mapped_column(Integer)
    col: Mapped[int] = mapped_column(Integer)
    value: Mapped[str] = mapped_column(Text, default="")           # what the cell read when the note was written
    text: Mapped[str] = mapped_column(Text)
    user_id: Mapped[uuid.UUID] = fk("users.id")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    user: Mapped[User] = relationship()


class SheetCellChange(Base):
    """What a cell held before and after a change made from DataHub."""
    __tablename__ = "sheet_cell_changes"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    file_id: Mapped[uuid.UUID] = fk("files.id", ondelete="CASCADE", index=True)
    tab: Mapped[str] = mapped_column(String(200))
    row: Mapped[int] = mapped_column(Integer)
    col: Mapped[int] = mapped_column(Integer)
    old: Mapped[str] = mapped_column(Text, default="")
    new: Mapped[str] = mapped_column(Text, default="")
    user_id: Mapped[uuid.UUID] = fk("users.id")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    user: Mapped[User] = relationship()


class SheetSnapshot(Base):
    """The values and formulas of a whole linked sheet at one moment, so that they can be put back."""
    __tablename__ = "sheet_snapshots"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    file_id: Mapped[uuid.UUID] = fk("files.id", ondelete="CASCADE", index=True)
    why: Mapped[str] = mapped_column(String(100), default="")
    data: Mapped[bytes] = mapped_column(LargeBinary)               # gzipped JSON
    cells: Mapped[int] = mapped_column(Integer, default=0)
    user_id: Mapped[uuid.UUID] = fk("users.id")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    user: Mapped[User] = relationship()


class SheetView(Base):
    """A saved chart or summary table over one tab, shared by everyone who can open the file."""
    __tablename__ = "sheet_views"
    id: Mapped[uuid.UUID] = pk()
    file_id: Mapped[uuid.UUID] = fk("files.id", ondelete="CASCADE", index=True)
    title: Mapped[str] = mapped_column(String(100))
    tab: Mapped[str] = mapped_column(String(200))
    config = mapped_column(JSONB, default=dict)
    user_id: Mapped[uuid.UUID] = fk("users.id")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
