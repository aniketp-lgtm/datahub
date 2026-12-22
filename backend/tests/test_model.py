import io

from app import clientmodel as cm

HEADER = cm.COLUMNS
MODEL = [HEADER,
         ["contact_id", "Contact ID", "integer", "", "yes", "", 1, "", "yes", "id", ""],
         ["name", "Full name", "text", "", "yes", "", "", "", "", "", ""],
         ["city", "City", "text", "", "", "", "", "", "", "town", ""],
         ["status", "", "choice", "", "", "active, inactive", "", "", "", "", ""],
         ["value", "", "number", "EUR", "", "", 0, 1000, "", "", ""]]


def xlsx(rows, title="Variables"):
    from openpyxl import Workbook
    wb = Workbook()
    wb.active.title = title
    for r in rows:
        wb.active.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def csv(rows):
    return ("\n".join(",".join(str(c) for c in r) for r in rows) + "\n").encode()


def draft(client, w, rows):
    return client.post(f"/api/projects/{w.p1}/model/upload", files={"file": ("model.xlsx", xlsx(rows))})


def publish(client, w, rows=MODEL):
    assert draft(client, w, rows).status_code == 200
    return client.post(f"/api/projects/{w.p1}/model/publish", json={})


def model(client, w):
    return client.get(f"/api/projects/{w.p1}/model").json()


def test_parse_reports_problems_in_plain_words():
    bad = [HEADER, ["a", "", "decimal", "", "", "", "", "", "", "", ""], ["A", "", "text", "", "", "", "", "", "", "", ""],
           ["", "", "text", "", "", "", "", "", "", "", ""], ["c", "", "choice", "", "", "", "", "", "", "", ""],
           ["d", "", "number", "", "", "", 5, 1, "", "", ""], ["e", "", "text", "", "", "", "", "", "", "d", ""]]
    variables, errors = cm.parse_model(bad)
    text = " ".join(errors)
    for expected in ("not known", "already used", "has no name", "needs a list", "min is larger", "also a name"):
        assert expected in text
    assert cm.parse_model([["x", "y"]])[1] and cm.parse_model([])[1]


def test_only_pm_and_above_manage_the_model(w):
    assert draft(w.emp, w, MODEL).status_code == 403
    assert draft(w.outsider, w, MODEL).status_code == 404
    assert draft(w.mgr2, w, MODEL).status_code == 404
    assert w.emp.post(f"/api/projects/{w.p1}/model/publish", json={}).status_code == 403
    assert w.emp.put(f"/api/projects/{w.p1}/model/connection", json={"sheet_url": "x"}).status_code == 403
    assert publish(w.pm, w).json() == {"version_no": 1}
    seen = model(w.emp2, w)                    # members can read the published model, not drafts or history
    assert seen["current"]["version_no"] == 1 and seen["versions"] == [] and seen["service_account_email"] is None


def test_publish_flow_diff_versions_and_restore(w):
    assert w.pm.post(f"/api/projects/{w.p1}/model/publish", json={}).status_code == 409      # nothing checked yet
    broken = [r[:] for r in MODEL]
    broken[1][2] = "decimal"
    assert draft(w.pm, w, broken).json()["errors"] == 1
    assert w.pm.post(f"/api/projects/{w.p1}/model/publish", json={}).status_code == 409      # problems block publishing
    assert publish(w.pm, w).status_code == 200
    assert publish(w.pm, w).status_code == 409                                               # unchanged
    v2 = [r[:] for r in MODEL[:-1]] + [["email", "", "text", "", "", "", "", "", "", "", ""]]
    v2[3][4] = "yes"
    assert draft(w.pm, w, v2).status_code == 200
    changes = model(w.pm, w)["draft"]["changes"]
    assert changes["added"] == ["email"] and changes["removed"] == ["value"]
    assert changes["changed"] == [{"name": "city", "fields": [{"field": "required", "from": False, "to": True}]}]
    assert w.pm.post(f"/api/projects/{w.p1}/model/publish", json={"note": "added email"}).json() == {"version_no": 2}
    assert w.pm.post(f"/api/projects/{w.p1}/model/versions/2/restore").status_code == 409
    assert w.pm.post(f"/api/projects/{w.p1}/model/versions/1/restore").json() == {"version_no": 3}
    m = model(w.pm, w)
    assert [v["version_no"] for v in m["versions"]] == [3, 2, 1]
    assert [v["name"] for v in m["current"]["variables"]][-1] == "value"
    actions = [i["action"] for i in w.admin.get("/api/audit").json()["items"]]
    assert {"Model checked", "Model published", "Model restored"} <= set(actions)


