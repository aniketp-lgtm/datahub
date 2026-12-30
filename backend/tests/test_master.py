import uuid
import io

from openpyxl import load_workbook

from tests.helpers import _workbook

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
    assert wb.sheetnames == ["Master", "Companies", "Messages", "Sources", "Column mapping"]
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


ODD = [["Lead", "Org", "Email", "Notes"],
       ["Asha Rao", "Asha Foods Pvt Ltd", "asha@example.com", "met at expo"],
       ["Vikram Shah", "Shah Metals Ltd", "vikram@example.com", "call back"],
       ["Meera Iyer", "Iyer Tech Solutions", "meera@example.com", "warm"],
       ["", "", "", "orphan note one"], ["", "", "", "orphan note two"]]


def choose(w, column, field, client=None):
    return (client or w.pm).put(f"/api/projects/{w.p1}/master/columns", json={"column": column, "field": field})


def test_a_wrong_match_can_be_fixed_and_the_choice_is_remembered(w):
    w.upload(w.pm, name="odd.xlsx", content=_workbook([("List", ODD)]))
    meta = build(w)
    d, cols = describe(w)
    assert "Lead" in cols and "Org" not in cols or "Company" in cols                       # whatever it guessed, check the picker
    r = choose(w, "Lead", "name")
    assert r.status_code == 200, r.text
    d, cols = describe(w)
    assert "Name" in cols and "Lead" not in cols
    names = [x["cells"][cols["Name"]["i"]] for x in view(w, limit=100)["rows"]]
    assert sorted(names) == ["Asha Rao", "Meera Iyer", "Vikram Shah"]
    row = next(x for x in d["master"]["mapping"] if x["column"] == "Lead")
    assert row["field"] == "Name" and row["choice"] == "name" and row["note"] == "chosen by a person"
    # the choice survives a rebuild and a new file with the same header
    w.upload(w.pm, name="odd2.xlsx", content=_workbook([("List", ODD[:2] + [["Neha Jain", "Jain Retail Pvt Ltd", "neha@example.com", "x"]])]))
    build(w)
    d, cols = describe(w)
    assert d["total"] == 4 and "Lead" not in cols
    # back to automatic
    choose(w, "Lead", None)
    assert next(x for x in describe(w)[0]["master"]["mapping"] if x["column"] == "Lead")["choice"] == ""


def test_columns_can_be_kept_under_their_own_name_or_left_out(w):
    w.upload(w.pm, name="odd.xlsx", content=_workbook([("List", ODD)]))
    build(w)
    choose(w, "Lead", "name")
    choose(w, "Notes", "skip")
    d, cols = describe(w)
    assert "Notes" not in cols
    choose(w, "Notes", "other")
    d, cols = describe(w)
    assert cols["Notes"]["group"] == "Other"
    choose(w, "Org", "other")
    assert "Company" not in describe(w)[1] and "Org" in describe(w)[1]


def test_only_project_managers_choose_and_only_real_fields(w):
    w.upload(w.pm, name="odd.xlsx", content=_workbook([("List", ODD)]))
    build(w)
    assert choose(w, "Lead", "name", w.emp).status_code == 403
    assert choose(w, "Lead", "name", w.outsider).status_code == 404
    assert choose(w, "Lead", "bank account").status_code == 400
    assert choose(w, "  ", "name").status_code == 400


def test_unsure_columns_and_left_out_rows_are_listed(w):
    rows = [["Prospects", "Company", "Batch ref", "Email"]]
    rows += [[f"Org {i}", f"Firm {i} Pvt Ltd", f"R-{i}", f"p{i}@example.com"] for i in range(5)]   # "Prospects" holds companies
    rows += [["", "", "R-9", ""], ["", "", "R-10", ""]]
    w.upload(w.pm, name="u.xlsx", content=_workbook([("List", rows)]))
    meta = build(w)
    review = {x["column"]: x for x in describe(w)[0]["master"]["review"]}
    assert "do not look like people" in review["Prospects"]["why"] and review["Prospects"]["samples"][0] == "Org 0"
    assert "matches no standard field" in review["Batch ref"]["why"]
    assert "Email" not in review
    left = describe(w)[0]["master"]["left_out"]
    assert len(left) == 2 and left[0]["seen"] == ["R-9"]
    choose(w, "Prospects", "company")                                                   # after a person decides, it is not flagged again
    assert "Prospects" not in {x["column"] for x in describe(w)[0]["master"]["review"]}


