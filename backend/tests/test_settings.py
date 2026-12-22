import io
from PIL import Image

from tests.conftest import PASSWORD, client_for


def png(size=(300, 200), fmt="PNG") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (30, 80, 200)).save(out, fmt)
    return out.getvalue()


def test_settings_load_for_the_signed_in_person_only(w):
    d = w.emp.get("/api/settings").json()
    assert d["profile"]["email"] == "emp@example.com" and d["profile"]["role_label"] == "Employee"
    assert d["prefs"]["theme"] == "system" and "password_hash" not in str(d)
    assert w.emp.get("/api/settings").json()["profile"]["id"] != w.emp2.get("/api/settings").json()["profile"]["id"]
    # the unsigned-in cannot read it
    from fastapi.testclient import TestClient
    from app.main import app
    assert TestClient(app).get("/api/settings").status_code == 401


def test_profile_edit_persists_and_admin_fields_stay_locked(w):
    r = w.emp.patch("/api/settings/profile", json={"name": "Emma Ng", "job_title": "Analyst", "phone": "+351 912 345",
                                                    "email": "x@evil.example", "system_role": "admin"})
    assert r.status_code == 200
    assert w.emp.patch("/api/settings/profile", json={"name": "Emma Ng", "department": "Hacking"}).status_code == 403
    assert w.admin.patch("/api/settings/profile", json={"name": "Administrator", "department": "Operations"}).status_code == 200
    assert w.admin.get("/api/settings").json()["profile"]["department"] == "Operations"
    d = w.emp.get("/api/settings").json()["profile"]
    assert (d["name"], d["job_title"], d["phone"]) == ("Emma Ng", "Analyst", "+351 912 345")
    assert d["email"] == "emp@example.com" and d["department"] == "" and d["system_role"] == "user"
    assert w.emp.get("/api/admin/users").status_code == 403
    assert w.emp.patch("/api/settings/profile", json={"name": "  "}).status_code == 422
    assert w.emp.patch("/api/settings/profile", json={"name": "A", "phone": "<script>"}).status_code == 422


def test_avatar_upload_replace_remove_and_validation(w):
    assert w.emp.get("/api/settings/avatar").status_code == 404
    up = w.emp.post("/api/settings/avatar", files={"file": ("me.png", png())})
    assert up.status_code == 200 and up.json()["avatar"]
    got = w.emp.get("/api/settings/avatar")
    assert got.status_code == 200 and got.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(got.content)).size == (256, 256)
    assert w.emp2.get("/api/settings/avatar").status_code == 404           # someone else's is not served
    assert w.emp.post("/api/settings/avatar", files={"file": ("me.jpg", png(fmt="JPEG"))}).status_code == 200
    assert w.emp.post("/api/settings/avatar", files={"file": ("x.png", b"not a picture")}).status_code == 415
    assert w.emp.post("/api/settings/avatar", files={"file": ("x.gif", png(fmt="GIF"))}).status_code == 415
    assert w.emp.post("/api/settings/avatar", files={"file": ("big.png", b"0" * (2 * 1024 * 1024 + 5))}).status_code == 413
    assert w.emp.delete("/api/settings/avatar").json()["avatar"] is None
    assert w.emp.get("/api/settings/avatar").status_code == 404
    assert w.emp.get("/api/auth/me").json()["avatar"] is None


def test_password_change_checks_the_current_password(w):
    bad = w.emp.post("/api/settings/password", json={"current": "wrong wrong wrong", "new": "a brand new passphrase"})
    assert bad.status_code == 400
    assert w.emp.post("/api/settings/password", json={"current": PASSWORD, "new": "short"}).status_code == 422
    assert w.emp.post("/api/settings/password", json={"current": PASSWORD, "new": PASSWORD}).status_code == 422
    ok = w.emp.post("/api/settings/password", json={"current": PASSWORD, "new": "a brand new passphrase"})
    assert ok.status_code == 200
    assert w.emp.get("/api/auth/me").status_code == 200                      # this device stays signed in
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, headers={"X-DataHub": "1"})
    assert c.post("/api/auth/login", json={"email": "emp@example.com", "password": PASSWORD}).status_code == 401
    assert c.post("/api/auth/login", json={"email": "emp@example.com", "password": "a brand new passphrase"}).status_code == 200
    s = w.emp.get("/api/settings").json()["security"]
    assert s["password_changed_at"]
    # a security notice that cannot be switched off
    w.emp.put("/api/settings/notifications", json={"access": False, "files": False})
    items = w.emp.get("/api/notifications").json()["items"]
    assert any(n["kind"] == "security" for n in items)
    # and the audit log records it, without the password
    log = w.admin.get("/api/audit").json()
    assert "a brand new passphrase" not in str(log) and "Password changed" in str(log)


