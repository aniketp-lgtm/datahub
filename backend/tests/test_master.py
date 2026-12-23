import io

from openpyxl import load_workbook

from tests.test_model import _workbook

PEOPLE = [("Asha Rao", "Asha Foods Pvt Ltd", "CEO", "asha@ashafoods.com", "https://www.linkedin.com/in/asha-rao"),
          ("Vikram Shah", "Shah Metals Ltd", "CTO", "vikram@shahmetals.com", "https://www.linkedin.com/in/vikram-shah"),
          ("Meera Iyer", "Iyer Tech Solutions", "Founder", "meera@iyertech.com", "https://www.linkedin.com/in/meera-iyer"),
          ("Rohan Das", "Das Logistics Pvt Ltd", "COO", "rohan@daslogistics.com", "https://www.linkedin.com/in/rohan-das")]


def sheet_a():
    rows = [["S No.", "Prospects", "Company", "Designation", "Email", "LinkedIn"]]
    rows += [[i + 1, n, c, t, e, li] for i, (n, c, t, e, li) in enumerate(PEOPLE)]
    rows.append([5, *PEOPLE[0][:1], PEOPLE[0][1], PEOPLE[0][2], PEOPLE[0][3], PEOPLE[0][4]])      # an exact copy of row 1
    return [("Prospects", rows),
            ("Read me", [["Notes"], ["x" * 200], ["y" * 200], ["z" * 200], ["w" * 200], ["v" * 200]])]


def sheet_b():
    msgs = [["Name", "Company Name", "Message", "Sent on", "Status"],
            ["Asha Rao", "Asha Foods Pvt Ltd", "Hello Asha, we help food companies grow in India and would love a chat.", "2026-01-05", "sent"],
            ["Asha Rao", "Asha Foods Pvt Ltd", "Following up on my note last week about growth plans for your company.", "2026-01-12", "sent"],
            ["Asha Rao", "Asha Foods Pvt Ltd", "Thanks for replying, happy to share the case study we mentioned earlier.", "2026-01-20", "replied"],
            ["Asha Rao", "Asha Foods Pvt Ltd", "Hello Asha, we help food companies grow in India and would love a chat.", "2026-01-05", "sent"],
            ["Vikram Shah", "Shah Metals Ltd", "Hi Vikram, sharing a short note about our metals market scan for you.", "2026-01-07", "sent"],
            ["Neha Jain", "Jain Retail Pvt Ltd", "Hi Neha, can we set up a quick call about retail expansion plans?", "2026-01-09", "sent"]]
    return [("Outreach", msgs)]


def build(w, client=None):
    r = (client or w.pm).post(f"/api/projects/{w.p1}/master/rebuild")
    assert r.status_code == 200, r.text
    return r.json()


