import io

from tests.conftest import docx_bytes


def test_upload_rules(w):
    assert w.upload(w.emp2).status_code == 403                    # view-only
    assert w.upload(w.outsider).status_code == 404                # hidden project
    assert w.upload(w.emp, name="tool.exe", content=b"MZ").status_code == 415
    assert w.upload(w.emp, name="empty.pdf", content=b"").status_code == 400
    r = w.upload(w.emp, tags="Finance, Q3")
    assert r.status_code == 201
    f = w.emp.get(f"/api/files/{r.json()['id']}").json()
    assert f["status"] == "ready" and f["tags"] == ["finance", "q3"] and f["current_version"] == 1


def test_identical_file_is_caught(w):
    content = docx_bytes("the same bytes twice")
    first = w.upload(w.emp, content=content).json()
    again = w.upload(w.pm, name="copy.docx", content=content)
    assert again.status_code == 409
    assert again.json()["detail"]["existing_file_id"] == first["id"]


def test_search_inside_content_and_scope(w):
    w.upload(w.emp, name="plan.docx", content=docx_bytes("Budget for the lighthouse renovation"))
    w.upload(w.mgr2, name="secret.docx", content=docx_bytes("lighthouse acquisition memo"), project=w.p2)
    hits = w.emp.get("/api/files?q=lighthouse").json()
    assert [i["name"] for i in hits["items"]] == ["plan.docx"]     # other project never leaks
    assert "[[" in hits["items"][0]["snippet"]
    assert w.admin.get("/api/files?q=lighthouse").json()["total"] == 2
    assert w.outsider.get("/api/files?q=lighthouse").json()["total"] == 0
    assert w.emp.get("/api/files?q=plan").json()["total"] == 1     # by name
    assert w.emp.get("/api/files?q=renovations").json()["total"] == 1  # word stemming


def test_filters_and_sort(w):
    w.upload(w.emp, name="b.docx", content=docx_bytes("one"), tags="alpha")
    w.upload(w.pm, name="a.csv", content=b"name,city\nAda,Porto\n" * 50)
    w.upload(w.emp, name="c.mp3", content=b"ID3" + b"\0" * 5000)
    get = lambda qs: [i["name"] for i in w.emp2.get("/api/files?" + qs).json()["items"]]
    assert get("sort=name&order=asc") == ["a.csv", "b.docx", "c.mp3"]
    assert get("sort=size&order=desc")[0] == "b.docx"
    assert get("type=spreadsheet") == ["a.csv"]
    assert get("type=audio,word&sort=name&order=asc") == ["b.docx", "c.mp3"]
    assert get("tag=alpha") == ["b.docx"]
    assert get(f"uploader_id={w.ids['pm']}") == ["a.csv"]
    assert get("max_size=2000") == ["a.csv"]
    assert get("date_from=2999-01-01") == []
    assert get("q=Porto") == ["a.csv"]
    facets = w.emp2.get("/api/files/facets").json()
    assert facets["tags"] == ["alpha"] and len(facets["uploaders"]) == 2


def test_download_signed_link(w):
    content = docx_bytes("download me")
    fid = w.upload(w.emp, content=content).json()["id"]
    assert w.outsider.get(f"/api/files/{fid}/download").status_code == 404
    assert w.emp2.get(f"/api/files/{fid}/download").status_code == 403   # needs an approved request
    r = w.admin.get(f"/api/files/{fid}/download")
    assert r.status_code == 200
    from fastapi.testclient import TestClient
    from app.main import app
    raw = TestClient(app).get(r.json()["url"])
    assert raw.status_code == 200 and raw.content == content
    assert TestClient(app).get(r.json()["url"][:-3] + "abc").status_code == 403
    actions = [i["action"] for i in w.admin.get("/api/audit").json()["items"]]
    assert "File downloaded" in actions


