from tests.conftest import client_for, make_user


def test_sample_data(w):
    assert w.mgr.post("/api/admin/sample-data").status_code == 403
    r = w.admin.post("/api/admin/sample-data")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["files"] == 15 and len(body["people"]) == 6
    assert w.admin.post("/api/admin/sample-data").status_code == 409
    files = w.admin.get("/api/files?page_size=100").json()
    assert files["total"] == 14 and all(i["status"] == "ready" for i in files["items"])   # one is in the trash
    assert w.admin.get("/api/files?q=seagrass").json()["total"] == 2                      # PDF and slides are searchable
    kinds = sorted(d["kind"] for d in w.admin.get("/api/duplicates").json())
    assert kinds == ["repeated_rows", "row_conflict", "row_overlap", "similar_content"]
    # a sample person can log in with the shown password and sees only their projects
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, headers={"X-DataHub": "1"})
    assert c.post("/api/auth/login", json={"email": "sara.sample@example.com", "password": body["password"]}).status_code == 200
    assert sorted(p["name"] for p in c.get("/api/projects").json()) == ["Harbour Expansion (sample)", "Retail Loyalty Study (sample)"]