def test_google_sheet_connection(w, monkeypatch):
    assert w.pm.put(f"/api/projects/{w.p1}/model/connection", json={"sheet_url": "https://example.com/x"}).status_code == 400
    assert w.pm.post(f"/api/projects/{w.p1}/model/fetch").status_code == 409                # not connected
    url = "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/edit#gid=0"
    assert w.pm.put(f"/api/projects/{w.p1}/model/connection", json={"sheet_url": url}).status_code == 200
    assert w.pm.post(f"/api/projects/{w.p1}/model/fetch").status_code == 409                # no service account on the site
    asked = []
    monkeypatch.setattr(cm, "fetch_google", lambda sheet_id: asked.append(sheet_id) or [("Variables", MODEL)])
    assert w.pm.post(f"/api/projects/{w.p1}/model/fetch").json() == {"variables": 5, "errors": 0}
    assert asked == ["1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"]
    assert model(w.pm, w)["draft"]["source"].startswith("Google Sheet")


def test_mapping_checks_and_remembered_columns(w):
    publish(w.pm, w)
    data = [["ID", "Full name", "Town", "status", "value", "Notes"],
            [1, "Ada", "Porto", "active", 100, "x"], [2, "", "Lisbon", "paused", 5000, ""], ["three", "Cy", "Faro", "", "n/a", ""]]
    fid = w.upload(w.emp, name="contacts.csv", content=csv(data)).json()["id"]
    m = w.emp.get(f"/api/files/{fid}/mapping").json()
    cols = {c["column"]: (c["variable"], c["how"]) for c in m["sheets"][0]["columns"]}
    assert cols == {"ID": ("contact_id", "alias"), "Full name": ("name", "label"), "Town": ("city", "alias"),
                    "status": ("status", "name"), "value": ("value", "name"), "Notes": ("", "none")}
    assert m["status"] == "needs_review" and m["unmapped"] == 1 and m["can_decide"] is False
    issues = {(i["variable"], i["problem"]): i["count"] for i in m["sheets"][0]["issues"]}
    assert issues == {("contact_id", "not a number"): 1, ("name", "missing"): 1,
                      ("status", "not one of the allowed values"): 1, ("value", "above the maximum (1000)"): 1,
                      ("value", "not a number"): 1}
    # only a project manager or above decides; the decision is remembered for the project
    assert w.emp.put(f"/api/files/{fid}/mapping", json={"columns": {"Notes": None}}).status_code == 403
    assert w.pm.put(f"/api/files/{fid}/mapping", json={"columns": {"Notes": "nope"}}).status_code == 400
    done = w.pm.put(f"/api/files/{fid}/mapping", json={"columns": {"Notes": None}}).json()
    assert done["status"] == "mapped" and done["unmapped"] == 0
    second = w.upload(w.emp, name="more.csv", content=csv([["id", "full name", "NOTES"], [7, "Gil", "hello"], [8, "Hal", ""]])).json()["id"]
    m2 = w.emp.get(f"/api/files/{second}/mapping").json()
    assert m2["status"] == "mapped" and m2["sheets"][0]["columns"][2]["how"] == "remembered"
    listed = {f["name"]: f["status"] for f in model(w.emp, w)["files"]}
    assert listed == {"contacts.csv": "mapped", "more.csv": "mapped"}


