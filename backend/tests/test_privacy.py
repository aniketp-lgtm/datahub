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


def test_grievance_and_deletion_requests(w):
    assert w.emp.post("/api/privacy/requests", json={"kind": "grievance", "subject": "x", "body": "short"}).status_code == 422
    g = w.emp.post("/api/privacy/requests", json={"kind": "grievance", "subject": "Wrong phone shown",
                                                   "body": "My number appears in the contacts list and is old."})
    assert g.status_code == 201 and g.json()["ref"].startswith("PR-") and g.json()["due_at"]
    e = w.emp.post("/api/privacy/requests", json={"kind": "erasure"})
    assert e.status_code == 201
    assert w.emp.post("/api/privacy/requests", json={"kind": "erasure"}).status_code == 409
    mine = w.emp.get("/api/privacy/requests").json()
    assert len(mine) == 2 and w.emp2.get("/api/privacy/requests").json() == []
    # the administrator is told, and the withdrawal is recorded
    assert any(n["kind"] == "privacy" for n in w.admin.get("/api/notifications").json()["items"])
    assert w.emp.get("/api/privacy/notice").json()["history"][0]["action"] == "withdrawn"
    # only administrators see and answer them
    assert w.emp.get("/api/privacy/admin/requests").status_code == 403
    assert w.mgr.get("/api/privacy/admin/requests").status_code == 403
    allr = w.admin.get("/api/privacy/admin/requests").json()["items"]
    assert len(allr) == 2
    gid = g.json()["id"]
    assert w.emp.post(f"/api/privacy/admin/requests/{gid}/resolve", json={"status": "resolved"}).status_code == 403
    assert w.admin.post(f"/api/privacy/admin/requests/{gid}/resolve", json={"status": "declined"}).status_code == 422
    assert w.admin.post(f"/api/privacy/admin/requests/{gid}/resolve", json={"status": "resolved", "note": "Corrected."}).status_code == 200
    assert w.admin.post(f"/api/privacy/admin/requests/{gid}/resolve", json={"status": "resolved"}).status_code == 409
    assert "Corrected." in str(w.emp.get("/api/privacy/requests").json())
    assert any("was resolved" in n["title"] for n in w.emp.get("/api/notifications").json()["items"])


def test_erasure_removes_personal_details_but_keeps_files(w):
    fid = w.upload(w.emp, name="keep.docx").json()["id"]
    with SessionLocal() as db:
        db.add(Contact(project_id=w.p1, file_id=fid, sheet="s", row_no=1, key="k", name="Emma", email="emp@example.com"))
        db.commit()
    w.emp.post("/api/privacy/requests", json={"kind": "erasure"})
    assert w.emp.post(f"/api/privacy/admin/erase/{w.ids['emp']}").status_code == 403
    assert w.admin.post(f"/api/privacy/admin/erase/{w.ids['emp']}").status_code == 200
    with SessionLocal() as db:
        u = db.get(User, w.ids["emp"])
        assert u.name == "Deleted user" and u.email.endswith("@erased.invalid") and not u.is_active and u.password_hash is None
        assert db.scalar(select(Contact).where(Contact.email == "emp@example.com")) is None
        assert "emp@example.com" not in " ".join(d for d in db.scalars(select(AuditLog.detail)))
    assert w.emp.get("/api/auth/me").status_code == 401                      # signed out for good
    files = w.admin.get(f"/api/files?project_id={w.p1}").json()
    assert [f["name"] for f in files["items"]] == ["keep.docx"] and files["items"][0]["uploader"]["name"] == "Deleted user"
    assert w.admin.post(f"/api/privacy/admin/erase/{w.ids['emp']}").status_code == 409
    assert w.admin.post(f"/api/privacy/admin/erase/{w.ids['admin']}").status_code == 403
    assert all(r["status"] == "resolved" for r in w.admin.get("/api/privacy/admin/requests").json()["items"])


def test_cannot_erase_the_last_administrator(w):
    other = w.ids["mgr"]
    assert w.admin.patch(f"/api/admin/users/{other}", json={"system_role": "admin"}).status_code == 200
    assert w.admin.post(f"/api/privacy/admin/erase/{other}").status_code == 200   # another admin remains
    second = client_for("mgr2@example.com")
    assert second.post(f"/api/privacy/admin/erase/{w.ids['admin']}").status_code == 403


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