def test_first_and_last_name_columns_make_one_name(w):
    rows = [["First name", "Last name", "Company", "Email"],
            ["Asha", "Rao", "Asha Foods Pvt Ltd", "asha@example.com"], ["Vikram", "Shah", "Shah Metals Ltd", "vikram@example.com"],
            ["Meera", "Iyer", "Iyer Tech Solutions", "meera@example.com"]]
    w.upload(w.pm, name="split.xlsx", content=_workbook([("List", rows)]))
    build(w)
    d, cols = describe(w)
    assert "Name" in cols and "Company" in cols and "First name" not in cols
    assert sorted(x["cells"][cols["Name"]["i"]] for x in view(w, limit=100)["rows"]) == ["Asha Rao", "Meera Iyer", "Vikram Shah"]
    assert d["master"]["review"] == []


SEQ_HEAD = ["Institution / Campus Name", "LinkedIn Page URL", "Name", "Designation", "Prospect LinkedIn Profile",
            "1st-level message", "Sent Date", "Response", "2nd-level message", "Sent Date", "Response", "3rd level message", "Sent Date", "Response"]


def seq_book():
    li = "https://www.linkedin.com/in/"
    outreach = [SEQ_HEAD,
                ["Asha University", "linkedin.com/school/asha", "Asha Rao", "Registrar", li + "asha-rao",
                 "Hi Asha, great to connect with you here.", "22/01", "N/A", "Following up on my earlier note, Asha.", "29/01", "Thanks, tell me more", "-", "-", "-"],
                ["Asha University", "linkedin.com/school/asha", "Vikram Shah", "DirectorN/A Administration", li + "vikram-shah",
                 "Hi Vikram, great to connect with you here.", "23/01", "-", "-", "-", "-", "-", "-", "-"],
                ["Asha University", "linkedin.com/school/asha", "Meera Iyer", "Dean", li + "meera-iyer",
                 "Hi Meera, great to connect with you here.", "24/01", "-", "-", "-", "-", "-", "-", "-"]]
    companies = [["Institution / Campus Name", "Campus Type", "City & State", "LinkedIn Page URL"],
                 ["Asha University", "University", "Pune", "linkedin.com/school/asha"],
                 ["Lonely College", "College", "Goa", "linkedin.com/school/lonely"],
                 ["Third College", "College", "Delhi", "LinkedIn"]]
    return _workbook([("Outreach", outreach), ("Accounts", companies)])


def test_a_sequence_of_messages_becomes_a_timeline_with_replies(w):
    w.upload(w.pm, name="seq.xlsx", content=seq_book())
    meta = build(w)
    d, cols = describe(w)
    assert d["master"]["stats"]["messages"] == 4                                       # 2 steps for Asha, 1 each for Vikram and Meera; "-" is nothing
    row = view(w, q="asha rao")["rows"][0]
    assert row["cells"][cols["Messages"]["i"]] == "2" and row["cells"][cols["Replies"]["i"]] == "1"
    pid = row["cells"][cols["ID"]["i"]]
    got = w.pm.get(f"/api/projects/{w.p1}/master/messages?prospect={pid}").json()["messages"]
    assert [m["stage"] for m in got] == ["1st-level message", "2nd-level message"]
    assert got[0]["status"] == "sent" and got[0]["reply"] == "" and got[0]["date"] == "22/01"   # "N/A" is not a reply
    assert got[1]["status"] == "replied" and got[1]["reply"] == "Thanks, tell me more"
    mapping = [x for x in d["master"]["mapping"] if x["tab"] == "Outreach"]
    assert all(x["field"] == "Message sequence" for x in mapping if x["column"].startswith(("1st", "2nd", "3rd", "Response", "Sent")))


def test_company_details_are_added_to_its_people_and_unreached_companies_stay_listed(w):
    w.upload(w.pm, name="seq.xlsx", content=seq_book())
    build(w)
    d, cols = describe(w)
    rows = view(w, limit=100)["rows"]
    by = {r["cells"][cols["Name"]["i"]]: r for r in rows}
    assert by["Asha Rao"]["cells"][cols["Location"]["i"]] == "Pune"                     # from the company list, not the outreach tab
    assert by["Vikram Shah"]["cells"][cols["Industry / type"]["i"]] == "University"
    firms = [r["cells"][cols["Company"]["i"]] for r in rows if not r["cells"][cols["Name"]["i"]]]
    assert sorted(firms) == ["Lonely College", "Third College"]                         # nobody to reach there yet
    assert d["master"]["stats"]["company_rows_attached"] == 1


def test_placeholders_are_empty_and_glued_na_is_repaired(w):
    w.upload(w.pm, name="seq.xlsx", content=seq_book())
    build(w)
    d, cols = describe(w)
    row = view(w, q="vikram")["rows"][0]
    assert row["cells"][cols["Job title"]["i"]] == "Director- Administration"           # not "DirectorN/A Administration"
    assert "LinkedIn" not in {c for c in row["cells"]}                                  # the word is not a link


