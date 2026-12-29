import io
from datetime import timedelta

from app.db import SessionLocal
from app.main import empty_old_trash
from app.models import AuditLog, Project, now
from sqlalchemy import select

H = {"X-DataHub": "1"}


def _delete(client, project_id, confirm):
    return client.request("DELETE", f"/api/projects/{project_id}", json={"confirm": confirm}, headers=H)


def test_only_an_administrator_deletes_and_the_name_must_be_typed(w):
    name = w.admin.get(f"/api/projects/{w.p1}").json()["name"]
    for who in (w.mgr, w.pm, w.emp):
        assert _delete(who, w.p1, name).status_code == 403
    assert _delete(w.admin, w.p1, "something else").status_code == 422
    assert w.admin.get(f"/api/projects/{w.p1}").status_code == 200


def test_a_deleted_project_is_gone_for_everyone_until_restored(w):
    name = w.admin.get(f"/api/projects/{w.p1}").json()["name"]
    fid = w.upload(w.emp, name="notes.csv", content=b"Name,Company\nA B,C\n").json()["id"]
    assert _delete(w.admin, w.p1, name).status_code == 200
    for who in (w.admin, w.mgr, w.pm, w.emp):
        assert who.get(f"/api/projects/{w.p1}").status_code == 404
        assert who.get(f"/api/files/{fid}").status_code == 404
        assert str(w.p1) not in [p["id"] for p in who.get("/api/projects").json()]
        assert fid not in [f["id"] for f in who.get("/api/files").json()["items"]]
    assert w.pm.get("/api/projects/deleted").status_code == 403
    gone = w.admin.get("/api/projects/deleted").json()
    assert [(p["name"], p["files"]) for p in gone] == [(name, 1)]
    assert w.admin.post(f"/api/projects/{w.p1}/restore", headers=H).status_code == 200
    assert w.emp.get(f"/api/files/{fid}").status_code == 200


def test_the_name_of_a_deleted_project_can_be_used_again_and_then_blocks_the_restore(w):
    project = w.admin.get(f"/api/projects/{w.p1}").json()
    _delete(w.admin, w.p1, project["name"])
    made = w.admin.post("/api/projects", json={"name": project["name"], "group_id": project["group"]["id"]}, headers=H)
    assert made.status_code == 201
    assert w.admin.post(f"/api/projects/{w.p1}/restore", headers=H).status_code == 409


def test_an_old_deleted_project_is_removed_for_good(w):
    name = w.admin.get(f"/api/projects/{w.p1}").json()["name"]
    w.upload(w.emp, name="notes.csv", content=b"Name,Company\nA B,C\n")
    w.emp.put(f"/api/projects/{w.p1}/pin", headers=H)
    _delete(w.admin, w.p1, name)
    with SessionLocal() as db:
        db.get(Project, w.p1).deleted_at = now() - timedelta(days=400)
        db.commit()
    empty_old_trash()
    with SessionLocal() as db:
        assert db.get(Project, w.p1) is None
        assert db.scalar(select(AuditLog).where(AuditLog.action == "Project permanently deleted", AuditLog.detail == name))


def test_pinned_projects_come_first_and_only_for_that_person(w):
    ids = [p["id"] for p in w.admin.get("/api/projects").json()]
    last = ids[-1]
    assert w.admin.put(f"/api/projects/{last}/pin", headers=H).status_code == 200
    assert w.admin.put(f"/api/projects/{last}/pin", headers=H).status_code == 200  # twice is harmless
    first = w.admin.get("/api/projects").json()[0]
    assert (first["id"], first["pinned"]) == (last, True)
    assert not any(p["pinned"] for p in w.mgr.get("/api/projects").json())
    w.admin.delete(f"/api/projects/{last}/pin", headers=H)
    assert [p["id"] for p in w.admin.get("/api/projects").json()] == ids


def test_renaming_to_a_name_already_taken_is_refused(w):
    group = w.admin.get(f"/api/projects/{w.p1}").json()["group"]["id"]
    w.admin.post("/api/projects", json={"name": "Taken", "group_id": group}, headers=H)
    assert w.admin.patch(f"/api/projects/{w.p1}", json={"name": "Taken"}, headers=H).status_code == 409
    assert w.admin.patch(f"/api/projects/{w.p1}", json={"name": "Renamed", "description": "new"}, headers=H).status_code == 200
