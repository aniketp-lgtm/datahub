import io

from tests.conftest import docx_bytes


def folder(client, w, name, parent=None, project=None):
    r = client.post(f"/api/projects/{project or w.p1}/folders", json={"name": name, "parent_id": parent})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def put(client, w, name, text, fid=None, project=None):
    r = client.post(f"/api/projects/{project or w.p1}/files", files={"file": (name, docx_bytes(text))},
                    data={"folder_id": fid} if fid else {})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def items(*pairs):
    return [{"kind": k, "id": i} for k, i in pairs]


def test_rename_rules(w):
    a, b = put(w.emp, w, "a.docx", "one"), put(w.emp, w, "b.docx", "two")
    rn = lambda c, kind, i, name: c.post("/api/items/rename", json={"kind": kind, "id": i, "name": name})
    assert rn(w.emp, "file", a, "plan").json()["name"] == "plan.docx"                  # the extension stays
    assert rn(w.emp, "file", a, "b.docx").status_code == 409                            # no overwriting
    assert rn(w.emp, "file", a, "B.DOCX").status_code == 409                            # not even by case
    assert rn(w.emp, "file", a, "x.pdf").status_code == 400                             # not another kind of file
    for bad in ("", "  ", "a/b", "a:b", "what?", "dots.", ".."):
        assert rn(w.emp, "file", a, bad).status_code == 400, bad
    assert rn(w.emp2, "file", a, "mine").status_code == 403                             # view-only
    assert rn(w.outsider, "file", a, "mine").status_code == 404
    f1 = folder(w.pm, w, "Docs")
    assert rn(w.emp, "folder", f1, "Papers").status_code == 403                         # folders: project manager
    assert rn(w.pm, "folder", f1, "Papers").json()["name"] == "Papers"
    folder(w.pm, w, "Other")
    assert rn(w.pm, "folder", f1, "other").status_code == 409
    assert w.emp.get(f"/api/files/{a}").json()["name"] == "plan.docx"                   # stored, not just shown


def test_delete_in_bulk_with_folders_and_the_trash(w):
    top = folder(w.pm, w, "Top")
    sub = folder(w.pm, w, "Sub", top)
    f1, f2 = put(w.emp, w, "one.docx", "1", top), put(w.emp, w, "two.docx", "2", sub)
    loose = put(w.emp, w, "loose.docx", "3")
    out = w.emp.post("/api/items/delete", json={"items": items(("folder", top), ("file", loose))}).json()
    assert out["done"] == 1 and out["failed"] == 1                                       # a member cannot delete folders
    assert "project manager" in out["results"][0]["error"] and out["results"][1]["ok"]
    out = w.pm.post("/api/items/delete", json={"items": items(("folder", top))}).json()
    assert out["done"] == 1
    assert w.emp.get(f"/api/files?project_id={w.p1}").json()["total"] == 0               # nothing of it is listed any more
    assert [f["name"] for f in w.pm.get(f"/api/projects/{w.p1}/folders").json()] == []
    assert w.emp.get(f"/api/files/{f2}/download").status_code == 404
    trash = w.pm.get("/api/trash").json()
    assert [(f["name"], f["files"], f["folders"], f["location"]) for f in trash["folders"]] == [("Top", 2, 1, "Alpha")] \
        or trash["folders"][0]["name"] == "Top"
    assert trash["folders"][0]["files"] == 2 and trash["folders"][0]["folders"] == 1
    assert trash["folders"][0]["deleted_by"] and [i["name"] for i in trash["items"]] == ["loose.docx"]
    assert w.emp.post(f"/api/folders/{top}/restore").status_code == 403
    r = w.pm.post(f"/api/folders/{top}/restore").json()
    assert r["restored_folders"] == 2 and r["files_left_in_trash"] == 0
    assert sorted(f["name"] for f in w.pm.get(f"/api/projects/{w.p1}/folders").json()) == ["Sub", "Top"]
    assert w.emp.get(f"/api/files?project_id={w.p1}&folder={sub}").json()["total"] == 1
    # permanent deletion: an administrator only, and only from the trash
    w.pm.post("/api/items/delete", json={"items": items(("folder", top))})
    assert w.pm.delete(f"/api/folders/{top}/purge").status_code == 403
    assert w.admin.delete(f"/api/folders/{top}/purge").status_code == 200
    assert w.admin.get("/api/trash").json()["folders"] == []
    assert w.admin.delete(f"/api/folders/{sub}/purge").status_code == 404