def test_a_header_with_repeated_labels_is_still_a_header():
    from app.rows import parse_sheets
    s = parse_sheets("a.xlsx", seq_book())[0]
    assert s.headers[0] == "Institution / Campus Name" and s.headers[6] == "Sent Date" and s.headers[9] == "Sent Date (2)"
    assert len(s.rows) == 3


def test_a_contact_column_gives_email_and_phone(w):
    rows = [["Prospect Name", "Company", "Contact Info"],
            ["Asha Rao", "Asha Foods Pvt Ltd", "9535533366.0"],
            ["Vikram Shah", "Shah Metals Ltd", "918022961461\n+918023219295"],
            ["Meera Iyer", "Iyer Tech Solutions", "meera@example.com / +91 98765 43210"]]
    w.upload(w.pm, name="c.xlsx", content=_workbook([("List", rows)]))
    build(w)
    d, cols = describe(w)
    by = {r["cells"][cols["Name"]["i"]]: r["cells"] for r in view(w, limit=100)["rows"]}
    assert by["Asha Rao"][cols["Phone"]["i"]] == "9535533366"
    assert by["Vikram Shah"][cols["Phone"]["i"]].count(";") == 1
    assert by["Meera Iyer"][cols["Email"]["i"]] == "meera@example.com" and by["Meera Iyer"][cols["Phone"]["i"]] == "+919876543210"


def test_a_shared_switchboard_number_does_not_merge_different_people(w):
    rows = [["Prospect Name", "Company", "Phone"],
            ["Asha Rao", "Asha Foods Pvt Ltd", "+918022961315"], ["Vikram Shah", "Shah Metals Ltd", "+918022961315"],
            ["Asha Rao", "Asha Foods Pvt Ltd", "+918022961315"], ["Dr. Asha Rao", "Asha Foods Private Limited", "+918022961315"]]
    w.upload(w.pm, name="p.xlsx", content=_workbook([("List", rows)]))
    meta = build(w)
    d, cols = describe(w)
    names = sorted(r["cells"][cols["Name"]["i"]] for r in view(w, limit=100)["rows"])
    assert "Vikram Shah" in names and sum(n.endswith("Asha Rao") for n in names) <= 2
    assert d["master"]["stats"]["kept_apart"] >= 1


def test_a_link_label_is_replaced_by_the_address_behind_it():
    from openpyxl import Workbook
    from app.rows import parse_sheets
    wb = Workbook()
    ws = wb.active
    ws.append(["Company", "LinkedIn Page URL"])
    for i in range(3):
        ws.append([f"Firm {i}", "LinkedIn"])
        ws.cell(row=ws.max_row, column=2).hyperlink = f"https://www.linkedin.com/company/firm-{i}"
    buf = io.BytesIO()
    wb.save(buf)
    assert [r[1] for _, r in parse_sheets("l.xlsx", buf.getvalue())[0].rows] == [f"https://www.linkedin.com/company/firm-{i}" for i in range(3)]


def companies_of(w, client=None):
    r = (client or w.pm).get(f"/api/projects/{w.p1}/master?view=companies")
    assert r.status_code == 200, r.text
    d = r.json()
    return d, {c["name"]: c for c in d["columns"]}


def test_the_companies_view_shows_how_far_the_outreach_got(w):
    w.upload(w.pm, name="seq.xlsx", content=seq_book())
    build(w)
    d, cols = companies_of(w)
    assert d["view"] == "companies" and d["total"] == 3
    r = w.pm.post(f"/api/projects/{w.p1}/master/search?view=companies", json={"limit": 100}).json()["rows"]
    by = {x["cells"][cols["Company"]["i"]]: x["cells"] for x in r}
    asha = by["Asha University"]
    assert asha[cols["Contacts"]["i"]] == "3" and asha[cols["Contacted"]["i"]] == "3" and asha[cols["Replied"]["i"]] == "1"
    assert asha[cols["Engagement"]["i"]] == "Replied" and asha[cols["Messages"]["i"]] == "4"
    assert by["Lonely College"][cols["Engagement"]["i"]] == "No contacts yet" and by["Lonely College"][cols["Contacts"]["i"]] == "0"
    assert "Asha Rao" in asha[cols["People"]["i"]]
    assert [x["cells"][cols["Engagement"]["i"]] for x in r][0] == "Replied"              # the ones that replied come first
    who = w.pm.get(f"/api/projects/{w.p1}/master/people?company={asha[0]}").json()["people"]
    assert sorted(p["name"] for p in who) == ["Asha Rao", "Meera Iyer", "Vikram Shah"]
    assert w.pm.get(f"/api/projects/{w.p1}/master/people?company=C99999").status_code == 404
    assert w.outsider.get(f"/api/projects/{w.p1}/master/people?company={asha[0]}").status_code == 404


