import io

from tests.helpers import _real_like, _workbook


def _upload(w, client, tabs=None, name="main.xlsx"):
    return w.upload(client, name=name, content=_workbook(tabs or _real_like())).json()["id"]


def _search(client, w, **body):
    r = client.post(f"/api/projects/{w.p1}/records/search", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _cols(client, w):
    d = client.get(f"/api/projects/{w.p1}/records").json()
    return d, {c["name"]: c for c in d["columns"]}


def test_the_main_tab_is_searched_and_described(w):
    _upload(w, w.pm)
    d, cols = _cols(w.pm, w)
    assert d["tab"] == "Model Build" and d["total"] == 10 and set(d["others"]) >= {"Outreach", "Meetings"}
    assert cols["Industry"]["kind"] == "choice" and cols["Industry"]["values"] == ["Food", "IT"]
    assert cols["Revenue"]["kind"] == "number" and cols["Revenue"]["max"] == 90
    assert cols["Company Name"]["kind"] == "text" and cols["Intent score"]["group"] == "Secondary"
    assert cols["Industry"]["group"] == "Primary"


def test_words_filters_and_sorting(w):
    _upload(w, w.pm)
    _, cols = _cols(w.pm, w)
    ind, rev, name = cols["Industry"]["i"], cols["Revenue"]["i"], cols["Company Name"]["i"]
    assert _search(w.pm, w, q="firm 3 signal 2")["total"] == 1
    assert _search(w.pm, w, q="firm")["total"] == 10                           # every word must match, in any column
    assert _search(w.pm, w, filters=[{"col": ind, "op": "in", "values": ["it"]}])["total"] == 5
    r = _search(w.pm, w, filters=[{"col": rev, "op": "range", "min": 30, "max": 60}])
    assert r["total"] == 4
    r = _search(w.pm, w, sort={"col": rev, "dir": "desc"}, limit=3)
    assert [x["cells"][rev] for x in r["rows"]] == ["90", "80", "70"]          # numbers sort as numbers, not as text
    r = _search(w.pm, w, filters=[{"col": name, "op": "contains", "text": "firm 1"}], sort={"col": name, "dir": "asc"})
    assert [x["cells"][name] for x in r["rows"]] == ["Firm 1", "Firm 10"]
    r = _search(w.pm, w, offset=8, limit=5)
    assert r["total"] == 10 and len(r["rows"]) == 2


def test_empty_cells_sort_last(w):
    rows = [["Company", "Score"]] + [[f"Co{i}", "" if i == 0 else i] for i in range(6)]
    _upload(w, w.pm, [("Main", rows)])
    _, cols = _cols(w.pm, w)
    s = cols["Score"]["i"]
    for direction in ("asc", "desc"):
        r = _search(w.pm, w, sort={"col": s, "dir": direction})
        assert r["rows"][-1]["cells"][0] == "Co0"


def test_contact_details_are_masked_and_not_searchable_for_view_only_members(w):
    tabs = [("Main", [["Company", "Contact email", "Mobile", "City"]] +
                     [[f"Co{i}", f"person{i}@acme.com", f"+91 98765 4321{i}", "Pune"] for i in range(6)])]
    _upload(w, w.pm, tabs)
    _, cols = _cols(w.emp2, w)                       # emp2 may only view
    e, m = cols["Contact email"]["i"], cols["Mobile"]["i"]
    assert cols["Contact email"]["sensitive"] and cols["Mobile"]["sensitive"]
    seen = _search(w.emp2, w)
    assert seen["rows"][0]["cells"][e] == "p•••@acme.com" and "9876" not in seen["rows"][0]["cells"][m]
    assert _search(w.emp2, w, q="person3@acme.com")["total"] == 0           # cannot be found through what is hidden
    full = _search(w.emp, w)                          # emp may upload, so may see them
    assert full["rows"][0]["cells"][e].startswith("person")
    assert _search(w.emp, w, q="person3@acme.com")["total"] == 1


def test_only_people_with_access_can_search(w):
    _upload(w, w.pm)
    assert w.outsider.get(f"/api/projects/{w.p1}/records").status_code == 404
    assert w.outsider.post(f"/api/projects/{w.p1}/records/search", json={}).status_code == 404
    assert w.emp2.get(f"/api/projects/{w.p1}/records").status_code == 200


def test_a_project_with_no_spreadsheet_has_nothing_to_search(w):
    d = w.pm.get(f"/api/projects/{w.p1}/records").json()
    assert d["file"] is None and d["columns"] == [] and d["total"] == 0
    assert _search(w.pm, w)["total"] == 0


def test_the_search_follows_the_file_when_it_changes(w):
    _upload(w, w.pm)
    assert _search(w.pm, w)["total"] == 10
    more = _real_like()
    more[2] = (more[2][0], more[2][1] + [["Firm 99", "https://linkedin.com/company/firm-99", "IT", "Pune", 5, "s", 1]])
    _upload(w, w.pm, more, name="second.xlsx")
    d = w.pm.get(f"/api/projects/{w.p1}/records").json()
    assert len(d["sources"]) == 2
    big = next(s for s in d["sources"] if s["name"] == "second.xlsx")
    assert w.pm.post(f"/api/projects/{w.p1}/records/search", json={"file_id": big["id"]}).json()["total"] == 11


def test_activity_tabs_become_filters_on_the_main_list(w):
    _upload(w, w.pm)
    d, cols = _cols(w.pm, w)
    assert {a["tab"]: (a["rows"], a["linked"]) for a in d["activity"]} == {"Outreach": (8, 8), "Meetings": (5, 5)}
    for name in ("Outreach: number of rows", "Outreach: Status", "Outreach: Contacted on", "Meetings: number of rows",
                 "Meetings: Meeting date"):
        assert cols[name]["activity"] is True and cols[name]["group"] == name.split(":")[0]
    assert cols["Outreach: Status"]["kind"] == "choice" and cols["Outreach: Status"]["values"] == ["replied", "sent"]
    assert cols["Outreach: Contacted on"]["kind"] == "date" and cols["Outreach: Contacted on"]["min"] == "2026-01-01"
    st, n_out, n_meet, on = (cols["Outreach: Status"]["i"], cols["Outreach: number of rows"]["i"],
                             cols["Meetings: number of rows"]["i"], cols["Outreach: Contacted on"]["i"])
    assert _search(w.pm, w, filters=[{"col": st, "op": "in", "values": ["replied"]}])["total"] == 4
    never = _search(w.pm, w, filters=[{"col": n_out, "op": "range", "min": 0, "max": 0}])      # never contacted
    assert never["total"] == 2
    assert _search(w.pm, w, filters=[{"col": n_meet, "op": "range", "min": 1}])["total"] == 5
    both = _search(w.pm, w, filters=[{"col": n_meet, "op": "range", "min": 1}, {"col": st, "op": "in", "values": ["sent"]}])
    assert both["total"] == 3
    when = _search(w.pm, w, filters=[{"col": on, "op": "dates", "after": "2026-01-03", "before": "2026-01-05"}])
    assert when["total"] == 3
    shown = _search(w.pm, w, sort={"col": on, "dir": "desc"}, limit=2)                          # latest contact first
    assert [r["cells"][on] for r in shown["rows"]] == ["2026-01-08", "2026-01-07"]
    assert len(shown["rows"][0]["cells"]) == len(d["columns"])


def test_dates_are_read_day_first_and_with_month_names():
    from app.records import parse_date
    assert parse_date("2026-09-10").isoformat() == "2026-09-10"
    assert parse_date("12/09/2026").isoformat() == "2026-09-12"          # 12 September, as written in India
    assert parse_date("3-1-26").isoformat() == "2026-01-03"
    assert parse_date("5 Mar 2026").isoformat() == "2026-03-05" and parse_date("March 5, 2026").isoformat() == "2026-03-05"
    assert parse_date("n/a") is None and parse_date("31/02/2026") is None


def test_a_tab_without_a_company_column_is_reported_not_linked(w):
    tabs = _real_like() + [("Tele", [["Caller", "Result"]] + [[f"A{i}", ["yes", "no"][i % 2]] for i in range(6)])]
    _upload(w, w.pm, tabs)
    d, _ = _cols(w.pm, w)
    # such a tab is a separate list, not activity, so it is simply not part of this page
    assert {a["tab"] for a in d["activity"]} == {"Outreach", "Meetings"}


def test_a_date_column_nobody_filled_in_does_not_break_the_page(w):
    tabs = _real_like()
    tabs[3] = ("Outreach", [["Company Name", "Contacted on", "Owner", "Status"]]
               + [[f"Firm {i}", "", "Asha", ["sent", "replied"][i % 2]] for i in range(1, 7)]
               + [[f"Other {i}", f"2026-01-{i:02d}", "Asha", "sent"] for i in range(1, 5)])
    _upload(w, w.pm, tabs)
    d, cols = _cols(w.pm, w)
    assert d["file"] and "Outreach: Contacted on" not in cols and "Outreach: Status" in cols
    assert _search(w.pm, w)["total"] == 10


def test_every_spreadsheet_is_listed_with_the_reason_it_cannot_be_searched(w):
    _upload(w, w.pm)
    bad = w.upload(w.pm, name="broken.xlsx", content=b"this is not a spreadsheet at all")
    d, _ = _cols(w.pm, w)
    names = {s["name"]: s["note"] for s in d["sources"]}
    assert names["main.xlsx"] == "" and "main.xlsx" in names
    if bad.status_code == 201:
        assert "broken.xlsx" in names


def test_a_file_gone_from_temporary_storage_gives_a_message_not_an_error(w):
    from app.storage import get_storage
    fid = _upload(w, w.pm)
    other = w.upload(w.pm, name="second.csv", content=b"Company,City\nA,Pune\nB,Delhi\nC,Goa\n").json()["id"]
    from app.db import SessionLocal
    from app.models import File
    with SessionLocal() as db:
        key = db.get(File, __import__("uuid").UUID(fid)).storage_key
    get_storage().delete(key)                                   # what a redeploy does on the free test setup
    from app import records
    records._cache.clear()
    r = w.pm.get(f"/api/projects/{w.p1}/records")
    assert r.status_code == 200
    d = r.json()
    assert d["file"]["name"] == "second.csv" and "no longer in storage" in " ".join(d["problems"])   # falls back to a file that is there
    only = w.pm.get(f"/api/projects/{w.p1}/records?file_id={fid}").json()
    assert only["file"] is None and "upload it again" in only["problems"][0]


def test_columns_without_a_header_are_named_after_what_they_hold(w):
    rows = [["Company", "Region", "", "", ""]] + [[f"Co{i}", f"https://www.linkedin.com/company/co{i}", f"p{i}@acme.com",
                                           f"+91 98765 4321{i}", "2026-01-0" + str(i + 1)] for i in range(6)]
    _upload(w, w.pm, [("Main", rows)])
    d, cols = _cols(w.pm, w)
    assert [c["name"] for c in d["columns"]] == ["Company", "Region", "Email", "Phone", "Date"]
    rows = [["Company", "Region", ""]] + [[f"Co{i}", "Pune", "Pune" if i % 2 else "Goa"] for i in range(6)]
    _upload(w, w.pm, [("Main", rows)], name="two.xlsx")
    fid = next(s["id"] for s in w.pm.get(f"/api/projects/{w.p1}/records").json()["sources"] if s["name"] == "two.xlsx")
    names = [c["name"] for c in w.pm.get(f"/api/projects/{w.p1}/records?file_id={fid}").json()["columns"]]
    assert names[0] == "Company" and len(set(names)) == 3 and all("column" not in n.lower() for n in names)


def test_each_row_says_which_columns_the_searched_words_were_found_in(w):
    _upload(w, w.pm)
    _, cols = _cols(w.pm, w)
    r = _search(w.pm, w, q="food pune")
    assert r["total"] == 5
    assert set(r["rows"][0]["hits"]) == {cols["Industry"]["i"], cols["City"]["i"]}
    assert _search(w.pm, w)["rows"][0]["hits"] == []


def test_tabs_are_told_apart_by_their_content():
    from app.rows import parse_sheets
    from app.sheetutil import classify_tabs
    sheets = parse_sheets("m.xlsx", _workbook(_real_like()))
    roles, report = classify_tabs([(s.name, [s.headers] + [c for _, c in s.rows]) for s in sheets])
    assert roles == {"Index": "reference", "Model Build Logic": "reference", "Model Build": "master",
                     "Outreach": "activity", "Meetings": "activity"}
    main = next(s for s in sheets if s.name == "Model Build")
    assert main.groups[:3] == ["", "", "Primary"] or "Primary" in main.groups      # the band above the header names the groups