def test_move_rules(w):
    a, b = folder(w.pm, w, "A"), folder(w.pm, w, "B")
    inner = folder(w.pm, w, "Inner", a)
    f1, f2 = put(w.emp, w, "x.docx", "x", a), put(w.emp, w, "y.docx", "y")
    mv = lambda c, its, dest, project=None, **kw: c.post("/api/items/move", json={
        "items": its, "project_id": project or w.p1, "folder_id": dest, **kw}).json()
    out = mv(w.emp, items(("file", f1), ("file", f2)), b)
    assert out["done"] == 2 and w.emp.get(f"/api/files?project_id={w.p1}&folder={b}").json()["total"] == 2
    assert mv(w.emp, items(("file", f1)), b)["results"][0]["error"] == "It is already in this folder"
    # a folder cannot go into itself or inside itself
    assert "into itself" in mv(w.pm, items(("folder", a)), inner)["results"][0]["error"]
    assert "into itself" in mv(w.pm, items(("folder", a)), a)["results"][0]["error"]
    assert mv(w.pm, items(("folder", inner)), b)["done"] == 1
    assert mv(w.emp, items(("folder", b)), a)["results"][0]["error"] == "Only a project manager can move folders"
    # a clash at the destination is refused, or both are kept when asked
    same = put(w.emp, w, "x.docx", "other x")
    assert "already exists" in mv(w.emp, items(("file", same)), b)["results"][0]["error"]
    kept = mv(w.emp, items(("file", same)), b, on_conflict="keep_both")
    assert kept["results"][0]["name"] == "x (2).docx"
    assert w.emp.get(f"/api/files/{same}").json()["name"] == "x (2).docx"
    # permissions: the destination needs upload access, and other projects are out of reach
    assert w.emp2.post("/api/items/move", json={"items": items(("file", f1)), "project_id": w.p1,
                                                "folder_id": None}).status_code == 403
    assert w.outsider.post("/api/items/move", json={"items": items(("file", f1)), "project_id": w.p1,
                                                    "folder_id": None}).status_code == 404
    other = folder(w.mgr2, w, "Elsewhere", project=w.p2)
    assert w.emp.post("/api/items/move", json={"items": items(("file", f1)), "project_id": w.p2,
                                               "folder_id": other}).status_code == 404   # that project is not theirs
    assert w.emp.post("/api/items/move", json={"items": items(("file", f1)), "project_id": w.p1,
                                               "folder_id": other}).status_code == 400
    # a stranger's file id reads as not found, not as forbidden
    assert w.outsider.post("/api/items/delete", json={"items": items(("file", f1))}).json()["results"][0]["error"] == "This file was not found"


def test_copy_creates_a_real_second_file(w):
    f1 = put(w.emp, w, "report.docx", "unique content")
    dest = folder(w.mgr2, w, "Inbox", project=w.p2)
    cp = lambda c, its, **kw: c.post("/api/items/copy", json={"items": its, "project_id": w.p2, "folder_id": dest, **kw})
    assert cp(w.emp, items(("file", f1))).status_code == 404                  # that project is not theirs
    r = cp(w.admin, items(("file", f1))).json()
    assert r["done"] == 1
    new = [i for i in w.admin.get(f"/api/files?project_id={w.p2}").json()["items"] if i["name"] == "report.docx"]
    assert len(new) == 1 and new[0]["id"] != f1 and new[0]["folder_id"] == dest and new[0]["size_bytes"] > 0
    assert w.emp.get(f"/api/files/{f1}").json()["name"] == "report.docx"      # the original stays
    dl = w.admin.get(f"/api/files/{new[0]['id']}/download").json()
    assert dl["url"]
    # the same content cannot be there twice; folders cannot be copied yet
    assert "does not keep the same content twice" in cp(w.admin, items(("file", f1))).json()["results"][0]["error"]
    assert "not supported" in cp(w.admin, items(("folder", dest))).json()["results"][0]["error"]
    same_project = w.emp.post("/api/items/copy", json={"items": items(("file", f1)), "project_id": w.p1, "folder_id": None}).json()
    assert same_project["failed"] == 1


def test_properties_and_listing_extras(w):
    top = folder(w.pm, w, "Top")
    sub = folder(w.pm, w, "Sub", top)
    f1 = put(w.emp, w, "one.docx", "1", sub)
    p = w.emp.get(f"/api/files/{f1}/properties").json()
    assert p["location"] == "Alpha / Top / Sub" and p["uploaded_by"] and p["can"]["rename"] and "storage_key" not in p
    assert w.emp2.get(f"/api/files/{f1}/properties").json()["can"]["rename"] is False
    d = w.emp2.get(f"/api/folders/{top}/properties").json()
    assert d["files"] == 1 and d["folders"] == 1 and d["created_by"] and d["can"]["delete"] is False
    assert w.outsider.get(f"/api/folders/{top}/properties").status_code == 404
    listed = w.emp.get(f"/api/files?project_id={w.p1}&ids_only=true").json()
    assert listed == {"ids": [f1], "total": 1}
    folders = w.emp.get(f"/api/projects/{w.p1}/folders").json()
    assert all(f["can_manage"] is False and f["updated_at"] for f in folders)
    assert w.emp.get(f"/api/files/{f1}").json()["updated_by"]
