import json
from datetime import timedelta

from app import privacy
from app.db import SessionLocal
from app.models import AuditLog, Contact, Notification, User, now
from sqlalchemy import select
from tests.conftest import client_for


def test_notice_must_be_accepted_once_and_is_recorded(w):
    assert w.emp.get("/api/auth/me").json()["notice_needed"] is True
    n = w.emp.get("/api/privacy/notice").json()
    assert n["version"] == privacy.NOTICE_VERSION and len(n["sections"]) >= 5 and n["accepted_version"] is None
    assert w.emp.post("/api/privacy/notice/accept").status_code == 200
    assert w.emp.get("/api/auth/me").json()["notice_needed"] is False
    h = w.emp.get("/api/privacy/notice").json()
    assert h["accepted_version"] == privacy.NOTICE_VERSION and h["history"][0]["action"] == "accepted"
    assert w.emp2.get("/api/auth/me").json()["notice_needed"] is True       # per person
    assert "Privacy notice accepted" in str(w.admin.get("/api/audit").json())


def test_my_data_download_has_my_data_only_and_no_password(w):
    w.emp.patch("/api/settings/profile", json={"name": "Emma", "phone": "+351 900", "job_title": "Analyst"})
    w.upload(w.emp, name="mine.docx")
    r = w.emp.get("/api/privacy/my-data")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    d = json.loads(r.text)
    assert d["account"]["email"] == "emp@example.com" and d["account"]["phone"] == "+351 900"
    assert [f["name"] for f in d["files_uploaded"]] == ["mine.docx"] and d["project_access"][0]["project"] == "Alpha"
    assert "password" not in r.text.lower().replace("password_changed_at", "")
    assert "emp2@example.com" not in r.text and "outsider" not in r.text
    assert any(a["action"] == "Personal data downloaded" for a in json.loads(w.emp.get("/api/privacy/my-data").text)["activity_log"])


def test_erasure_removes_personal_details_but_keeps_files(w):
    fid = w.upload(w.emp, name="keep.docx").json()["id"]
    with SessionLocal() as db:
        db.add(Contact(project_id=w.p1, file_id=fid, sheet="s", row_no=1, key="k", name="Emma", email="emp@example.com"))
        db.commit()
    with SessionLocal() as db:
        privacy.erase(db, db.get(User, w.ids["emp"]), db.get(User, w.ids["admin"]))
        db.commit()
    with SessionLocal() as db:
        u = db.get(User, w.ids["emp"])
        assert u.name == "Deleted user" and u.email.endswith("@erased.invalid") and not u.is_active and u.password_hash is None
        assert db.scalar(select(Contact).where(Contact.email == "emp@example.com")) is None
        assert "emp@example.com" not in " ".join(d for d in db.scalars(select(AuditLog.detail)))
    assert w.emp.get("/api/auth/me").status_code == 401                      # signed out for good
    files = w.admin.get(f"/api/files?project_id={w.p1}").json()
    assert [f["name"] for f in files["items"]] == ["keep.docx"] and files["items"][0]["uploader"]["name"] == "Deleted user"


def test_daily_clean_up(w):
    with SessionLocal() as db:
        u = db.get(User, w.ids["emp2"])
        db.add_all([Notification(user_id=u.id, kind="access", title="old read", created_at=now() - timedelta(days=100), read_at=now()),
                    Notification(user_id=u.id, kind="access", title="old unread", created_at=now() - timedelta(days=200)),
                    Notification(user_id=u.id, kind="access", title="new", created_at=now())])
        gone = db.get(User, w.ids["outsider"])
        gone.is_active, gone.deactivated_at = False, now() - timedelta(days=400)
        recent = db.get(User, w.ids["pm"])
        recent.is_active, recent.deactivated_at = False, now() - timedelta(days=5)
        db.commit()
        result = privacy.clean_up(db)
        titles = {n.title for n in db.scalars(select(Notification).where(Notification.user_id == u.id))}
        assert "new" in titles and "old read" not in titles and "old unread" not in titles
        assert db.get(User, w.ids["outsider"]).erased_at is not None
        assert db.get(User, w.ids["pm"]).erased_at is None
        assert result["accounts"] == 1


def test_deactivating_sets_the_clock(w):
    assert w.admin.patch(f"/api/admin/users/{w.ids['emp2']}", json={"is_active": False}).status_code == 200
    with SessionLocal() as db:
        assert db.get(User, w.ids["emp2"]).deactivated_at is not None
    assert w.admin.patch(f"/api/admin/users/{w.ids['emp2']}", json={"is_active": True}).status_code == 200
    with SessionLocal() as db:
        assert db.get(User, w.ids["emp2"]).deactivated_at is None