def test_versions(w):
    fid = w.upload(w.emp, content=docx_bytes("first draft walrus")).json()["id"]
    v2 = docx_bytes("second draft pelican")
    assert w.emp2.post(f"/api/files/{fid}/versions", files={"file": ("n.docx", v2)}).status_code == 403
    assert w.emp.post(f"/api/files/{fid}/versions", files={"file": ("n.pdf", b"%PDF")}).status_code == 415
    assert w.emp.post(f"/api/files/{fid}/versions", files={"file": ("n.docx", v2)}).status_code == 201
    d = w.emp.get(f"/api/files/{fid}").json()
    assert d["current_version"] == 2 and [v["version_no"] for v in d["versions"]] == [2, 1]
    assert w.emp.get("/api/files?q=pelican").json()["total"] == 1
    assert w.emp.get("/api/files?q=walrus").json()["total"] == 0   # search follows the current version
    assert w.admin.get(f"/api/files/{fid}/download?version=1").status_code == 200


def test_rename_and_tags(w):
    fid = w.upload(w.emp).json()["id"]
    assert w.emp2.patch(f"/api/files/{fid}", json={"name": "x.docx"}).status_code == 403
    assert w.emp.patch(f"/api/files/{fid}", json={"name": "x.pdf"}).status_code == 400
    r = w.pm.patch(f"/api/files/{fid}", json={"name": "renamed.docx", "tags": ["Board"]})
    assert r.status_code == 200 and r.json()["name"] == "renamed.docx" and r.json()["tags"] == ["board"]


def test_trash_restore_purge(w):
    fid = w.upload(w.emp).json()["id"]
    assert w.emp2.delete(f"/api/files/{fid}").status_code == 403
    assert w.emp.delete(f"/api/files/{fid}").status_code == 200
    assert w.emp.get("/api/files").json()["total"] == 0
    assert w.emp.get(f"/api/files/{fid}/download").status_code == 404
    assert [i["id"] for i in w.pm.get("/api/trash").json()["items"]] == [fid]
    assert w.emp2.get("/api/trash").json()["items"] == []
    assert w.mgr.delete(f"/api/files/{fid}/purge").status_code == 403    # admin only
    assert w.pm.post(f"/api/files/{fid}/restore").status_code == 200
    assert w.admin.delete(f"/api/files/{fid}/purge").status_code == 409  # must be in trash first
    w.pm.delete(f"/api/files/{fid}")
    assert w.admin.delete(f"/api/files/{fid}/purge").status_code == 200
    assert w.admin.get(f"/api/files/{fid}").status_code == 404
    assert w.upload(w.emp).status_code == 201                            # same content can return after purge


def test_unreadable_file_still_listed(w):
    r = w.upload(w.emp, name="broken.pdf", content=b"not really a pdf")
    assert r.status_code == 201
    f = w.emp.get(f"/api/files/{r.json()['id']}").json()
    assert f["status"] == "ready" and f["extraction_failed"] is True
    assert w.emp.get("/api/files?q=broken").json()["total"] == 1


def test_extraction_formats():
    from openpyxl import Workbook
    from pptx import Presentation
    from pptx.util import Inches
    from app.extract import extract_text
    wb = Workbook(); wb.active.append(["Revenue", 1200]); b = io.BytesIO(); wb.save(b); b.seek(0)
    assert "Revenue 1200" in extract_text("a.xlsx", "spreadsheet", b.getvalue())
    p = Presentation(); s = p.slides.add_slide(p.slide_layouts[5])
    s.shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(1)).text_frame.text = "Roadmap slide"
    b = io.BytesIO(); p.save(b); b.seek(0)
    assert "Roadmap slide" in extract_text("a.pptx", "presentation", b.getvalue())
    assert extract_text("a.mp3", "audio", b"x") is None


def test_uploader_is_told_when_a_file_is_ready(w):
    fid = w.upload(w.emp, name="notes.csv", content=b"a,b\n1,2\n").json()["id"]
    assert all(i["id"] != fid for i in w.emp.get("/api/files/processing").json())     # already done in tests
    items = w.emp.get("/api/notifications").json()
    items = items["items"] if isinstance(items, dict) else items
    assert any(n["title"] == "notes.csv is ready" and n["link"] == f"/files/{fid}" for n in items)
    assert w.emp2.get("/api/files/processing").json() == []