def test_wrong_password_attempts_lock_the_account(w):
    for _ in range(5):
        w.emp.post("/api/settings/password", json={"current": "nope nope nope", "new": "a brand new passphrase"})
    r = w.emp.post("/api/settings/password", json={"current": PASSWORD, "new": "a brand new passphrase"})
    assert r.status_code == 429


def test_sign_out_of_other_devices(w):
    other = client_for("emp@example.com")           # a second device
    assert other.get("/api/auth/me").status_code == 200
    assert w.emp.post("/api/settings/sign-out-others").status_code == 200
    assert other.get("/api/auth/me").status_code == 401
    assert w.emp.get("/api/auth/me").status_code == 200


def test_preferences_persist_and_are_validated(w):
    body = {"theme": "dark", "timezone": "Europe/Lisbon", "date_format": "ymd", "time_format": "12h"}
    assert w.emp.put("/api/settings/preferences", json=body).status_code == 200
    me = w.emp.get("/api/auth/me").json()["prefs"]
    assert me["theme"] == "dark" and me["timezone"] == "Europe/Lisbon" and me["date_format"] == "ymd"
    assert w.emp2.get("/api/auth/me").json()["prefs"]["theme"] == "system"
    assert w.emp.put("/api/settings/preferences", json={**body, "theme": "neon"}).status_code == 422
    assert w.emp.put("/api/settings/preferences", json={**body, "timezone": "Mars/Base"}).status_code == 422


def test_notification_preferences_are_respected(w):
    # emp2 (View) switches off access updates; emp keeps them
    assert w.emp2.put("/api/settings/notifications", json={"access": False, "files": True}).status_code == 200
    w.emp2.get("/api/notifications")
    before = w.emp2.get("/api/notifications").json()["unread"]
    assert w.grant(w.pm, "emp2", "upload").status_code == 200               # an access change for emp2
    assert w.emp2.get("/api/notifications").json()["unread"] == before
    w.emp.put("/api/settings/notifications", json={"access": True, "files": True})
    n = w.emp.get("/api/notifications").json()["unread"]
    assert w.grant(w.pm, "emp", "view").status_code == 200
    assert w.emp.get("/api/notifications").json()["unread"] == n + 1


def test_my_access_matches_the_real_permissions(w):
    emp = w.emp.get("/api/settings/access").json()
    assert [p["name"] for p in emp["projects"]] == ["Alpha"]               # not Beta
    on = {c["key"]: c["on"] for c in emp["projects"][0]["can"]}
    assert on == {"view": True, "download": False, "upload": True, "edit": True, "delete": True, "manage": False}
    assert emp["projects"][0]["role"] == "Upload" and emp["projects"][0]["granted_at"]
    on2 = {c["key"]: c["on"] for c in w.emp2.get("/api/settings/access").json()["projects"][0]["can"]}
    assert on2["upload"] is False and on2["delete"] is False and on2["view"] is True
    assert w.outsider.get("/api/settings/access").json()["projects"] == []
    pm = {c["key"]: c["on"] for c in w.pm.get("/api/settings/access").json()["projects"][0]["can"]}
    assert pm["manage"] is True
    assert len(w.admin.get("/api/settings/access").json()["projects"]) == 2


def test_nobody_can_grant_themselves_anything_here(w):
    for path in ("/api/settings/access",):
        assert w.emp.put(path, json={"level": "project_manager"}).status_code == 405
    assert w.emp2.put(f"/api/projects/{w.p1}/access/{w.ids['emp2']}", json={"level": "upload"}).status_code == 403
    assert w.outsider.put(f"/api/projects/{w.p1}/access/{w.ids['outsider']}", json={"level": "view"}).status_code == 404
    w.emp.patch("/api/settings/profile", json={"name": "Emma", "system_role": "admin"})
    assert w.emp.get("/api/auth/me").json()["system_role"] == "user"


def test_access_request_with_reason_and_status(w):
    r = w.outsider.post("/api/access-requests", json={"project_id": w.p1, "level": "view", "reason": "Joining the survey team"})
    assert r.status_code == 201
    mine = w.outsider.get("/api/settings/access").json()["requests"]
    assert mine[0]["reason"] == "Joining the survey team" and mine[0]["status"] == "pending" and mine[0]["created_at"]
    assert w.outsider.post("/api/access-requests", json={"project_id": w.p1, "level": "view"}).status_code == 409
    pending = w.pm.get("/api/access-requests").json()["to_decide"]
    assert pending[0]["reason"] == "Joining the survey team"
    assert w.pm.post(f"/api/access-requests/{pending[0]['id']}/approve").status_code == 200
    assert w.outsider.get("/api/settings/access").json()["requests"][0]["status"] == "approved"
    assert len(w.outsider.get("/api/settings/access").json()["projects"]) == 1