def test_the_companies_view_is_one_row_per_company_even_with_two_spellings(w):
    rows = [["Prospect Name", "Company", "LinkedIn Page URL", "Email"],
            ["Asha Rao", "Asha Foods Pvt Ltd", "https://www.linkedin.com/company/asha-foods", "asha@example.com"],
            ["Vikram Shah", "Asha Foods Pvt Ltd (AFPL)", "https://www.linkedin.com/company/asha-foods/", "vikram@example.com"],
            ["Meera Iyer", "Asha Foods Pvt Ltd", "", "meera@example.com"],
            ["Rohan Das", "Das Logistics", "", "rohan@example.com"]]
    w.upload(w.pm, name="a.xlsx", content=_workbook([("List", rows)]))
    build(w)
    d, cols = companies_of(w)
    assert d["total"] == 2
    r = w.pm.post(f"/api/projects/{w.p1}/master/search?view=companies", json={"q": "asha foods"}).json()["rows"]
    assert r[0]["cells"][cols["Contacts"]["i"]] == "3"


def test_firmographics_and_messages_views(w):
    w.upload(w.pm, name="a.xlsx", content=_workbook(sheet_b()))
    meta = build(w)
    base = f"/api/projects/{w.p1}/master"
    for view, total in (("firmographics", meta["companies"]), ("messages", meta["messages"])):
        d = w.pm.get(f"{base}?view={view}").json()
        assert d["view"] == view and d["total"] == total
        r = w.pm.post(f"{base}/search?view={view}", json={}).json()
        assert r["total"] == total
    d = w.pm.get(f"{base}?view=messages").json()
    cols = {c["name"]: c["i"] for c in d["columns"]}
    assert {"Person", "Company", "Date", "Status", "Message"} <= set(cols) and "Stage" not in cols   # an empty column is not shown
    got = w.pm.post(f"{base}/search?view=messages",
                    json={"filters": [{"col": cols["Person"], "op": "in", "values": ["Asha Rao"]}]}).json()
    assert got["total"] == 3
    pid = got["rows"][0]["cells"][cols["ID"]]                                          # a row leads to the whole conversation
    assert len(w.pm.get(f"{base}/messages?prospect={pid}").json()["messages"]) == 3
    assert "Company" in [c["name"] for c in w.pm.get(f"{base}?view=firmographics").json()["columns"]]
    assert w.pm.put(f"/api/views?projects={w.p1}", json={"scope": "firmographics", "name": "x", "state": {}}).status_code == 200


def test_contact_details_written_inside_other_text_stay_hidden(w):
    """View-only people must not get a full address or number out of a message, note, sample or filter."""
    rows = [["Name", "Company Name", "Message", "Sent on", "Status", "Notes"],
            ["Asha Rao", "Asha Foods Pvt Ltd", "Write to secret.person@hidden.example or call +91 98765 43210 about growth.",
             "2026-01-05", "sent", "other mail asha.home@private.example, mob 9123456780"]]
    w.upload(w.pm, name="list_a.xlsx", content=_workbook(sheet_a()))
    w.upload(w.pm, name="outreach.xlsx", content=_workbook([("Outreach", rows)]))
    build(w)
    secrets = ["secret.person@", "asha.home@", "98765 43210", "9123456780", "asha@ashafoods.com", "vikram@shahmetals.com"]
    base = f"/api/projects/{w.p1}/master"
    d, cols = describe(w, w.emp2)
    found = view(w, w.emp2, q="asha")
    person = found["rows"][0]["cells"][0]
    seen = [d, found, w.emp2.get(f"{base}/messages", params={"prospect": person}).json()]
    for name in ("companies", "messages"):
        seen.append(w.emp2.get(base, params={"view": name}).json())
        seen.append(w.emp2.post(f"{base}/search", params={"view": name}, json={}).json())
    for c in cols.values():
        seen.append(w.emp2.post(f"{base}/values", json={"col": c["i"]}).json())
    seen.append(w.emp2.post(f"{base}/select", json={"cols": [c["i"] for c in cols.values()], "copy_text": True}).json())
    text = str(seen)
    assert not [s for s in secrets if s in text]
    assert "s•••@hidden.example" in text and "2026-01-05" in text and "linkedin.com/in/asha-rao" in text
    for q in ("secret.person@hidden.example", "asha.home@private.example", "9123456780"):
        assert view(w, w.emp2, q=q)["total"] == 0
        assert view(w, q=q)["total"] == 1                  # someone who may see details still finds them
    full = str(w.pm.get(f"{base}/messages", params={"prospect": person}).json())
    assert "secret.person@hidden.example" in full and "98765 43210" in full
    records = f"/api/projects/{w.p1}/records"               # the project search page shares the code
    f = w.emp2.get(records).json()
    page = w.emp2.post(f"{records}/search", json={"file_id": f["file"]["id"]}).json()
    assert not [s for s in secrets if s in str([f, page])]


