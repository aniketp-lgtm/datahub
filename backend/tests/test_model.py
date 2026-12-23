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
                    "status": ("status", "name"), "value": ("value", "name"), "Notes": ("", "extra")}
    assert m["status"] == "mapped" and m["unmapped"] == 0 and m["can_decide"] is False   # nothing waits for a person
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
    assert m["model_version_no"] == 1 and m["unmapped"] == 0
    assert {c["column"]: c["how"] for c in m["sheets"][0]["columns"]}["postcode"] == "extra"
    # a remembered column in one project means nothing in another
    w.pm.put(f"/api/files/{fid}/mapping", json={"columns": {"postcode": "city"}})
    assert w.mgr2.post(f"/api/projects/{w.p2}/model/upload", files={"file": ("m.xlsx", xlsx(MODEL))}).status_code == 200
    assert w.mgr2.post(f"/api/projects/{w.p2}/model/publish", json={}).status_code == 200
    other = w.upload(w.mgr2, name="c.csv", content=csv([["id", "name", "postcode"], [5, "Eve", "2000"], [6, "Fay", "3000"]]), project=w.p2).json()["id"]
    assert {c["column"]: c["how"] for c in w.mgr2.get(f"/api/files/{other}/mapping").json()["sheets"][0]["columns"]}["postcode"] == "extra"


def test_template_is_a_valid_model(w):
    r = w.emp.get("/api/model-template")
    assert r.status_code == 200
    variables, errors = cm.parse_model(cm.table_from_file("t.xlsx", r.content))
    assert errors == [] and len(variables) == 8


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


def test_every_column_is_matched_automatically_without_approval(w):
    publish(w.pm, w)
    data = [["id", "Company full name", "City / Town", "state", "worth", "Empty one", "Zzz"],
            [1, "Ada", "Porto", "active", 100, "", "q"], [2, "Ben", "Lisbon", "inactive", 500, "", "r"], [3, "Cy", "Faro", "active", 900, "", "s"]]
    fid = w.upload(w.emp, name="s.csv", content=csv(data)).json()["id"]
    m = w.emp.get(f"/api/files/{fid}/mapping").json()
    cols = {c["column"]: c for c in m["sheets"][0]["columns"]}
    assert cols["City / Town"]["variable"] == "city" and cols["City / Town"]["how"] == "auto"
    assert cols["state"]["variable"] == "status" and cols["state"]["how"] == "auto"            # by its values: still no approval
    assert cols["Empty one"]["how"] == "empty" and cols["Zzz"]["how"] == "extra"                 # nothing to match / not in the model
    assert m["status"] == "mapped" and m["unmapped"] == 0
    # a person may still override, and the choice is remembered
    w.pm.put(f"/api/files/{fid}/mapping", json={"columns": {"Zzz": "value"}})
    cols = {c["column"]: c for c in w.emp.get(f"/api/files/{fid}/mapping").json()["sheets"][0]["columns"]}
    assert cols["Zzz"]["variable"] == "value" and cols["Zzz"]["how"] == "remembered"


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


def test_a_file_missing_from_storage_keeps_its_matches(w, monkeypatch):
    publish(w.pm, w)
    fid = w.upload(w.emp, name="s.csv", content=csv([["id", "Full name"], [1, "Ada"], [2, "Ben"], [3, "Cy"]])).json()["id"]
    assert w.emp.get(f"/api/files/{fid}/mapping").json() is not None

    class Gone:
        def open(self, key):
            raise FileNotFoundError(key)
    monkeypatch.setattr(cm, "get_storage", lambda: Gone())
    from app.db import SessionLocal
    from app.models import File
    with SessionLocal() as db:
        cm.map_file(db, db.get(File, fid))                    # cannot read the file: nothing is thrown away
        db.commit()
    assert w.emp.get(f"/api/files/{fid}/mapping").json() is not None


def test_a_row_of_field_name_and_examples_names_the_columns():
    from app.rows import parse_sheets
    data = ('"Core intent, Expansion + Governance https://x.com/a","Institution / Campus Name, Bengaluru City University (BCU)",'
            '"Campus Type, University, Medical College"\nCore A,BCU,University\nCore B,XY,Medical College\n').encode()
    s = parse_sheets("o.csv", data)[0]
    assert s.headers == ["Core intent", "Institution / Campus Name", "Campus Type"] and [r[1][1] for r in s.rows] == ["BCU", "XY"]


