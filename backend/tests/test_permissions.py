"""Every hierarchy rule: admin > manager > project manager > employee."""


def names(client):
    return [p["name"] for p in client.get("/api/projects").json()]


def test_visibility_by_role(w):
    assert names(w.admin) == ["Alpha", "Beta"]
    assert names(w.mgr) == ["Alpha"]          # manager sees only the groups they manage
    assert names(w.mgr2) == ["Beta"]
    assert names(w.pm) == ["Alpha"]
    assert names(w.emp) == ["Alpha"]
    assert names(w.outsider) == []


def test_hidden_project_is_not_found(w):
    assert w.outsider.get(f"/api/projects/{w.p1}").status_code == 404
    assert w.outsider.get(f"/api/files?project_id={w.p1}").status_code == 404
    assert w.mgr2.get(f"/api/projects/{w.p1}").status_code == 404   # other group's manager
    assert w.outsider.put(f"/api/projects/{w.p1}/access/{w.ids['emp']}", json={"level": "view"}).status_code == 404


def test_levels_reported(w):
    level = lambda c: c.get(f"/api/projects/{w.p1}").json()["my_level"]
    assert [level(c) for c in (w.admin, w.mgr, w.pm, w.emp, w.emp2)] == [4, 3, 2, 1, 1]


def test_employee_cannot_grant_or_list_access(w):
    assert w.grant(w.emp, "outsider", "view").status_code == 403
    assert w.emp.get(f"/api/projects/{w.p1}/access").status_code == 403


def test_pm_grants_only_below_themselves(w):
    assert w.grant(w.pm, "outsider", "view").status_code == 200
    assert w.grant(w.pm, "outsider", "upload").status_code == 200
    assert w.grant(w.pm, "outsider", "project_manager").status_code == 403


def test_no_self_service(w):
    assert w.grant(w.pm, "pm", "upload").status_code == 403
    assert w.revoke(w.pm, "pm").status_code == 403
    assert w.grant(w.mgr, "mgr", "project_manager").status_code == 403


def test_cannot_act_on_equals_or_superiors(w):
    assert w.grant(w.pm, "mgr", "view").status_code == 403       # superior
    assert w.grant(w.pm, "admin", "view").status_code == 403
    assert w.grant(w.mgr, "admin", "view").status_code == 403
    assert w.revoke(w.emp, "pm").status_code == 403


def test_lower_role_cannot_undo_higher_roles_grant(w):
    assert w.grant(w.admin, "outsider", "view").status_code == 200
    assert w.grant(w.mgr, "outsider", "upload").status_code == 403   # set by admin
    assert w.revoke(w.mgr, "outsider").status_code == 403
    assert w.revoke(w.pm, "outsider").status_code == 403
    assert w.grant(w.mgr, "emp", "view").status_code == 200          # set by PM: manager may change
    assert w.grant(w.pm, "emp", "upload").status_code == 403         # now set by manager: PM may not
    assert w.revoke(w.admin, "outsider").status_code == 200          # admin can always


def test_manager_can_replace_pm_and_only_one_pm(w):
    assert w.grant(w.mgr, "emp", "project_manager").status_code == 200
    members = {m["user"]["email"]: m["level"] for m in w.admin.get(f"/api/projects/{w.p1}/access").json()["members"]}
    assert members["emp@example.com"] == "project_manager"
    assert members["pm@example.com"] == "upload"


def test_manager_has_no_power_outside_their_group(w):
    assert w.grant(w.mgr, "emp", "view", project=w.p2).status_code == 404
    assert w.mgr.post("/api/projects", json={"name": "X", "group_id": w.g2}).status_code == 403
    assert w.mgr.post("/api/projects", json={"name": "Gamma", "group_id": w.g1}).status_code == 201
    assert w.pm.post("/api/projects", json={"name": "Y", "group_id": w.g1}).status_code == 403


def test_revoke_is_immediate(w):
    assert w.emp.get(f"/api/projects/{w.p1}").status_code == 200
    assert w.revoke(w.pm, "emp").status_code == 200
    assert w.emp.get(f"/api/projects/{w.p1}").status_code == 404
    assert names(w.emp) == []


