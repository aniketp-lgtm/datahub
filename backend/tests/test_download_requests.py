from tests.conftest import docx_bytes


def files(w, n=3, client=None):
    return [w.upload(client or w.emp, name=f"f{i}.docx", content=docx_bytes(f"file {i}")).json()["id"] for i in range(n)]


def ask(c, w, ids=None, **kw):
    body = {"project_id": w.p1, "file_ids": ids or [], "reason": "Need them for the client meeting", "days": 7, **kw}
    return c.post("/api/download-requests", json=body)


def decide(c, rid, approve=(), deny=(), **kw):
    return c.post(f"/api/download-requests/{rid}/decide", json={"approve": list(approve), "deny": list(deny), **kw})


def waiting(c):
    return c.get("/api/download-requests").json()["to_decide"]


def item_ids(c, rid):
    return {i["file"]["name"]: i["id"] for r in c.get("/api/download-requests").json()["mine"] if r["id"] == rid for i in r["items"]}


def can_dl(c, fid):
    return c.get(f"/api/files/{fid}/download").status_code


def test_nobody_but_admin_downloads_freely(w):
    fid = files(w, 1)[0]
    for who in (w.emp, w.emp2, w.pm, w.mgr):
        assert can_dl(who, fid) == 403, who
    assert can_dl(w.admin, fid) == 200
    assert w.emp.get(f"/api/files/{fid}").json()["download"] == "none"
    assert w.admin.get(f"/api/files/{fid}").json()["download"] == "free"
    assert w.admin.post("/api/download-requests", json={"project_id": w.p1, "file_ids": [fid], "reason": "just because", "days": 7}).status_code == 400
    assert "Refused: download" in [i["action"] for i in w.admin.get("/api/audit").json()["items"]]


def test_full_chain_with_partial_decisions(w):
    a, b, c = files(w, 3)
    r = ask(w.emp, w, [a, b, c])
    assert r.status_code == 201 and r.json()["files"] == 3 and r.json()["first_step"] == "project_manager"
    rid = r.json()["id"]
    ids = item_ids(w.emp, rid)
    assert w.emp.get(f"/api/files/{a}").json()["download"] == "pending"
    # only the project manager sees it first; manager and admin see nothing yet
    assert len(waiting(w.pm)) == 1 and waiting(w.mgr) == [] and waiting(w.admin) == []
    assert waiting(w.emp) == [] and waiting(w.emp2) == []
    # the PM approves two and refuses one
    out = decide(w.pm, rid, approve=[ids["f0.docx"], ids["f1.docx"]], deny=[ids["f2.docx"]], note="Not that one").json()
    assert out["done"] == 3
    assert waiting(w.pm) == [] and waiting(w.admin) == []                          # the admin has not got it yet
    assert [i["file"]["name"] for i in waiting(w.mgr)[0]["items"]] == ["f0.docx", "f1.docx"]
    assert waiting(w.mgr)[0]["items"][0]["trail"][0]["stage"] == "project_manager"
    assert can_dl(w.emp, a) == 403
    # the manager approves one and refuses the other
    assert decide(w.mgr, rid, approve=[ids["f0.docx"]], deny=[ids["f1.docx"]]).json()["done"] == 2
    assert [i["file"]["name"] for i in waiting(w.admin)[0]["items"]] == ["f0.docx"]
    assert can_dl(w.emp, a) == 403                                                 # not granted until the admin approves
    # the admin grants for a shorter time than asked
    assert decide(w.admin, rid, approve=[ids["f0.docx"]], days=1).json()["done"] == 1
    assert can_dl(w.emp, a) == 200 and can_dl(w.emp, b) == 403 and can_dl(w.emp, c) == 403
    assert can_dl(w.emp2, a) == 403                                                # a grant is personal
    mine = {i["file"]["name"]: i for i in w.emp.get("/api/download-requests").json()["mine"][0]["items"]}
    assert [mine[k]["state"] for k in sorted(mine)] == ["granted", "denied", "denied"]
    assert mine["f2.docx"]["trail"][0]["note"] == "Not that one"
    assert w.emp.get(f"/api/files/{a}").json()["download"] == "granted"
    notes = [n["title"] for n in w.emp.get("/api/notifications").json()["items"]]
    assert any("approved for download" in t for t in notes) and any("refused" in t for t in notes)
    # decided files cannot be decided again
    assert decide(w.admin, rid, approve=[ids["f1.docx"]]).json()["results"][0]["error"]


def test_who_can_decide(w):
    a = files(w, 1)[0]
    rid = ask(w.emp, w, [a]).json()["id"]
    iid = item_ids(w.emp, rid)["f0.docx"]
    for stranger in (w.emp, w.emp2, w.mgr, w.mgr2, w.admin, w.outsider):           # nobody else, and nobody out of turn
        assert decide(stranger, rid, approve=[iid]).json()["done"] == 0, stranger
    assert decide(w.pm, rid, approve=[iid]).json()["done"] == 1
    assert decide(w.pm, rid, approve=[iid]).json()["done"] == 0                    # the PM has had their turn
    assert decide(w.mgr2, rid, approve=[iid]).json()["done"] == 0                  # another group's manager
    assert decide(w.admin, rid, approve=[iid]).json()["done"] == 0                 # admin waits for the manager
    assert decide(w.mgr, rid, approve=[iid]).json()["done"] == 1
    assert decide(w.pm, rid, approve=[iid]).json()["done"] == 0
    assert decide(w.admin, rid, approve=[iid]).json()["done"] == 1
    assert decide(w.admin, rid, approve=[iid], deny=[iid]).status_code == 400
    actions = [i["action"] for i in w.admin.get("/api/audit").json()["items"]]
    assert "Refused: decide download" in actions and "Download request decided" in actions