def test_existing_files_are_mapped_when_a_model_is_published(w):
    fid = w.upload(w.emp, name="contacts.csv", content=csv([["id", "name", "postcode"], [1, "Ada", "4000"], [2, "Ben", "1000"]])).json()["id"]
    assert w.emp.get(f"/api/files/{fid}/mapping").json() is None          # no model yet
    publish(w.pm, w)
    m = w.emp.get(f"/api/files/{fid}/mapping").json()
    assert m["model_version_no"] == 1 and m["unmapped"] == 1
    # a remembered column in one project means nothing in another
    w.pm.put(f"/api/files/{fid}/mapping", json={"columns": {"postcode": "city"}})
    assert w.mgr2.post(f"/api/projects/{w.p2}/model/upload", files={"file": ("m.xlsx", xlsx(MODEL))}).status_code == 200
    assert w.mgr2.post(f"/api/projects/{w.p2}/model/publish", json={}).status_code == 200
    other = w.upload(w.mgr2, name="c.csv", content=csv([["id", "name", "postcode"], [5, "Eve", "2000"], [6, "Fay", "3000"]]), project=w.p2).json()["id"]
    assert w.mgr2.get(f"/api/files/{other}/mapping").json()["unmapped"] == 1


def test_template_is_a_valid_model(w):
    r = w.emp.get("/api/model-template")
    assert r.status_code == 200
    variables, errors = cm.parse_model(cm.table_from_file("t.xlsx", r.content))
    assert errors == [] and len(variables) == 8


def test_record_search_uses_the_model_and_respects_access(w):
    url = f"/api/projects/{w.p1}/records"
    assert w.emp.post(url, json={}).json() == {"model": None, "project": {"id": str(w.p1), "name": w.emp.post(url, json={}).json()["project"]["name"], "can_manage": False}}
    publish(w.pm, w)
    data = [["ID", "Full name", "Town", "status", "value", "Notes"],
            [1, "Ada", "Porto", "active", 100, "x"], [2, "Ben", "Lisbon", "inactive", 500, ""],
            [3, "Cy", "Faro", "active", 900, ""]]
    w.upload(w.emp, name="contacts.csv", content=csv(data))
    r = w.emp.post(url, json={}).json()
    assert r["total"] == 3 and {f["name"] for f in r["facets"]} == {"contact_id", "name", "city", "status", "value"}
    status = next(f for f in r["facets"] if f["name"] == "status")
    assert status["options"] == [{"value": "active", "count": 2}, {"value": "inactive", "count": 1}]
    assert r["files"]["needs_review"][0]["name"] == "contacts.csv"       # the Notes column is not matched
    pick = lambda **f: w.emp.post(url, json={"filters": f}).json()
    assert pick(status={"any": ["active"]})["total"] == 2
    assert pick(status={"any": ["active"]}, value={"min": 200})["total"] == 1
    assert pick(value={"max": 500})["total"] == 2
    got = pick(status={"any": ["active"]}, city={"contains": "por"})
    assert got["total"] == 1 and got["results"][0]["values"]["name"] == "Ada" and got["results"][0]["row"] == 2
    # the options for a variable still show what is available when another variable is filtered
    assert next(f for f in pick(status={"any": ["inactive"]})["facets"] if f["name"] == "status")["options"][0]["count"] == 2
    assert w.emp.post(url, json={"q": "lisbon"}).json()["total"] == 1
    assert w.outsider.post(url, json={}).status_code == 404


def test_model_is_worked_out_from_any_tabs(w):
    from openpyxl import Workbook
    wb = Workbook()
    a = wb.active
    a.title = "Clients"
    a.append(["Client ID", "Company", "Region", "Revenue", "Signed on", "Active"])
    for i in range(1, 13):
        a.append([i, f"Firm {i}", ["North", "South", "East"][i % 3], i * 1000.5, f"2025-01-{i:02d}", "yes" if i % 2 else "no"])
    b = wb.create_sheet("Notes")
    b.append(["Region", "Comment"])
    for i in range(6):
        b.append(["West" if i else "North", f"note {i} is a long free text {i}"])
    buf = io.BytesIO()
    wb.save(buf)
    r = w.pm.post(f"/api/projects/{w.p1}/model/upload", files={"file": ("any.xlsx", buf.getvalue())})
    assert r.status_code == 200 and r.json()["errors"] == 0
    d = model(w.pm, w)["draft"]
    got = {v["name"]: v for v in d["variables"]}
    assert "worked out" in d["source"] and set(got) == {"Client ID", "Company", "Region", "Revenue", "Signed on", "Active", "Comment"}
    assert got["Client ID"]["type"] == "integer" and got["Client ID"]["key"] is True
    assert got["Revenue"]["type"] == "number" and got["Signed on"]["type"] == "date" and got["Active"]["type"] == "yes/no"
    assert got["Region"]["type"] == "choice" and set(got["Region"]["allowed"]) == {"North", "South", "East", "West"}
    assert got["Company"]["type"] == "text" and "Clients" in got["Region"]["description"] and "Notes" in got["Region"]["description"]
    assert w.pm.post(f"/api/projects/{w.p1}/model/publish", json={}).status_code == 200