def test_deactivated_user_is_logged_out_immediately(w):
    assert w.admin.patch(f"/api/admin/users/{w.ids['emp']}", json={"is_active": False}).status_code == 200
    assert w.emp.get("/api/projects").status_code == 401


def test_admin_pages_are_admin_only(w):
    for c in (w.mgr, w.pm, w.emp):
        assert c.get("/api/admin/users").status_code == 403
        assert c.post("/api/admin/users", json={"email": "x@example.com", "name": "X"}).status_code == 403
    assert w.admin.patch(f"/api/admin/users/{w.ids['admin']}", json={"system_role": "user"}).status_code == 403


def test_access_requests(w):
    req = w.outsider.get("/api/projects/requestable").json()
    assert {r["name"] for r in req} == {"Alpha", "Beta"}
    rid = w.outsider.post("/api/access-requests", json={"project_id": w.p1, "level": "view"}).json()["id"]
    assert w.outsider.post("/api/access-requests", json={"project_id": w.p1}).status_code == 409
    assert w.emp.post(f"/api/access-requests/{rid}/approve").status_code == 403     # employee cannot decide
    assert w.mgr2.post(f"/api/access-requests/{rid}/approve").status_code == 404    # other group's manager
    assert w.outsider.post(f"/api/access-requests/{rid}/approve").status_code == 404  # not their own
    assert [r["id"] for r in w.pm.get("/api/access-requests").json()["to_decide"]] == [rid]
    assert w.pm.post(f"/api/access-requests/{rid}/approve").status_code == 200
    assert names(w.outsider) == ["Alpha"]
    assert w.pm.post(f"/api/access-requests/{rid}/approve").status_code == 409


def test_refusals_are_audited(w):
    w.grant(w.pm, "outsider", "project_manager")
    actions = [i["action"] for i in w.admin.get("/api/audit").json()["items"]]
    assert "Refused: access change" in actions


def test_audit_scope(w):
    assert w.emp.get("/api/audit").status_code == 403
    w.upload(w.mgr2, project=w.p2)
    projects = {i["project"] for i in w.pm.get("/api/audit").json()["items"]}
    assert projects == {"Alpha"}
    assert {i["project"] for i in w.admin.get("/api/audit").json()["items"]} >= {"Alpha", "Beta"}


def test_login_required_and_csrf_header(w):
    from fastapi.testclient import TestClient
    from app.main import app
    anon = TestClient(app)
    assert anon.get("/api/projects").status_code == 401
    assert anon.post("/api/auth/login", json={"email": "admin@example.com", "password": "x"}).status_code == 400
    anon.headers["X-DataHub"] = "1"
    assert anon.post("/api/auth/login", json={"email": "admin@example.com", "password": "wrong"}).status_code == 401


def test_lockout_after_failed_logins(w):
    from fastapi.testclient import TestClient
    from app.main import app
    from tests.conftest import PASSWORD
    c = TestClient(app, headers={"X-DataHub": "1"})
    for _ in range(5):
        assert c.post("/api/auth/login", json={"email": "emp@example.com", "password": "nope"}).status_code == 401
    assert c.post("/api/auth/login", json={"email": "emp@example.com", "password": PASSWORD}).status_code == 429


def test_verified_email_account_creation(w):
    from fastapi.testclient import TestClient
    from app.main import app
    r = w.admin.post("/api/admin/users", json={"email": "New@Example.com", "name": "New Person"})
    assert r.status_code == 201 and r.json()["verified"] is False
    token = r.json()["verify_link"].split("token=")[1]
    c = TestClient(app, headers={"X-DataHub": "1"})
    assert c.post("/api/auth/login", json={"email": "new@example.com", "password": "anything12345"}).status_code == 401
    assert c.post("/api/auth/verify-email", json={"token": "bad", "password": "a-long-password"}).status_code == 400
    assert c.post("/api/auth/verify-email", json={"token": token, "password": "a-long-password"}).status_code == 200
    assert c.post("/api/auth/verify-email", json={"token": token, "password": "a-long-password"}).status_code == 400
    assert c.post("/api/auth/login", json={"email": "new@example.com", "password": "a-long-password"}).status_code == 200
    assert w.admin.post("/api/admin/users", json={"email": "new@example.com", "name": "Dup"}).status_code == 409