def test_hiding_contacts_leaves_other_numbers_alone():
    from app.contacts import hide_contacts
    for kept in ("2026-01-05 to 2026-01-12", "05/01/2026", "Revenue 45,00,000", "P00001", "since 2019",
                 "https://www.linkedin.com/in/asha-9876543210"):
        assert hide_contacts(kept) == kept
    for hidden in ("9876543210", "+91-98765-43210", "(080) 2345 6789", "9876543210 9123456780", "https://wa.me/919876543210",
                   "Mob9876543210", "a.b@c.example"):
        assert hide_contacts(hidden) != hidden and "•" in hide_contacts(hidden)


def _names(w, client=None, **body):
    d, cols = describe(w, client)
    return sorted(r["cells"][cols["Name"]["i"]] for r in view(w, client, **body)["rows"]), cols


def test_search_words_phrases_columns_and_leaving_out(w):
    load(w)
    build(w)
    everyone = ["Asha Rao", "Meera Iyer", "Neha Jain", "Rohan Das", "Vikram Shah"]
    assert _names(w)[0] == everyone
    assert _names(w, q="asha foods")[0] == ["Asha Rao"]
    assert _names(w, q="asha vikram", match="any")[0] == ["Asha Rao", "Vikram Shah"]
    assert _names(w, q="Shah Metals", match="phrase")[0] == ["Vikram Shah"]
    assert _names(w, q='"metals shah"')[0] == []
    assert _names(w, q="pvt -asha")[0] == ["Neha Jain", "Rohan Das"]
    assert _names(w, q="pvt", exclude="asha rohan")[0] == ["Neha Jain"]
    assert _names(w, q='company:"shah metals"')[0] == ["Vikram Shah"]
    assert _names(w, q="title:founder")[0] == ["Meera Iyer"]
    assert _names(w, q="company:cto")[0] == []                                 # only that column is looked in
    names, cols = _names(w, q="founder")
    assert names == ["Meera Iyer"]
    assert _names(w, q="founder", in_cols=[cols["Name"]["i"]])[0] == []
    assert _names(w, q="https://www.linkedin.com/in/asha-rao")[0] == ["Asha Rao"]   # not read as a column


def test_search_looks_inside_messages_and_stays_discreet(w):
    rows = [["Name", "Company Name", "Message", "Sent on", "Status"],
            ["Asha Rao", "Asha Foods Pvt Ltd", "The zeppelin study is ready, write to hidden.one@secret.example today.", "2026-01-05", "sent"],
            ["Asha Rao", "Asha Foods Pvt Ltd", "A later note about your growth plans this year.", "2026-01-12", "sent"]]
    w.upload(w.pm, name="list_a.xlsx", content=_workbook(sheet_a()))
    w.upload(w.pm, name="outreach.xlsx", content=_workbook([("Outreach", rows)]))
    build(w)
    assert view(w, q="zeppelin")["total"] == 0                                 # only the latest message is a column; older ones need message text searched
    found = view(w, q="zeppelin", messages=True)
    assert found["total"] == 1 and "zeppelin" in found["rows"][0]["said"]
    assert view(w, q="hidden.one@secret.example", messages=True)["total"] == 1
    assert view(w, w.emp2, q="hidden.one@secret.example", messages=True)["total"] == 0
    seen = view(w, w.emp2, q="zeppelin", messages=True)["rows"][0]["said"]
    assert "hidden.one@" not in seen and "h•••@secret.example" in seen
    base = f"/api/projects/{w.p1}/master"
    assert w.pm.post(f"{base}/search", params={"view": "companies"}, json={"q": "zeppelin", "messages": True}).json()["total"] == 1


