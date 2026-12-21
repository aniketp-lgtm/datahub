from tests.conftest import client_for, make_user


def test_sample_data(w):
    assert w.mgr.post("/api/admin/sample-data").status_code == 403
    r = w.admin.post("/api/admin/sample-data")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["files"] == 17 and len(body["people"]) == 6
    assert w.admin.post("/api/admin/sample-data").status_code == 409
    files = w.admin.get("/api/files?page_size=100").json()
    assert files["total"] == 16 and all(i["status"] == "ready" for i in files["items"])   # one is in the trash
    assert w.admin.get("/api/files?q=seagrass").json()["total"] == 2                      # PDF and slides are searchable
    kinds = sorted(d["kind"] for d in w.admin.get("/api/duplicates").json())
    assert kinds == ["repeated_rows", "row_conflict", "row_overlap", "similar_content"]
    # a sample person can log in with the shown password and sees only their projects
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, headers={"X-DataHub": "1"})
    assert c.post("/api/auth/login", json={"email": "sara.sample@example.com", "password": body["password"]}).status_code == 200
    assert sorted(p["name"] for p in c.get("/api/projects").json()) == ["Harbour Expansion (sample)", "Retail Loyalty Study (sample)"]


def test_reset_reloads_only_the_sample_projects(w):
    first = w.admin.post("/api/admin/sample-data").json()
    harbour = next(p for p in w.admin.get("/api/projects").json() if p["name"].startswith("Harbour"))
    extra = w.upload(w.admin, name="mine.csv", content=b"a,b\n1,2\n3,4\n", project=harbour["id"])   # added to a sample project
    assert extra.status_code == 201
    own = w.upload(w.emp, name="keep.docx").json()["id"]                                             # in a normal project
    users_before = len(w.admin.get("/api/admin/users").json())
    assert w.mgr.post("/api/admin/sample-data?reset=true").status_code == 403
    again = w.admin.post("/api/admin/sample-data?reset=true")
    assert again.status_code == 201 and again.json()["password"] != first["password"]
    projects = w.admin.get("/api/projects").json()
    assert sorted(p["name"] for p in projects) == ["Alpha", "Battery Market Scan (sample)", "Beta",
                                                   "Harbour Expansion (sample)", "Retail Loyalty Study (sample)"]
    assert next(p for p in projects if p["name"].startswith("Harbour"))["id"] != harbour["id"]
    files = w.admin.get("/api/files?page_size=100").json()
    assert files["total"] == 17 and "mine.csv" not in [i["name"] for i in files["items"]]            # 16 sample + keep.docx
    assert w.emp.get(f"/api/files/{own}").status_code == 200
    assert len(w.admin.get("/api/admin/users").json()) == users_before                               # same people reused
    assert len(w.admin.get("/api/duplicates").json()) == 4
    assert w.admin.get("/api/trash").json()["items"][0]["name"] == "old-price-list.csv"
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, headers={"X-DataHub": "1"})
    assert c.post("/api/auth/login", json={"email": "sara.sample@example.com", "password": first["password"]}).status_code == 401
    assert c.post("/api/auth/login", json={"email": "sara.sample@example.com", "password": again.json()["password"]}).status_code == 200
    assert "Sample data reset" in [i["action"] for i in w.admin.get("/api/audit").json()["items"]]


def test_delete_sample_data_removes_only_sample_data(w):
    from app.db import SessionLocal
    from app.models import AuditLog, Project, User
    from sqlalchemy import func, select
    mine = w.admin.post("/api/projects", json={"name": "Real project", "group_id": w.g1}).json()["id"]
    assert w.admin.post("/api/admin/sample-data").status_code == 201
    with SessionLocal() as db:
        before_users = db.scalar(select(func.count()).select_from(User))
    r = w.admin.delete("/api/admin/sample-data")
    assert r.status_code == 200 and r.json()["projects"] == 3 and r.json()["people"] == 6
    names = [p["name"] for p in w.admin.get("/api/projects").json()]
    assert sorted(names) == ["Alpha", "Beta", "Real project"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(User)) == before_users - 6
        assert db.scalar(select(User.id).where(User.email.like("%.sample@example.com"))) is None
        assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.detail.like("%sample%"))) == 0
    assert {u["email"] for u in w.admin.get("/api/admin/users").json()} >= {"admin@example.com", "emp@example.com"}
    assert w.admin.delete("/api/admin/sample-data").status_code == 404           # nothing left to delete
    assert w.emp.delete("/api/admin/sample-data").status_code == 403
    assert w.admin.post("/api/admin/sample-data").status_code == 201             # and it can be loaded again
