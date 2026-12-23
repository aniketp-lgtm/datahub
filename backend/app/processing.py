"""Background work for an upload: scan, extract text, index, mark ready.

Phase 1 runs this inside the API process (FastAPI background task). The function is
safe to run twice, so it can move to a separate worker queue unchanged.
"""
import logging
import uuid

from . import audit, clientmodel, contacts, dedupe, master, notify
from .config import get_settings
from .db import SessionLocal
from .extract import extract_text
from .models import File, FileMapping, now
from .storage import get_storage

log = logging.getLogger("datahub.processing")


def process_file(file_id: uuid.UUID, resync: bool = False, quiet: bool = False) -> None:
    """`resync`: the copy of a linked Google Sheet changed. The same checks run again, without
    repeating log lines and notifications each time. `quiet`: no "ready" notice (bulk loading of sample data)."""
    with SessionLocal() as db:
        f = db.get(File, file_id)
        if f is None or f.deleted_at is not None:
            return
        # 1. Virus scan. Not available on the free test setup.
        if resync:
            pass
        elif get_settings().test_mode:
            audit.log(db, None, "Virus scan skipped (test mode)", project_id=f.project_id, file_id=f.id, detail=f.name)
        else:
            f.status, f.status_note = "rejected", "No virus scanner is configured"
            audit.log(db, None, "File rejected", project_id=f.project_id, file_id=f.id, detail=f.status_note)
            if not quiet:
                notify.send(db, [f.uploaded_by], "file_rejected", f"{f.name} was rejected", f.status_note,
                            f"/files/{f.id}")
            db.commit()
            return
        # 2. Text extraction. A failure still leaves the file usable by name and tags.
        data = None
        try:
            if f.size_bytes > get_settings().extract_max_mb * 1024 * 1024:
                raise ValueError("file is too large for text extraction")
            with get_storage().open(f.storage_key) as src:
                data = src.read()
            f.extracted_text = extract_text(f.name, f.file_type, data)
            f.extraction_failed = False
        except Exception as exc:  # corrupt or unreadable file
            log.warning("extraction failed for %s: %s", f.id, exc)
            f.extracted_text, f.extraction_failed = None, True
            audit.log(db, None, "Text extraction failed", project_id=f.project_id, file_id=f.id, detail=f.name)
        # 3. The search index is a generated column, so saving the text indexes it.
        f.status, f.status_note, f.updated_at = "ready", "", now()
        if not resync and not quiet:
            notify.send(db, [f.uploaded_by], "file_ready", f"{f.name} is ready",
                        f"Checked and added to {f.project.name}.", f"/files/{f.id}")
        db.commit()
        # 4. Duplicate checks: findings are recorded for a person to decide; nothing is removed.
        try:
            found = dedupe.check_file(db, f, None if f.extraction_failed else data)
            if resync:
                dedupe.drop_decided(db, f)
                found = 0  # no log line or notification at every change; the Duplicates page shows them
            if found:
                audit.log(db, None, "Possible duplicates found", project_id=f.project_id, file_id=f.id,
                          detail=f"{f.name}: {found} to review")
                notify.send(db, [f.uploaded_by, *notify.deciders(db, f.project)], "duplicate",
                            f"Possible duplicates: {f.name}", f"{found} to review in {f.project.name}.",
                            f"/files/{f.id}")
            db.commit()
        except Exception:
            db.rollback()
            log.exception("duplicate check failed for %s", f.id)
        # 5. Client model: map the spreadsheet's columns to the project's variables and check the values.
        try:
            clientmodel.map_file(db, f, None if f.extraction_failed else data)
            db.flush()
            mapping = db.get(FileMapping, f.id)
            if mapping is not None and mapping.unmapped and not resync:
                notify.send(db, notify.deciders(db, f.project), "mapping", f"Columns to match: {f.name}",
                            f"{mapping.unmapped} column(s) match no variable of the model in {f.project.name}.",
                            f"/files/{f.id}")
            db.commit()
        except Exception:
            db.rollback()
            log.exception("model mapping failed for %s", f.id)
        # 6. Common contacts: a sheet with a name and an email or phone column is read as a contact list.
        try:
            n = contacts.extract(db, f, None if f.extraction_failed else data)
            if n and not resync:
                audit.log(db, None, "Contacts read", project_id=f.project_id, file_id=f.id, detail=f"{f.name}: {n}")
            db.commit()
        except Exception:
            db.rollback()
            log.exception("reading contacts failed for %s", f.id)
        # 7. The project's master sheet is rebuilt a few seconds from now, so it includes this file.
        if f.file_type == "spreadsheet":
            master.request(f.project_id)