def test_groups_of_conditions_quick_presence_repeats_and_find(w):
    load(w)
    build(w)
    d, cols = describe(w)
    i = lambda n: cols[n]["i"]
    rule = lambda n, op, a="": {"col": i(n), "op": op, "a": a}
    groups = [{"join": "and", "rules": [rule("Job title", "eq", "ceo")]},
              {"join": "and", "rules": [rule("Company", "contains", "metals"), rule("Job title", "eq", "cto")]}]
    assert _names(w, groups=groups, groups_join="or")[0] == ["Asha Rao", "Vikram Shah"]
    assert _names(w, groups=groups, groups_join="and")[0] == []
    has_mail = [{"col": i("Email"), "op": "cond", "conds": [{"op": "filled"}]}]
    assert _names(w, w.emp2, filters=has_mail)[0] == ["Asha Rao", "Meera Iyer", "Rohan Das", "Vikram Shah"]
    # asking what a hidden column holds is ignored for someone who may not see it
    probe = [{"col": i("Email"), "op": "cond", "conds": [{"op": "starts", "a": "asha"}]}]
    assert len(_names(w, w.emp2, filters=probe)[0]) == 5
    assert len(_names(w, w.emp2, groups=[{"rules": [rule("Email", "repeated")]}])[0]) == 5
    assert _names(w, filters=[{"col": i("Messages"), "op": "not_in", "values": ["0", ""]}])[0] == ["Asha Rao", "Neha Jain", "Vikram Shah"]
    assert _names(w, filters=[{"col": i("Messages"), "op": "cond", "conds": [{"op": "unique"}]}])[0] == ["Asha Rao"]
    base = f"/api/projects/{w.p1}/master"
    where = w.pm.post(f"{base}/find", json={"find": "shah", "cols": [i("Name"), i("Company")]}).json()
    assert where["total"] == 2 and len({p for p, _ in where["hits"]}) == 1 and sorted(c for _, c in where["hits"]) == [0, 1]
    assert w.emp2.post(f"{base}/find", json={"find": "vikram@shahmetals.com", "cols": [i("Email")]}).json()["total"] == 0
    assert w.outsider.post(f"{base}/find", json={"find": "a", "cols": []}).status_code == 404


def test_shared_views_show_each_person_only_what_they_may_see(w):
    load(w)
    at = f"/api/views?projects={w.p1}"
    state = {"q": "asha@ashafoods.com email:asha98765 foods", "sorts": [{"col": "Email", "dir": "asc"}],
             "filters": [{"col": "Email", "op": "in", "values": ["vikram@shahmetals.com"]},
                         {"col": "Phone", "op": "cond", "conds": [{"op": "filled"}]},
                         {"col": "Job title", "op": "in", "values": ["CEO", "call 9876543210"]}],
             "groups": [{"join": "and", "rules": [{"col": "Email", "op": "starts", "a": "meera"}]}],
             "highlights": [{"col": "Email", "op": "contains", "a": "rohan"}], "groupBy": "Email"}
    assert w.pm.put(at, json={"scope": "people", "name": "Mine alone", "state": state}).status_code == 200
    assert w.pm.put(at, json={"scope": "people", "name": "For all", "state": state, "shared": True}).status_code == 200
    seen = w.emp2.get(at + "&scope=people").json()["views"]
    assert [v["name"] for v in seen] == ["For all"] and seen[0]["partial"] and not seen[0]["mine"] and not seen[0]["can_delete"]
    text = str(seen)
    for secret in ("asha@ashafoods.com", "vikram@", "meera", "rohan", "9876543210", "asha98765"):
        assert secret not in text
    assert [f["col"] for f in seen[0]["state"]["filters"]] == ["Phone", "Job title"]
    assert "vikram@shahmetals.com" in str(w.admin.get(at + "&scope=people").json())
    owner = seen[0]["owner"]
    assert w.emp2.delete(at + f"&scope=people&name=For all&owner={owner}").status_code == 403
    assert w.outsider.get(at + "&scope=people").status_code == 404
    assert w.admin.delete(at + f"&scope=people&name=For all&owner={owner}").status_code == 200
    actions = [a["action"] for a in w.admin.get("/api/audit").json()["items"]]
    assert "View shared" in actions and "Shared view deleted" in actions


def test_highlight_rules_are_kept_per_person_and_views_over_several_projects(w):
    load(w)
    two = f"/api/views?projects={w.p1},{w.p2}"
    assert w.admin.put(two, json={"scope": "people", "name": "Both", "state": {"q": "x"}, "shared": True}).status_code == 200
    assert [v["name"] for v in w.admin.get(two + "&scope=people").json()["views"]] == ["Both"]
    assert w.admin.get(f"/api/views?projects={w.p1}&scope=people").json()["views"] == []
    assert w.emp2.get(two + "&scope=people").status_code == 404                      # not a member of both
    one = f"/api/views?projects={w.p1}"
    assert w.pm.put(one, json={"scope": "people", "name": "", "state": {"highlights": [1]}, "shared": True}).status_code == 200
    assert w.pm.get(one + "&scope=people").json() == {"views": [], "own": {"highlights": [1]}}
    assert w.emp.get(one + "&scope=people").json() == {"views": [], "own": {}}


