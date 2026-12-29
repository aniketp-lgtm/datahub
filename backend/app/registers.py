"""Google Sheets registers: a read-only mirror of DataHub, written by DataHub.

Each sync rewrites the tabs in full from the database, so the sheet can never drift for long and
anything edited by hand is put right at the next sync. File contents are never written, only the registers.
"""
import json
import time
from collections import deque
import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .sheetutil import google_failure, google_problem, service_account_email
from .config import get_settings
from .db import SessionLocal
from .models import (AuditLog, File, Folder, GroupManager, Project, ProjectAccess, ProjectGroup, Register, User, now)

SCOPE = "https://www.googleapis.com/auth/spreadsheets"
API = "https://sheets.googleapis.com/v4/spreadsheets"
MAX_AUDIT, MAX_FILES = 5000, 20000
STARTER_TAB = "Sheet1"
LEVEL = {"view": "View", "upload": "Upload", "project_manager": "Project manager"}


class RegisterError(Exception):
    pass


# Google allows 60 reads a minute for the one account the whole site uses, so reads are counted.
_reads: deque[float] = deque()


def reads_last_minute() -> int:
    cut = time.monotonic() - 60
    while _reads and _reads[0] < cut:
        _reads.popleft()
    return len(_reads)


class GoogleSheets:
    """The few Google Sheets API calls the registers need."""

    def __init__(self, sheet_id: str):
        email = service_account_email()
        if not email:
            raise RegisterError("Google Sheets is not connected on this site (GOOGLE_SERVICE_ACCOUNT_JSON is not set).")
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import service_account
        creds = service_account.Credentials.from_service_account_info(
            json.loads(get_settings().google_service_account_json), scopes=[SCOPE])
        self.http, self.id, self.email = AuthorizedSession(creds), sheet_id, email

    def _call(self, method: str, path: str, **kw):
        if method == "GET":
            _reads.append(time.monotonic())
        try:
            r = self.http.request(method, f"{API}/{self.id}{path}", timeout=30, **kw)
        except Exception as exc:
            raise RegisterError(google_failure(exc))
        problem = google_problem(r, self.email, "an Editor")
        if problem:
            raise RegisterError(problem)
        return r.json()

    def tabs(self) -> dict[str, int]:
        """Tab name -> Google's id of the tab."""
        found = self._call("GET", "", params={"fields": "sheets.properties(title,sheetId)"})["sheets"]
        return {s["properties"]["title"]: s["properties"]["sheetId"] for s in found}

    def is_empty(self, tab: str) -> bool:
        return not self._call("GET", f"/values/'{tab}'").get("values")

    def delete_tab(self, tab_id: int) -> None:
        self._call("POST", ":batchUpdate", json={"requests": [{"deleteSheet": {"sheetId": tab_id}}]})

    def add_tabs(self, names: list[str]) -> None:
        self._call("POST", ":batchUpdate", json={"requests": [{"addSheet": {"properties": {"title": n}}} for n in names]})

    def write(self, tabs: dict[str, list[list]]) -> None:
        self._call("POST", "/values:batchClear", json={"ranges": [f"'{name}'" for name in tabs]})
        # RAW: values are stored as typed, so a file name starting with "=" can never run as a formula.
        self._call("POST", "/values:batchUpdate", json={
            "valueInputOption": "RAW",
            "data": [{"range": f"'{name}'!A1", "values": rows} for name, rows in tabs.items()]})


def make_client(sheet_id: str):
    return GoogleSheets(sheet_id)


def _t(d: datetime | None) -> str:
    return d.strftime("%Y-%m-%d %H:%M") if d else ""


