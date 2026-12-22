"""Duplicates are detected and shown to a person; nothing is removed automatically."""
import io

from tests.conftest import docx_bytes

LONG = ("The harbour expansion project will dredge the northern basin and extend the main quay by two "
        "hundred metres. Work is planned in three stages across eighteen months, beginning with the survey "
        "and environmental review, followed by dredging, and ending with construction of the new berths "
        "and the installation of cranes, lighting and shore power for visiting vessels of every size.")

CSV_A = b"id,name,city,amount\n1,Ada,Porto,100\n2,Ben,Lisbon,200\n3,Cy,Faro,300\n"


def xlsx(rows):
    from openpyxl import Workbook
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def findings(client, fid):
    return client.get(f"/api/files/{fid}").json()["duplicates"]


def test_same_name_asks_first(w):
    first = w.upload(w.emp, name="plan.docx", content=docx_bytes("one")).json()
    r = w.upload(w.pm, name="Plan.docx", content=docx_bytes("two"))
    assert r.status_code == 409
    d = r.json()["detail"]
    assert d["kind"] == "same_name" and d["existing_file_id"] == first["id"] and d["can_version"] is True
    keep = w.pm.post(f"/api/projects/{w.p1}/files", files={"file": ("Plan.docx", docx_bytes("two"))},
                     data={"on_same_name": "keep_both"})
    assert keep.status_code == 201
    assert w.pm.get(f"/api/files?project_id={w.p1}").json()["total"] == 2


def test_identical_in_other_project_is_mentioned_only_if_visible(w):
    content = docx_bytes("shared appendix")
    w.upload(w.mgr2, name="a.docx", content=content, project=w.p2)
    assert w.upload(w.emp, name="a.docx", content=content).json()["also_in"] == []      # emp cannot see Beta
    w.emp.delete(f"/api/files/{w.emp.get('/api/files').json()['items'][0]['id']}")
    assert w.upload(w.admin, name="a.docx", content=content).json()["also_in"] == ["Beta"]


def test_similar_content_is_flagged(w):
    a = w.upload(w.emp, name="report.docx", content=docx_bytes(LONG)).json()["id"]
    b = w.upload(w.pm, name="report-final.docx", content=docx_bytes(LONG + " Approved by the board.")).json()["id"]
    c = w.upload(w.pm, name="other.docx", content=docx_bytes(" ".join(f"word{i}" for i in range(80)))).json()["id"]
    found = findings(w.emp2, b)
    assert [f["kind"] for f in found] == ["similar_content"]
    assert found[0]["other"]["id"] == a and found[0]["count"] >= 80
    assert found[0]["can_decide"] is False                    # view-only user sees it but cannot decide
    assert findings(w.emp, a)[0]["file"]["id"] == b           # shown on both files
    assert findings(w.emp, c) == []


def test_repeated_rows_inside_one_file(w):
    fid = w.upload(w.emp, name="list.csv", content=CSV_A + b"2, BEN ,lisbon,200.0\n").json()["id"]
    found = findings(w.emp, fid)
    assert [(f["kind"], f["count"], f["total"]) for f in found] == [("repeated_rows", 1, 4)]
    assert found[0]["examples"][0]["row_this"] == 5 and found[0]["examples"][0]["row_first"] == 3


def test_row_overlap_and_conflict_between_spreadsheets(w):
    a = w.upload(w.emp, name="jan.csv", content=CSV_A).json()["id"]
    # same columns in another order and another format; row 2 changed, row 4 new
    b_rows = [["name", "id", "amount", "city"], ["Ada", 1, 100, "Porto"], ["Ben", 2, 250, "Lisbon"],
              ["Cy", 3, 300, "Faro"], ["Di", 4, 50, "Braga"], ["Di", 4, 50, "Braga"]]
    b = w.upload(w.pm, name="feb.xlsx", content=xlsx(b_rows)).json()["id"]
    found = {f["kind"]: f for f in findings(w.pm, b)}
    assert set(found) == {"row_overlap", "row_conflict", "repeated_rows"}
    assert found["row_overlap"]["count"] == 2 and found["row_overlap"]["other"]["id"] == a
    conflict = found["row_conflict"]
    assert conflict["count"] == 1
    assert conflict["examples"][0]["differences"] == [{"column": "amount", "this": "250", "other": "200"}]
    # different columns: not compared
    c = w.upload(w.pm, name="other.csv", content=b"sku,price\n1,100\n2,200\n").json()["id"]
    assert findings(w.pm, c) == []


def test_rows_are_not_compared_across_projects(w):
    w.upload(w.mgr2, name="jan.csv", content=CSV_A + b"9,Zed,Beja,1\n", project=w.p2)
    fid = w.upload(w.emp, name="jan.csv", content=CSV_A).json()["id"]
    assert findings(w.emp, fid) == []