def test_grouping_highlighting_summary_and_chart_data(w):
    load(w)
    build(w)
    d, cols = describe(w)
    i = lambda n: cols[n]["i"]
    base = f"/api/projects/{w.p1}/master"
    found = view(w, group_by=i("Messages"), sorts=[{"col": i("Name"), "dir": "asc"}])
    assert [(g["v"], g["n"], g["start"]) for g in found["groups"]] == [("0", 2, 0), ("1", 2, 2), ("3", 1, 4)]
    assert [r["cells"][i("Name")] for r in found["rows"]] == ["Meera Iyer", "Rohan Das", "Neha Jain", "Vikram Shah", "Asha Rao"]
    closed = view(w, group_by=i("Messages"), collapsed=["0"])
    assert closed["total"] == 3 and closed["groups"][0] == {"v": "0", "n": 2, "start": 0, "closed": True}
    body = {"group_by": i("Messages"), "collapsed": ["0", "1"], "blocks": [{"span": [0, 4], "cols": [i("Name")]}], "copy_text": True}
    assert w.pm.post(f"{base}/select", json=body).json()["text"] == "Asha Rao"      # only what is on screen
    rule = {"col": i("Company"), "op": "contains", "a": "metals", "colour": "red", "target": "row"}
    painted = [r.get("paint") for r in view(w, q="vikram", highlights=[rule])["rows"]]
    assert painted == [{"row": "red"}]
    hidden = {"col": i("Email"), "op": "starts", "a": "vikram", "colour": "red"}
    assert [r.get("paint") for r in view(w, w.emp2, q="vikram", highlights=[hidden])["rows"]] == [None]
    s = w.pm.post(f"{base}/summary", json={"col": i("Messages")}).json()
    assert s["filled"] == 5 and s["unique"] == 3 and s["top"][0]["n"] == 2
    assert w.emp2.post(f"{base}/summary", json={"col": i("Email")}).json() == {"filled": 4, "blank": 1}
    chart = w.pm.post(f"{base}/chart", json={"q": "asha", "cols": [i("Company"), i("Messages")]}).json()
    assert chart["rows"] == [["Asha Foods Pvt Ltd", "3", "1"]]
    assert w.emp2.post(f"{base}/chart", json={"cols": [i("Email")]}).json() == {"rows": []}
    for path, sent in (("summary", {"col": 0}), ("chart", {"cols": [0]})):
        assert w.outsider.post(f"{base}/{path}", json=sent).status_code == 404


def _rows(w, client, name, view_name="people"):
    base = f"/api/projects/{w.p1}/master"
    d = client.get(f"{base}?view={view_name}").json()
    cols = {c["name"]: c["i"] for c in d["columns"]}
    found = client.post(f"{base}/search?view={view_name}", json={}).json()["rows"]
    return d["stamp"], next(r for r in found if r["cells"][cols[name[0]]] == name[1]), cols


def test_comments_stay_with_the_person_across_rebuilds_and_views(w):
    load(w)
    build(w)
    at = f"?projects={w.p1}"
    stamp, row, _ = _rows(w, w.pm, ("Name", "Vikram Shah"))
    assert "notes" not in row
    text = "Call them on 9876543210 or vikram@shahmetals.com"
    sent = {"row": row["row"], "built": stamp, "text": text}
    assert w.pm.post("/api/record-comments" + at, json=sent).status_code == 201
    assert w.pm.post("/api/record-comments" + at, json={**sent, "built": "old"}).status_code == 409
    assert w.outsider.post("/api/record-comments" + at, json=sent).status_code == 404

    # a rebuild over more rows gives out new IDs and positions: the comment goes with the person
    first = [["Name", "Company", "Email"], ["Zed Early", "Alpha Co", "zed@alpha.com"]]
    w.upload(w.pm, name="000_more.xlsx", content=_workbook([("Prospects", first)]))
    build(w)
    stamp2, row2, _ = _rows(w, w.pm, ("Name", "Vikram Shah"))
    assert stamp2 != stamp and row2["notes"] == 1
    assert "notes" not in _rows(w, w.pm, ("Name", "Zed Early"))[1]

    def listed(client, row, stamp, view_name="people", projects=at):
        r = client.get("/api/record-comments", params={"projects": projects[10:], "view": view_name, "row": row["row"], "built": stamp})
        return r.json()["comments"] if r.status_code == 200 else r.status_code

    mine = listed(w.pm, row2, stamp2)
    assert [c["text"] for c in mine] == [text] and mine[0]["can_resolve"]
    hidden = listed(w.emp2, row2, stamp2)
    assert "9876543210" not in str(hidden) and "vikram@" not in str(hidden) and not hidden[0]["can_resolve"]
    assert w.emp2.post(f"/api/record-comments/{mine[0]['id']}/resolve{at}").status_code == 403
    assert w.outsider.post(f"/api/record-comments/{mine[0]['id']}/resolve{at}").status_code == 404
    # the message sent to the same person shows it too
    _, message, _ = _rows(w, w.pm, ("Person", "Vikram Shah"), "messages")
    assert message["notes"] == 1 and len(listed(w.pm, message, stamp2, "messages")) == 1
    assert w.pm.post(f"/api/record-comments/{mine[0]['id']}/resolve{at}").status_code == 200
    assert "notes" not in _rows(w, w.pm, ("Name", "Vikram Shah"))[1]
    assert listed(w.pm, row2, stamp2)[0]["resolved"]
    actions = [a["action"] for a in w.admin.get("/api/audit").json()["items"]]
    assert "Record comment added" in actions and "Record comment resolved" in actions


