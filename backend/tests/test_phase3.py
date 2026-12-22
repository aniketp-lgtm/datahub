import io

from fastapi.testclient import TestClient

from app import registers as reg
from app import sample_data
from app.main import app
from tests.conftest import docx_bytes

SHEET = "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/edit"
SHEET2 = "https://docs.google.com/spreadsheets/d/2AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/edit"


# ---- preview ----

def test_preview_kinds_and_permissions(w):
    def up(name, data):
        return w.upload(w.emp, name=name, content=data).json()["id"]
    word = up("a.docx", docx_bytes("Hello preview"))
    deck = up("a.pptx", sample_data.pptx(("Title one", "Body text"), ("Second", "More")))
    sheet = up("a.csv", b"id,name\n1,Ada\n2,Ben\n")
    pdf = up("a.pdf", sample_data.pdf("Printable words"))
    audio = up("a.wav", sample_data.wav(0.2))
    assert w.outsider.get(f"/api/files/{word}/preview").status_code == 404
    d = w.emp2.get(f"/api/files/{word}/preview").json()
    assert d["kind"] == "document" and d["blocks"] == [{"t": "p", "text": "Hello preview"}]
    s = w.emp2.get(f"/api/files/{deck}/preview").json()
    assert s["kind"] == "slides" and s["slides"][0] == {"n": 1, "title": "Title one", "lines": ["Body text"]}
    t = w.emp2.get(f"/api/files/{sheet}/preview").json()
    assert t["kind"] == "table" and t["sheets"][0]["headers"] == ["id", "name"] and t["sheets"][0]["rows"][1] == ["2", "Ben"]
    anon = TestClient(app)
    p = w.emp2.get(f"/api/files/{pdf}/preview").json()
    r = anon.get(p["url"])
    assert p["kind"] == "pdf" and r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("inline") and r.headers["x-frame-options"] == "SAMEORIGIN"
    a = w.emp2.get(f"/api/files/{audio}/preview").json()
    part = anon.get(a["url"], headers={"Range": "bytes=0-99"})
    assert a["kind"] == "audio" and part.status_code == 206 and len(part.content) == 100     # seeking works
    assert w.emp2.get("/api/projects").headers["x-frame-options"] == "DENY"
    actions = [i["action"] for i in w.admin.get("/api/audit").json()["items"]]
    assert actions.count("File previewed") == 5
    # an upload cannot choose its own content type for the preview
    fake = w.emp.post(f"/api/projects/{w.p1}/files", files={"file": ("b.pdf", b"<script>alert(1)</script>", "text/html")}).json()["id"]
    assert anon.get(w.emp.get(f"/api/files/{fake}/preview").json()["url"]).headers["content-type"] == "application/pdf"


# ---- notifications ----

def titles(client, unread_only=False):
    items = client.get("/api/notifications").json()["items"]
    return [n["title"] for n in items if not (unread_only and n["read"])]


def test_notifications_for_access_events(w):
    for c in (w.pm, w.emp, w.emp2, w.mgr, w.admin):
        c.post("/api/notifications/read")
    assert "You now have Upload access to Alpha" in titles(w.emp)            # from the fixture's grants
    rid = w.outsider.post("/api/access-requests", json={"project_id": w.p1, "level": "view"}).json()["id"]
    want = "Outsider asks for View access to Alpha"
    assert want in titles(w.pm, True) and want in titles(w.mgr, True)
    assert want in titles(w.admin) and want not in titles(w.emp) and want not in titles(w.mgr2)
    w.pm.post(f"/api/access-requests/{rid}/approve")
    assert titles(w.outsider, True) == ["Your request for Alpha was approved", "You asked for View access to Alpha"]
    w.grant(w.pm, "outsider", "upload")
    w.revoke(w.pm, "outsider")
    assert titles(w.outsider, True)[:2] == ["Your access to Alpha was removed", "Your access to Alpha is now Upload"]
    w.grant(w.mgr, "emp", "project_manager")
    assert "You are no longer project manager of Alpha" in titles(w.pm, True)
    assert titles(w.pm) == [t for t in titles(w.pm) if "Pm" not in t]         # nobody is told about their own action
    # read state
    n = w.outsider.get("/api/notifications").json()
    assert n["unread"] == 4
    w.outsider.post(f"/api/notifications/{n['items'][0]['id']}/read")
    assert w.outsider.get("/api/notifications/count").json() == {"unread": 3}
    w.emp.post(f"/api/notifications/{n['items'][1]['id']}/read")            # someone else's: no effect
    assert w.outsider.get("/api/notifications/count").json() == {"unread": 3}
    w.outsider.post("/api/notifications/read")
    assert w.outsider.get("/api/notifications/count").json() == {"unread": 0}


def test_notifications_for_duplicates_and_columns(w):
    from tests.test_model import publish, csv
    publish(w.pm, w)
    rows = b"id,name,city,amount\n1,Ada,Porto,100\n2,Ben,Lisbon,200\n"
    w.upload(w.emp, name="jan.csv", content=rows)
    fid = w.upload(w.emp2 if False else w.emp, name="feb.csv", content=rows + b"3,Cy,Faro,300\n").json()["id"]
    pm = w.pm.get("/api/notifications").json()["items"]
    kinds = {(n["kind"], n["link"]) for n in pm}
    assert ("duplicate", f"/files/{fid}") in kinds
    assert all(k != "mapping" for k, _ in kinds)                              # columns are matched without asking anyone
    assert "Possible duplicates: feb.csv" in titles(w.emp)                    # the uploader is told too
    assert all(n["kind"] != "mapping" for n in w.emp.get("/api/notifications").json()["items"])
    assert titles(w.emp2) == ["You now have View access to Alpha"]            # a plain member is not bothered