def test_a_dictionary_tab_with_other_column_names_is_understood(w):
    rows = [["Field name", "Data type", "Options", "Notes"], ["colour", "Dropdown", "red, blue", "paint"],
            ["weight", "Float", "", ""], ["fragile", "Boolean", "", ""]]
    from openpyxl import Workbook
    wb = Workbook()
    wb.active.title = "Cover"
    wb.active.append(["This is the project", "2025"])
    ws = wb.create_sheet("Data dictionary")
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    assert w.pm.post(f"/api/projects/{w.p1}/model/upload", files={"file": ("d.xlsx", buf.getvalue())}).json()["errors"] == 0
    got = {v["name"]: v["type"] for v in model(w.pm, w)["draft"]["variables"]}
    assert got == {"colour": "choice", "weight": "number", "fragile": "yes/no"}


def test_every_tab_is_read_and_variables_are_ranked(w):
    from openpyxl import Workbook
    wb = Workbook()
    wb.active.title = "Dictionary"
    for r in [["Field", "Type", "Description"], ["Seats", "int", "how many"], ["Full name", "text", "who"]]:
        wb.active.append(r)
    leads = wb.create_sheet("Leads")
    leads.append(["Notes", "Created", "Phone", "Region", "Company", "Job title", "Full name", "Email"])
    for i in range(8):
        leads.append([f"n{i}", "2025-01-01", f"+351 9{i}", "North", f"Co{i}", "CEO", f"P{i}", f"a{i}@x.com"])
    more = wb.create_sheet("More")
    more.append(["Industry", "Company"])
    for i in range(4):
        more.append(["Tech", f"Co{i}"])
    buf = io.BytesIO()
    wb.save(buf)
    assert w.pm.post(f"/api/projects/{w.p1}/model/upload", files={"file": ("any.xlsx", buf.getvalue())}).json()["errors"] == 0
    names = [v["name"] for v in model(w.pm, w)["draft"]["variables"]]
    assert names[:4] == ["Full name", "Company", "Job title", "Email"]       # who someone is comes first
    assert names.index("Phone") < names.index("Seats") < names.index("Notes")  # then reach/place, then the rest, notes last
    assert {"Industry", "Seats", "Phone"} <= set(names)                      # dictionary and every data tab combined
    got = {v["name"]: v for v in model(w.pm, w)["draft"]["variables"]}
    assert got["Phone"]["type"] == "text" and got["Seats"]["type"] == "integer" and got["Full name"]["priority"] == 1


def test_confident_matches_are_automatic_and_doubtful_ones_wait_for_approval(w):
    publish(w.pm, w)
    data = [["id", "Company full name", "City / Town", "state", "worth", "Empty one"],
            [1, "Ada", "Porto", "active", 100, ""], [2, "Ben", "Lisbon", "inactive", 500, ""], [3, "Cy", "Faro", "active", 900, ""]]
    fid = w.upload(w.emp, name="s.csv", content=csv(data)).json()["id"]
    m = w.emp.get(f"/api/files/{fid}/mapping").json()
    cols = {c["column"]: c for c in m["sheets"][0]["columns"]}
    assert cols["City / Town"]["variable"] == "city" and cols["City / Town"]["how"] == "auto"         # applied by itself
    assert cols["state"]["variable"] == "" and cols["state"]["suggested"] == "status"                    # only suggested
    assert cols["Empty one"]["how"] == "empty"                                                          # nothing to match
    assert m["unmapped"] == m["sheets"][0]["columns"].count(cols["Company full name"]) * 0 + sum(
        c["how"] == "none" for c in m["sheets"][0]["columns"]) and m["status"] == "needs_review"
    w.pm.put(f"/api/files/{fid}/mapping", json={"columns": {"state": "status"}})                       # approval
    cols = {c["column"]: c for c in w.emp.get(f"/api/files/{fid}/mapping").json()["sheets"][0]["columns"]}
    assert cols["state"]["variable"] == "status" and cols["state"]["how"] == "remembered"