def view(w, client=None, **body):
    r = (client or w.pm).post(f"/api/projects/{w.p1}/master/search", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def describe(w, client=None):
    r = (client or w.pm).get(f"/api/projects/{w.p1}/master")
    assert r.status_code == 200, r.text
    d = r.json()
    return d, {c["name"]: c for c in d["columns"]}


def load(w):
    w.upload(w.pm, name="list_a.xlsx", content=_workbook(sheet_a()))
    w.upload(w.pm, name="outreach.xlsx", content=_workbook(sheet_b()))


def test_columns_with_different_names_are_merged_and_repeats_removed(w):
    load(w)
    meta = build(w)
    assert meta["built"] and meta["grain"] == "person"
    d, cols = describe(w)
    for name in ("Name", "Company", "Job title", "Email", "LinkedIn (person)"):
        assert name in cols
    assert "Prospects" not in cols and "S No." not in cols                           # merged under one name; serial left out
    assert cols["Name"]["group"] == "Person" and cols["Company"]["group"] == "Firmographics"
    assert cols["Messages"]["group"] == "Messages"
    r = view(w, limit=100)
    names = [row["cells"][cols["Name"]["i"]] for row in r["rows"]]
    assert sorted(names) == ["Asha Rao", "Meera Iyer", "Neha Jain", "Rohan Das", "Vikram Shah"]     # 4 + Neha from the other file
    assert meta["stats"]["exact_copies_removed"] == 2                                  # the copied people row and the copied message row
    assert d["master"]["stats"]["merged_rows"] >= 1                                    # Asha from both files is one row


def test_messages_are_never_merged_away(w):
    load(w)
    build(w)
    d, cols = describe(w)
    r = view(w, q="asha")
    row = r["rows"][0]
    assert row["cells"][cols["Messages"]["i"]] == "3"                                   # three different messages, the exact copy dropped
    pid = row["cells"][cols["ID"]["i"]]
    got = w.pm.get(f"/api/projects/{w.p1}/master/messages?prospect={pid}").json()
    assert [m["status"] for m in got["messages"]] == ["sent", "sent", "replied"]
    assert got["messages"][0]["date"] == "2026-01-05" and "case study" in got["messages"][2]["message"]
    assert {s[0] for s in got["sources"]} == {"list_a.xlsx", "outreach.xlsx"}
    assert "case study" in row["cells"][cols["Latest message"]["i"]] and row["cells"][cols["Latest status"]["i"]] == "replied"
    assert w.pm.get(f"/api/projects/{w.p1}/master/messages?prospect=P99999").status_code == 404


def test_the_original_spreadsheets_are_not_touched_and_the_master_cannot_be_edited(w):
    load(w)
    files_before = w.pm.get("/api/files").json()
    build(w)
    assert w.pm.get("/api/files").json() == files_before                                # no new file, nothing changed
    for method in ("put", "patch", "delete"):
        assert getattr(w.admin, method)(f"/api/projects/{w.p1}/master").status_code == 405
    assert w.admin.post(f"/api/projects/{w.p1}/master/search", json={}).status_code == 200


def test_permissions_and_masking(w):
    load(w)
    assert w.emp.post(f"/api/projects/{w.p1}/master/rebuild").status_code == 403      # upload rights are not enough: project managers
    build(w)
    assert w.outsider.get(f"/api/projects/{w.p1}/master").status_code == 404
    assert w.outsider.post(f"/api/projects/{w.p1}/master/search", json={}).status_code == 404
    d, cols = describe(w, w.emp2)                                                       # view-only member
    row = view(w, w.emp2, q="vikram")["rows"][0]
    assert row["cells"][cols["Email"]["i"]] == "v•••@shahmetals.com"
    assert view(w, w.emp2, q="vikram@shahmetals.com")["total"] == 0
    full = view(w, w.pm, q="vikram@shahmetals.com")
    assert full["total"] == 1 and full["rows"][0]["cells"][cols["Email"]["i"]] == "vikram@shahmetals.com"
    listing = w.emp2.get("/api/master/projects").json()
    assert [p["name"] for p in listing if p["built"]] == [next(p["name"] for p in listing)]


def test_only_administrators_download_the_master(w):
    load(w)
    build(w)
    assert w.pm.get(f"/api/projects/{w.p1}/master/download").status_code == 403
    r = w.admin.get(f"/api/projects/{w.p1}/master/download")
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Master", "Messages", "Sources", "Column mapping"]
    assert wb["Messages"].max_row == 1 + 5                                              # header + 5 distinct messages
    assert any(row[3].value == "Name" for row in wb["Column mapping"].iter_rows(min_row=2) if row[2].value == "Prospects")


def test_it_follows_the_spreadsheets_and_erasure_removes_people_from_it(w):
    a = w.upload(w.pm, name="list_a.xlsx", content=_workbook(sheet_a())).json()["id"]
    build(w)
    assert describe(w)[0]["total"] == 4 and describe(w)[0]["master"]["stale"] is False
    w.upload(w.pm, name="outreach.xlsx", content=_workbook(sheet_b()))
    assert describe(w)[0]["master"]["stale"] is True                                    # a new file: it will be rebuilt
    build(w)
    assert describe(w)[0]["total"] == 5
    assert w.pm.delete(f"/api/files/{a}").status_code == 200
    build(w)
    d, cols = describe(w)
    names = {row["cells"][cols["Name"]["i"]] for row in view(w, limit=100)["rows"]}
    assert names == {"Asha Rao", "Vikram Shah", "Neha Jain"}                           # only the people of the file still there


def test_a_project_of_companies_is_one_row_per_company(w):
    rows = [["Institution / Campus Name", "LinkedIn Page URL", "HQ / Location", "Students Strength", "Campus Type"]]
    rows += [[f"Campus {i}", f"https://www.linkedin.com/school/campus-{i}", ["Pune", "Goa", "Delhi"][i % 3], 1000 + i, ["Private", "Public"][i % 2]]
             for i in range(6)]
    rows.append(["Campus 1", "https://www.linkedin.com/school/campus-1", "Goa", 1001, "Public"])       # the same campus again
    w.upload(w.pm, name="campuses.xlsx", content=_workbook([("Primary", rows)]))
    other = [["Account", "Reason"]] + [[f"Campus {i}", f"expanding hostel block {i} next year"] for i in range(3)]
    w.upload(w.pm, name="signals.xlsx", content=_workbook([("Signals", other)]))
    meta = build(w)
    assert meta["grain"] == "company" and meta["stats"]["prospects"] == 6
    d, cols = describe(w)
    assert "Name" not in cols and cols["Company"]["group"] == "Firmographics" and "LinkedIn (company)" in cols
    assert cols["Reason"]["group"] == "Other"                                           # kept under its own name


def test_a_project_without_spreadsheets_has_no_master(w):
    assert w.pm.post(f"/api/projects/{w.p1}/master/rebuild").status_code == 409
    d, _ = describe(w)
    assert d["master"]["built"] is False and d["columns"] == []
    assert w.pm.get("/api/master/projects").json() == []


def test_columns_are_matched_by_meaning():
    from app.master import detect
    assert detect("Prospects", ["Asha Rao", "Vikram Shah", "Meera Iyer"]) == "name"
    assert detect("Contact person", ["Asha Rao", "Vikram Shah", "Meera Iyer"]) == "name"
    assert detect("Name", ["Asha Foods Pvt Ltd", "Shah Metals Ltd", "Iyer Tech Solutions"]) == "company"
    assert detect("Institution / Campus Name", ["Campus 1", "Campus 2"]) == "company"
    assert detect("Campus Type", ["Private", "Public"]) == "industry"
    assert detect("HQ / Location", ["Pune", "Goa"]) == "location"
    assert detect("Est. Revenue (₹ Cr) (India)", ["120", "85"]) == "revenue"
    assert detect("Associated members (LinkedIn)", ["12", "40"]) == "size"
    assert detect("Anything", ["https://www.linkedin.com/company/x", "https://www.linkedin.com/company/y"]) == "company_li"
    assert detect("Anything", ["https://www.linkedin.com/in/x", "https://www.linkedin.com/in/y"]) == "person_li"
    assert detect("Reply status", ["sent", "replied"]) == "status"
    assert detect("Notes to self", ["hello there"]) is None


def test_the_most_complete_rows_come_first(w):
    rows = [["Name", "Company", "Job title", "Email"],
            ["", "", "", "zed@example.com"], ["Amy One", "Amy Co Pvt Ltd", "", ""],
            ["Bob Full", "Bob Co Pvt Ltd", "CEO", "bob@example.com"], ["Cat Two", "Cat Co Pvt Ltd", "CTO", ""]]
    w.upload(w.pm, name="mixed.xlsx", content=_workbook([("List", rows)]))
    build(w)
    d, cols = describe(w)
    r = view(w, limit=100)["rows"]
    assert [x["cells"][cols["Name"]["i"]] for x in r] == ["Bob Full", "Cat Two", "Amy One", ""]
    assert [x["cells"][cols["Completeness %"]["i"]] for x in r] == ["100", "75", "50", "25"]