# ---- Google Sheets registers ----

class FakeSheets:
    books = {}

    def __init__(self, sheet_id):
        self.book = self.books.setdefault(sheet_id, {"Sheet1": []})

    def tabs(self):
        return {name: n for n, name in enumerate(self.book)}

    def is_empty(self, tab):
        return not self.book[tab]

    def delete_tab(self, tab_id):
        del self.book[list(self.book)[tab_id]]

    def add_tabs(self, names):
        for n in names:
            self.book[n] = []

    def write(self, tabs):
        self.book.update(tabs)


def test_registers(w, monkeypatch):
    FakeSheets.books = {}
    assert w.mgr.get("/api/admin/registers").status_code == 403
    assert w.admin.put("/api/admin/registers", json={"sheet_url": "https://example.com"}).status_code == 400
    company = w.admin.put("/api/admin/registers", json={"sheet_url": SHEET}).json()
    assert w.admin.put("/api/admin/registers", json={"sheet_url": SHEET, "project_id": w.p1}).status_code == 409
    project = w.admin.put("/api/admin/registers", json={"sheet_url": SHEET2, "project_id": w.p1}).json()
    # without Google set up the sync says so in plain words
    r = w.admin.post(f"/api/admin/registers/{company['id']}/sync")
    assert r.status_code == 409 and "not connected" in r.json()["detail"]
    monkeypatch.setattr(reg, "make_client", FakeSheets)
    w.upload(w.emp, name="=HYPERLINK(1).csv", content=b"a,b\n1,2\n")
    w.upload(w.mgr2, name="beta.docx", project=w.p2)
    assert w.admin.post(f"/api/admin/registers/{company['id']}/sync").json()["pending"] is False
    assert w.admin.post(f"/api/admin/registers/{project['id']}/sync").status_code == 200
    book, pbook = FakeSheets.books["1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"], FakeSheets.books["2AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"]
    assert set(book) == {"About", "Projects", "Access", "Files", "Audit log"}      # the empty starter tab is removed
    assert "Sheet1" not in pbook
    assert [r[0] for r in book["Projects"][1:]] == ["Alpha", "Beta"]
    assert book["Projects"][1][4:8] == ["Pm", "Mgr", 3, 1]
    assert {r[2] for r in book["Files"][1:]} == {"=HYPERLINK(1).csv", "beta.docx"}
    assert ["Alpha", "Emp", "emp@example.com", "Upload", "Pm"] in [r[:5] for r in book["Access"]]
    assert ["Alpha", "Mgr", "mgr@example.com", "Manager (of the group)", "", ""] in book["Access"]
    # the project register holds that project only
    assert [r[0] for r in pbook["Projects"][1:]] == ["Alpha"] and {r[0] for r in pbook["Files"][1:]} == {"Alpha"}
    assert {r[3] for r in pbook["Audit log"][1:]} == {"Alpha"}
    assert all("beta" not in str(cell).lower() for tab in pbook.values() for row in tab for cell in row)
    # a change marks the right registers as out of date, and the background sync writes them again
    w.upload(w.mgr2, name="second.docx", content=docx_bytes("x"), project=w.p2)
    state = w.admin.get("/api/admin/registers").json()
    assert state["company"]["pending"] is True and state["projects"][0]["pending"] is False
    book["Sheet1"] = [["my own notes"]]                                            # a tab with content is never deleted
    reg.sync_pending()
    assert book["Sheet1"] == [["my own notes"]]
    assert "second.docx" in {r[2] for r in book["Files"][1:]}
    assert w.admin.get("/api/admin/registers").json()["company"]["pending"] is False
    assert w.admin.delete(f"/api/admin/registers/{project['id']}").status_code == 200
    assert w.admin.get("/api/admin/registers").json()["projects"] == []


def test_google_refusals_are_explained():
    from app.clientmodel import google_problem

    class R:
        def __init__(self, code, body):
            self.status_code, self._b = code, body

        def json(self):
            return self._b

    disabled = R(403, {"error": {"code": 403, "status": "PERMISSION_DENIED",
                                 "message": "Google Sheets API has not been used in project 518010 before or it is disabled.",
                                 "details": [{"reason": "SERVICE_DISABLED"}]}})
    assert "not switched on" in google_problem(disabled, "bot@x", "an Editor")
    not_shared = R(403, {"error": {"message": "The caller does not have permission", "status": "PERMISSION_DENIED"}})
    msg = google_problem(not_shared, "bot@x", "an Editor")
    assert "shared with bot@x as an Editor" in msg and "caller does not have permission" in msg
    excel = R(400, {"error": {"message": "This operation is not supported for this document"}})
    assert "Excel format" in google_problem(excel, "bot@x", "a Viewer")
    assert google_problem(R(200, {}), "bot@x", "a Viewer") is None