def test_steps_are_skipped_and_roles_start_higher(w):
    a, b = files(w, 2)
    # a project manager asks: it starts with the manager
    assert w.pm.post("/api/download-requests", json={"project_id": w.p1, "file_ids": [a], "reason": "for the review", "days": 1}).json()["first_step"] == "manager"
    # a manager asks: it goes straight to the admin
    r = w.mgr.post("/api/download-requests", json={"project_id": w.p1, "file_ids": [b], "reason": "for the review", "days": 1})
    assert r.status_code == 201 and r.json()["first_step"] == "admin" and len(waiting(w.admin)) == 1
    # a project without a project manager skips that step for an employee
    c = w.upload(w.emp, name="extra.docx", content=docx_bytes("extra")).json()["id"]
    assert w.revoke(w.mgr, "pm").status_code == 200
    assert w.grant(w.mgr, "emp", "upload").status_code == 200       # removing the PM also removed what they had granted
    r = ask(w.emp, w, [c])
    assert r.json()["first_step"] == "manager"
    # and with no manager in the group either, it goes to the admin
    assert w.admin.patch(f"/api/admin/users/{w.ids['mgr']}", json={"group_ids": []}).status_code == 200
    d = w.upload(w.admin, name="g.docx", content=docx_bytes("g")).json()["id"]
    assert ask(w.emp, w, [d]).json()["first_step"] == "admin"


def test_whole_project_folders_and_duplicates(w):
    top = w.pm.post(f"/api/projects/{w.p1}/folders", json={"name": "Docs"}).json()["id"]
    inside = w.emp.post(f"/api/projects/{w.p1}/files", files={"file": ("in.docx", docx_bytes("in"))}, data={"folder_id": top}).json()["id"]
    outside = files(w, 1)[0]
    r = ask(w.emp2, w, folder_ids=[top])
    assert r.json()["files"] == 1
    assert ask(w.emp2, w, folder_ids=[top]).status_code == 409                     # already asked for
    r = ask(w.emp2, w, whole_project=True)
    assert r.status_code == 201 and r.json()["files"] == 1 and r.json()["already_covered"] == 1
    assert ask(w.emp2, w).status_code == 400                                       # nothing chosen
    assert w.emp2.post("/api/download-requests", json={"project_id": w.p1, "file_ids": [outside], "reason": "ab", "days": 7}).status_code == 422
    assert w.emp2.post("/api/download-requests", json={"project_id": w.p1, "file_ids": [outside], "reason": "enough", "days": 5}).status_code == 400
    assert ask(w.outsider, w, [outside]).status_code == 404                        # a project they cannot see
    # a file from another project cannot ride along
    other = w.upload(w.mgr2, name="o.docx", content=docx_bytes("o"), project=w.p2).json()["id"]
    assert ask(w.emp2, w, [other]).status_code == 400


def test_cancel_revoke_and_expiry(w):
    a, b = files(w, 2)
    rid = ask(w.emp, w, [a, b]).json()["id"]
    assert w.emp2.post(f"/api/download-requests/{rid}/cancel").status_code == 404
    assert w.emp.post(f"/api/download-requests/{rid}/cancel").json()["cancelled"] == 2
    assert waiting(w.pm) == []
    rid = ask(w.emp, w, [a]).json()["id"]
    iid = item_ids(w.emp, rid)["f0.docx"]
    for who in (w.pm, w.mgr, w.admin):
        assert decide(who, rid, approve=[iid]).json()["done"] == 1
    assert can_dl(w.emp, a) == 200
    grants = w.admin.get("/api/download-requests").json()["grants"]
    assert len(grants) == 1 and grants[0]["user"] and w.emp.get("/api/download-requests").json()["grants"] == []
    assert w.mgr.post(f"/api/download-grants/{iid}/revoke").status_code == 403
    assert w.admin.post(f"/api/download-grants/{iid}/revoke").status_code == 200
    assert can_dl(w.emp, a) == 403
    # an expired grant stops working
    rid = ask(w.emp, w, [b]).json()["id"]
    iid = item_ids(w.emp, rid)["f1.docx"]
    for who in (w.pm, w.mgr, w.admin):
        decide(who, rid, approve=[iid])
    assert can_dl(w.emp, b) == 200
    from app.db import SessionLocal
    from app.models import DownloadItem, now
    from datetime import timedelta
    import uuid
    with SessionLocal() as db:
        db.get(DownloadItem, uuid.UUID(iid)).expires_at = now() - timedelta(minutes=1)
        db.commit()
    assert can_dl(w.emp, b) == 403
    assert w.emp.get("/api/download-requests/count").json() == {"waiting": 0}


def titles(c):
    return [n["title"] for n in c.get("/api/notifications").json()["items"]]


def test_requests_show_up_in_notifications(w):
    a = files(w, 1)[0]
    ask(w.emp, w, [a])
    assert any(t.startswith("You asked to download 1 file") for t in titles(w.emp))          # a receipt for the sender
    assert any("asks to download 1 file" in t for t in titles(w.pm))                          # the first approver
    assert not any("asks to download" in t for t in titles(w.mgr) + titles(w.admin))          # later steps are told when it reaches them
    # an access request reaches the deciders, every administrator, and leaves a receipt
    r = w.outsider.post("/api/access-requests", json={"project_id": w.p1, "level": "view", "reason": "need it"})
    assert r.status_code == 201
    assert any("You asked for" in t for t in titles(w.outsider))
    for who in (w.pm, w.mgr, w.admin):
        assert any(t.startswith("outsider") or "asks for" in t for t in titles(who)), who