def test_the_header_row_is_found_below_titles_and_examples():
    from app.rows import parse_sheets
    s = parse_sheets("a.csv", b"BlueDove handover\n\nName,Company,Role\nAda,X,CEO\nBen,Y,CTO\n")[0]
    assert s.headers == ["Name", "Company", "Role"] and len(s.rows) == 2 and s.rows[0][0] == 4
    t = parse_sheets("b.csv", ("Long note about the sources " + "x" * 150 + "\n,Primary Data\n"
                               ',,"e.g. Campus Type, University","e.g. City & State, Bengaluru"\nBU,,Univ,Bengaluru\n').encode())[0]
    assert t.headers[2:] == ["Campus Type", "City & State"] and len(t.rows) == 1 and t.rows[0][1][2] == "Univ"


def test_a_file_checked_by_older_rules_is_checked_again_when_opened(w):
    from app.db import SessionLocal
    from app.models import FileMapping
    publish(w.pm, w)
    fid = w.upload(w.emp, name="s.csv", content=csv([["id", "City / Town"], [1, "Porto"], [2, "Faro"], [3, "Lisbon"]])).json()["id"]
    with SessionLocal() as db:
        m = db.get(FileMapping, fid)
        m.detail = {"sheets": [{"sheet": "Sheet", "rows": 3, "columns": [{"column": "City / Town", "variable": "", "how": "none"}],
                                "issues": [], "missing_required": []}]}   # as an older version left it
        db.commit()
    cols = {c["column"]: c for c in w.emp.get(f"/api/files/{fid}/mapping").json()["sheets"][0]["columns"]}
    assert cols["City / Town"]["variable"] == "city" and cols["City / Town"]["how"] == "auto"


def test_search_uses_automatic_matches_and_waits_for_approval_on_doubtful_ones(w):
    publish(w.pm, w)
    w.upload(w.emp, name="s.csv", content=csv([["id", "Full name", "City / Town", "state", "worth"],
                                                [1, "Ada", "Porto", "active", 100], [2, "Ben", "Lisbon", "inactive", 500],
                                                [3, "Cy", "Faro", "active", 900]]))
    url = f"/api/projects/{w.p1}/records"
    by_city = w.emp.post(url, json={"filters": {"city": {"contains": "por"}}}).json()
    assert by_city["total"] == 1 and by_city["results"][0]["values"]["name"] == "Ada"      # "City / Town" matched itself
    status = lambda: next(f for f in w.emp.post(url, json={}).json()["facets"] if f["name"] == "status")["options"]
    assert [o["count"] for o in status()] == [0, 0]            # "state" is only suggested: not searchable yet
    fid = w.emp.get(f"/api/files?project_id={w.p1}").json()["items"][0]["id"]
    w.pm.put(f"/api/files/{fid}/mapping", json={"columns": {"state": "status"}})
    assert [o["count"] for o in status()] == [2, 1]


def test_a_file_missing_from_storage_is_reported_and_keeps_its_matches(w, monkeypatch):
    from app import records
    publish(w.pm, w)
    fid = w.upload(w.emp, name="s.csv", content=csv([["id", "Full name"], [1, "Ada"], [2, "Ben"], [3, "Cy"]])).json()["id"]
    url = f"/api/projects/{w.p1}/records"
    assert w.emp.post(url, json={}).json()["total"] == 3
    records._cache.clear()

    class Gone:
        def open(self, key):
            raise FileNotFoundError(key)
    monkeypatch.setattr(records, "get_storage", lambda: Gone())
    monkeypatch.setattr(cm, "get_storage", lambda: Gone())
    out = w.emp.post(url, json={}).json()
    assert out["total"] == 0 and [f["name"] for f in out["files"]["unreadable"]] == ["s.csv"] and out["files"]["searched"] == 0
    assert w.emp.get(f"/api/files/{fid}/mapping").json() is not None        # the earlier result is not thrown away