def test_decisions(w):
    a = w.upload(w.emp, name="jan.csv", content=CSV_A).json()["id"]
    b = w.upload(w.pm, name="feb.csv", content=CSV_A + b"4,Di,Braga,50\n").json()["id"]
    listed = w.pm.get("/api/duplicates").json()
    assert len(listed) == 1 and listed[0]["kind"] == "row_overlap" and listed[0]["count"] == 3
    did = listed[0]["id"]
    assert w.emp.get("/api/duplicates").json() == []                  # not emp's upload, emp manages nothing
    assert w.outsider.post(f"/api/duplicates/{did}/keep").status_code == 404
    assert w.emp.post(f"/api/duplicates/{did}/keep").status_code == 403
    assert w.pm.post(f"/api/duplicates/{did}/keep").status_code == 200
    assert w.pm.post(f"/api/duplicates/{did}/keep").status_code == 409
    assert w.pm.get("/api/duplicates").json() == []
    assert w.pm.get(f"/api/files/{a}").status_code == 200             # both files are still there
    assert w.pm.get(f"/api/files/{b}").status_code == 200
    assert "Duplicate reviewed: kept" in [i["action"] for i in w.admin.get("/api/audit").json()["items"]]


def test_trashing_one_file_closes_the_finding(w):
    w.upload(w.emp, name="jan.csv", content=CSV_A)
    b = w.upload(w.pm, name="feb.csv", content=CSV_A + b"4,Di,Braga,50\n").json()["id"]
    assert len(w.pm.get("/api/duplicates").json()) == 1
    assert w.pm.delete(f"/api/files/{b}").status_code == 200
    assert w.pm.get("/api/duplicates").json() == []


def test_new_version_is_rechecked(w):
    w.upload(w.emp, name="jan.csv", content=CSV_A)
    b = w.upload(w.pm, name="feb.csv", content=b"id,name,city,amount\n7,Gil,Evora,70\n8,Hal,Tavira,80\n").json()["id"]
    assert findings(w.pm, b) == []
    v2 = b"id,name,city,amount\n1,Ada,Porto,100\n8,Hal,Tavira,80\n"
    assert w.pm.post(f"/api/files/{b}/versions", files={"file": ("feb.csv", v2)}).status_code == 201
    assert [f["kind"] for f in findings(w.pm, b)] == ["row_overlap"]


def test_restore_blocked_when_same_content_came_back(w):
    content = docx_bytes("unique words here")
    a = w.upload(w.emp, name="a.docx", content=content).json()["id"]
    w.emp.delete(f"/api/files/{a}")
    assert w.upload(w.pm, name="b.docx", content=content).status_code == 201
    assert w.emp.post(f"/api/files/{a}/restore").status_code == 409


def test_folders(w):
    assert w.emp2.post(f"/api/projects/{w.p1}/folders", json={"name": "X"}).status_code == 403     # view-only
    assert w.outsider.get(f"/api/projects/{w.p1}/folders").status_code == 404
    top = w.emp.post(f"/api/projects/{w.p1}/folders", json={"name": "Contracts"}).json()["id"]
    assert w.emp.post(f"/api/projects/{w.p1}/folders", json={"name": "contracts"}).status_code == 409
    sub = w.emp.post(f"/api/projects/{w.p1}/folders", json={"name": "2026", "parent_id": top}).json()["id"]
    r = w.emp.post(f"/api/projects/{w.p1}/files", files={"file": ("c.docx", docx_bytes("contract"))},
                   data={"folder_id": sub})
    assert r.status_code == 201 and r.json()["folder_id"] == sub
    fid = r.json()["id"]
    get = lambda qs: [i["name"] for i in w.emp.get(f"/api/files?project_id={w.p1}&{qs}").json()["items"]]
    assert get("folder=root") == [] and get(f"folder={sub}") == ["c.docx"] and get("") == ["c.docx"]
    # same name is only a clash inside the same folder
    assert w.upload(w.emp, name="c.docx", content=docx_bytes("different")).status_code == 201
    # a folder from another project is refused
    other = w.mgr2.post(f"/api/projects/{w.p2}/folders", json={"name": "Beta things"}).json()["id"]
    assert w.emp.patch(f"/api/files/{fid}", json={"folder_id": other}).status_code == 400
    # delete rules: PM and above; a folder goes to the trash with everything inside it
    assert w.emp.delete(f"/api/folders/{sub}").status_code == 403
    assert w.emp.patch(f"/api/files/{fid}", json={"folder_id": top}).status_code == 200
    assert w.pm.delete(f"/api/folders/{sub}").status_code == 200
    assert w.pm.patch(f"/api/folders/{top}", json={"name": "Agreements"}).status_code == 200
    folders = w.emp2.get(f"/api/projects/{w.p1}/folders").json()
    assert [(f["name"], f["file_count"]) for f in folders] == [("Agreements", 1)]
    assert w.emp.patch(f"/api/files/{fid}", json={"folder_id": None}).status_code == 409     # another c.docx is at the top
    assert w.emp.patch(f"/api/files/{fid}", json={"name": "d.docx"}).status_code == 200
    assert w.emp.patch(f"/api/files/{fid}", json={"folder_id": None}).json()["folder_id"] is None