def build_tabs(db: Session, project_id: uuid.UUID | None) -> dict[str, list[list]]:
    """The four registers, for the whole company or for one project."""
    in_scope = (lambda col: col == project_id) if project_id else (lambda col: True)
    projects = db.scalars(select(Project).where(in_scope(Project.id), Project.deleted_at.is_(None)).order_by(func.lower(Project.name))).all()
    users = {u.id: u for u in db.scalars(select(User))}
    name = lambda uid: users[uid].name if uid in users else ""
    live = select(Project.id).where(Project.deleted_at.is_(None))
    counts = dict(db.execute(select(File.project_id, func.count()).where(File.deleted_at.is_(None))
                             .group_by(File.project_id)).all())
    grants = db.scalars(select(ProjectAccess).where(in_scope(ProjectAccess.project_id))).all()
    managers = {}
    for gid, uid in db.execute(select(GroupManager.group_id, GroupManager.user_id)):
        if uid in users and users[uid].system_role == "manager" and users[uid].is_active:
            managers.setdefault(gid, []).append(uid)

    t_projects = [["Project", "Group", "Status", "Created", "Project manager", "Managers", "People with access", "Files"]]
    t_access = [["Project", "Person", "Email", "Access", "Given by", "Given on"]]
    for p in projects:
        mine = [g for g in grants if g.project_id == p.id]
        pm = next((name(g.user_id) for g in mine if g.level == "project_manager"), "")
        t_projects.append([p.name, p.group.name, "Archived" if p.archived else "Active", _t(p.created_at), pm,
                           ", ".join(sorted(name(u) for u in managers.get(p.group_id, []))), len(mine),
                           counts.get(p.id, 0)])
        for uid in sorted(managers.get(p.group_id, []), key=name):
            t_access.append([p.name, name(uid), users[uid].email, "Manager (of the group)", "", ""])
        for g in sorted(mine, key=lambda g: name(g.user_id)):
            if g.user_id in users:
                t_access.append([p.name, name(g.user_id), users[g.user_id].email, LEVEL[g.level], name(g.granted_by),
                                 _t(g.granted_at)])

    folders = {f.id: f for f in db.scalars(select(Folder).where(in_scope(Folder.project_id)))}

    def path(fid) -> str:
        parts = []
        while fid in folders and len(parts) < 20:
            parts.insert(0, folders[fid].name)
            fid = folders[fid].parent_id
        return " / ".join(parts)

    pname = {p.id: p.name for p in projects}
    t_files = [["Project", "Folder", "File", "Type", "Size (bytes)", "Version", "Status", "Uploaded by",
                "Uploaded on", "Last modified", "Tags"]]
    for f in db.scalars(select(File).where(File.deleted_at.is_(None), in_scope(File.project_id),
                                                File.project_id.in_(live))
                        .order_by(File.uploaded_at.desc()).limit(MAX_FILES)):
        t_files.append([pname.get(f.project_id, ""), path(f.folder_id), f.name, f.file_type, f.size_bytes,
                        f.current_version, f.status, name(f.uploaded_by), _t(f.uploaded_at), _t(f.updated_at),
                        ", ".join(t.name for t in f.tags)])

    t_audit = [["When (UTC)", "Who", "Action", "Project", "Detail"]]
    all_names = pname if project_id else dict(db.execute(select(Project.id, Project.name)).all())
    for a in db.scalars(select(AuditLog).where(in_scope(AuditLog.project_id)).order_by(AuditLog.id.desc()).limit(MAX_AUDIT)):
        t_audit.append([_t(a.at), name(a.user_id) or "System", a.action, all_names.get(a.project_id, ""), a.detail[:500]])

    about = [["DataHub register", "Whole company" if project_id is None else (projects[0].name if projects else "")],
             ["Last written (UTC)", _t(now())],
             ["Note", "This sheet is written by DataHub. Changes made here are overwritten at the next sync."],
             ["Audit log", f"Most recent {MAX_AUDIT} entries"]]
    return {"About": about, "Projects": t_projects, "Access": t_access, "Files": t_files, "Audit log": t_audit}


def sync(db: Session, reg: Register) -> bool:
    """Writes one register. Returns True on success; the reason for a failure is kept on the register."""
    try:
        client = make_client(reg.sheet_id)
        tabs = build_tabs(db, reg.project_id)
        missing = [t for t in tabs if t not in client.tabs()]
        if missing:
            client.add_tabs(missing)
        client.write(tabs)
        # The blank tab a new spreadsheet starts with is removed, but only while it is still empty:
        # a tab someone has put anything into is never deleted.
        existing = client.tabs()
        if STARTER_TAB in existing and client.is_empty(STARTER_TAB):
            client.delete_tab(existing[STARTER_TAB])
        reg.dirty, reg.last_error, reg.last_synced_at = False, "", now()
        ok = True
    except RegisterError as exc:
        reg.last_error, ok = str(exc)[:500], False
    db.commit()
    return ok


def sync_pending(everything: bool = False) -> None:
    with SessionLocal() as db:
        q = select(Register) if everything else select(Register).where(Register.dirty.is_(True))
        for reg in db.scalars(q).all():
            if reg.project is None or reg.project.deleted_at is None:  # a project in the trash is left as it was
                sync(db, reg)