def test_a_comment_is_found_in_a_combined_view_and_on_companies(w):
    load(w)
    build(w)
    other = [["Name", "Company", "Email"], ["Vikram Shah", "Shah Metals Ltd", "vikram@shahmetals.com"]]
    w.upload(w.admin, project=w.p2, name="other.xlsx", content=_workbook([("Prospects", other)]))
    w.admin.post(f"/api/projects/{w.p2}/master/rebuild")
    stamp, row, _ = _rows(w, w.pm, ("Name", "Vikram Shah"))
    assert w.pm.post(f"/api/record-comments?projects={w.p1}", json={"row": row["row"], "built": stamp, "text": "from one"}).status_code == 201
    both = f"projects={w.p1},{w.p2}"
    d = w.admin.get(f"/api/master/combined?{both}").json()
    cols = {c["name"]: c["i"] for c in d["columns"]}
    found = w.admin.post(f"/api/master/combined/search?{both}", json={}).json()["rows"]
    merged = next(r for r in found if r["cells"][cols["Name"]] == "Vikram Shah")
    assert merged["notes"] == 1
    got = w.admin.get("/api/record-comments", params={"projects": both[9:], "row": merged["row"], "built": d["stamp"]}).json()
    assert [c["text"] for c in got["comments"]] == ["from one"] and len(got["projects"]) == 2
    stamp_c, company, _ = _rows(w, w.pm, ("Company", "Shah Metals Ltd"), "companies")
    assert "notes" not in company       # a note on a person is not one on their company
    assert w.pm.post(f"/api/record-comments?projects={w.p1}&view=companies", json={"row": company["row"], "built": stamp_c, "text": "firm"}).status_code == 201
    assert _rows(w, w.pm, ("Company", "Shah Metals Ltd"), "companies")[1]["notes"] == 1


def test_who_has_it_open_and_where_a_record_moved(w):
    load(w)
    build(w)
    here = f"/api/master-here?projects={w.p1}"
    first = w.pm.post(here).json()
    assert first["people"] == [] and first["stamp"]
    assert len(w.emp.post(here).json()["people"]) == 1 and len(w.pm.post(here).json()["people"]) == 1
    assert w.outsider.post(here).status_code == 404
    _, row, cols = _rows(w, w.pm, ("Name", "Vikram Shah"))
    locate = f"/api/master-locate?projects={w.p1}"
    body = {"ref": row["ref"], "sorts": [{"col": cols["Name"], "dir": "desc"}]}
    assert w.pm.post(locate, json=body).json() == {"pos": 0}
    assert w.pm.post(locate, json={**body, "q": "asha"}).json() == {"pos": -1}
    assert "shahmetals" not in str(row["ref"])
    w.upload(w.pm, name="000_more.xlsx", content=_workbook([("Prospects", [["Name", "Company"], ["Zed Zee", "Zeta"]])]))
    build(w)
    assert w.pm.post(here).json()["stamp"] != first["stamp"]
    assert w.pm.post(locate, json=body).json() == {"pos": 1}


def test_the_same_person_is_still_known_when_a_name_appears():
    from app.identity import same
    nameless, named, other = {"s": ["em-x|"], "w": []}, {"s": ["em-x|asha"], "w": ["nc-asha", "em-x|"]}, {"s": ["em-x|vik"], "w": ["nc-vik", "em-x|"]}
    assert same(nameless, named) and same(named, nameless) and not same(named, other)


def test_an_automatic_rebuild_lets_go_of_its_lock(w):
    """It did not, when the pool handed the build's session another connection: later rebuilds were silently skipped."""
    from sqlalchemy import text

    from app import master as lib
    from app.db import engine
    load(w)
    idle = [engine.connect() for _ in range(3)]
    for c in idle:
        c.close()
    for _ in range(3):
        lib._run(uuid.UUID(str(w.p1)))
        with engine.connect() as c:
            assert c.execute(text("select count(*) from pg_locks where locktype = 'advisory'")).scalar() == 0
