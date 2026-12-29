import io

from openpyxl import load_workbook

from tests.helpers import _workbook

HEAD = ["Name", "Company Name", "Email", "Message", "Sent on", "Status"]


ASHA = ["Asha Rao", "Asha Foods", "asha@ashafoods.in", "Hello Asha, we help food companies grow in India.", "2026-01-05", "sent"]
RAVI = ["Ravi Sen", "Sen Metals", "ravi@senmetals.in", "Hi Ravi, a short note about our market scan.", "2026-01-07", "sent"]
MEERA = ["Meera Das", "Das Retail", "meera@dasretail.in", "Hi Meera, can we set up a call about retail?", "2026-01-09", "sent"]
KIRAN = ["Kiran Nair", "Nair Labs", "kiran@nairlabs.in", "Hi Kiran, a note about laboratory suppliers.", "2026-01-11", "sent"]
AGAIN = ["Asha Rao", "Asha Foods", "asha@ashafoods.in", "Following up on last week's note about growth plans.", "2026-02-01", "replied"]


def _ids(w):
    """Two projects that share a person and an identical row."""
    p1, p2 = w.p1, w.p2
    w.upload(w.admin, project=p1, name="a.xlsx", content=_workbook([("Outreach", [HEAD, ASHA, RAVI, KIRAN])]))
    w.upload(w.admin, project=p2, name="b.xlsx", content=_workbook([("Outreach", [HEAD, AGAIN, RAVI, MEERA])]))
    return f"{p1},{p2}"


def _get(client, ids, view="people"):
    r = client.get(f"/api/master/combined?projects={ids}&view={view}")
    assert r.status_code == 200, r.text
    d = r.json()
    return d, {c["name"]: c["i"] for c in d["columns"]}


def _post(client, ids, path="search", view="people", **body):
    r = client.post(f"/api/master/combined/{path}?projects={ids}&view={view}", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_people_in_several_projects_become_one_row_that_says_where_it_came_from(w):
    ids = _ids(w)
    d, cols = _get(w.admin, ids)
    assert d["total"] == 4 and d["master"]["messages"] == 5 and d["master"]["companies"] == 4
    rows = {r["cells"][cols["Name"]]: r["cells"] for r in _post(w.admin, ids, limit=100)["rows"]}
    both = rows["Asha Rao"][cols["From project"]].split(", ")
    assert len(both) == 2 and rows["Asha Rao"][cols["Messages"]] == "2"
    assert len(rows["Ravi Sen"][cols["From project"]].split(", ")) == 2            # an identical row in both is kept once
    assert len(rows["Meera Das"][cols["From project"]].split(", ")) == 1
    # each project is its own entry in the values list
    v = _post(w.admin, ids, "values", col=cols["From project"])["values"]
    assert sorted(x["n"] for x in v) == [3, 3]
    only = _post(w.admin, ids, filters=[{"col": cols["From project"], "op": "in", "values": [v[-1]["v"]]}])
    assert only["total"] == 3


def test_all_four_tabs_the_conversation_and_the_download(w):
    ids = _ids(w)
    for view, total in (("companies", 4), ("firmographics", 4), ("messages", 5)):
        d, cols = _get(w.admin, ids, view)
        assert d["view"] == view and d["total"] == total and "From project" in cols
        assert _post(w.admin, ids, view=view)["total"] == total
    _, cols = _get(w.admin, ids)
    asha = _post(w.admin, ids, q="asha")["rows"][0]["cells"][cols["ID"]]
    got = w.admin.get(f"/api/master/combined/messages?projects={ids}&prospect={asha}").json()
    assert len(got["messages"]) == 2 and len({s[0].split(" / ")[0] for s in got["sources"]}) == 2
    r = w.admin.get(f"/api/master/combined/download?projects={ids}")
    assert r.status_code == 200 and load_workbook(io.BytesIO(r.content))["Master"].max_row == 2 + 4
    assert w.pm.get(f"/api/master/combined/download?projects={ids}").status_code == 403


def test_only_projects_the_person_can_see_and_a_changed_file_is_picked_up(w):
    ids = _ids(w)
    assert w.outsider.get(f"/api/master/combined?projects={ids}").status_code == 404
    assert w.pm.get(f"/api/master/combined?projects={ids}").status_code == 404     # pm has no access to the second project
    assert w.admin.get(f"/api/master/combined?projects={w.p1}").status_code == 400
    assert _get(w.admin, ids)[0]["total"] == 4
    w.upload(w.admin, project=w.p2, name="c.xlsx", content=_workbook([("Outreach", [HEAD, ["New One", "Other Co", "n@other.in", "Hello there, a first note for you.", "2026-03-01", "sent"]])]))
    assert _get(w.admin, ids)[0]["total"] == 5