def _workbook(tabs):
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in tabs:
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _real_like():
    firms = [f"Firm {i}" for i in range(1, 11)]
    return [
        ("Index", [["Tab", "What it is"]] + [[t, "see this tab"] for t in ["Index", "Model Build", "Outreach", "Meetings"]]),
        ("Model Build Logic", [["Logic"], ["x" * 200], ["y" * 200], ["z" * 200], ["w" * 200], ["v" * 200]]),
        ("Model Build", [[None, None, "Primary", None, None, "Secondary", None],
                         ["Company Name", "Linkedin Url", "Industry", "City", "Revenue", "Expansion Signals", "Intent score"]]
         + [[f, f"https://linkedin.com/company/{f.replace(' ', '-').lower()}", ["IT", "Food"][i % 2], "Pune", i * 10, f"signal {i}", i]
            for i, f in enumerate(firms)]),
        ("Outreach", [["Company Name", "Contacted on", "Owner", "Status"]]
         + [[f, f"2026-01-{i + 1:02d}", "Asha", ["sent", "replied"][i % 2]] for i, f in enumerate(firms[:8])]),
        ("Meetings", [["Account", "Meeting date", "Outcome"]] + [[f, f"2026-02-{i + 1:02d}", "good"] for i, f in enumerate(firms[:5])]),
    ]


def test_tabs_are_told_apart_by_their_content(w):
    r = w.pm.post(f"/api/projects/{w.p1}/model/upload", files={"file": ("m.xlsx", _workbook(_real_like()))})
    assert r.status_code == 200 and r.json()["errors"] == 0
    d = model(w.pm, w)["draft"]
    roles = {x["tab"]: x["role"] for x in d["report"]}
    assert roles == {"Index": "reference", "Model Build Logic": "reference", "Model Build": "master",
                     "Outreach": "activity", "Meetings": "activity"}
    got = {v["name"]: v for v in d["variables"]}
    assert {"Company Name", "Industry", "Intent score", "Contacted on", "Owner", "Status", "Meeting date"} <= set(got)
    assert "Logic" not in got and "What it is" not in got                      # reference tabs add nothing
    assert got["Owner"]["role"] == "activity" and got["Industry"]["role"] == "model"
    names = [v["name"] for v in d["variables"]]
    assert max(names.index(n) for n in ("Company Name", "Industry", "Revenue")) < min(names.index(n) for n in ("Contacted on", "Owner", "Status"))
    assert "Account" not in got and "Account" in got["Company Name"]["aliases"]   # same companies, named differently


def test_a_band_above_the_header_becomes_the_group():
    from app import rows as rowlib
    data = _workbook(_real_like())
    s = {x.name: x for x in rowlib.parse_sheets("m.xlsx", data)}["Model Build"]
    assert s.headers[0] == "Company Name"
    assert s.groups[2:5] == ["Primary"] * 3 and s.groups[5:] == ["Secondary"] * 2 and s.groups[0] == ""
    d = {v["name"]: v for v in cm.build_model(cm.tabs_from_file("m.xlsx", data))[0]}
    assert d["Industry"]["group"] == "Primary" and d["Intent score"]["group"] == "Secondary"


def test_the_same_name_with_different_kinds_of_values_is_two_variables():
    a = [["Company", "Revenue"]] + [[f"Co{i}", i * 100] for i in range(6)]
    b = [["Company", "Revenue"]] + [[f"Co{i}", "high" if i % 2 else "low"] for i in range(6)]
    variables, _, _, report = cm.build_model(cm.tabs_from_file("m.xlsx", _workbook([("One", a), ("Two", b)])))
    got = {v["name"]: v["type"] for v in variables}
    assert got["Revenue"] == "integer" and got["Revenue (Two)"] == "choice"
    assert any(x["role"] == "split" for x in report)
    same = [["Company", "Revenue"]] + [[f"Co{i}", i * 7] for i in range(6)]
    names = [v["name"] for v in cm.build_model(cm.tabs_from_file("m.xlsx", _workbook([("One", a), ("Two", same)])))[0]]
    assert names.count("Revenue") == 1 and not any("(" in n for n in names)


def test_a_workbook_with_only_small_or_unusual_tabs_is_still_read():
    tiny = [["Name", "City"], ["Ada", "Porto"], ["Ben", "Faro"]]       # fewer than 3 rows
    variables, errors, _, report = cm.build_model(cm.tabs_from_file("m.xlsx", _workbook([("Only", tiny)])))
    assert {v["name"] for v in variables} == {"Name", "City"} and not errors
    assert report[0]["role"] in ("master", "records")
