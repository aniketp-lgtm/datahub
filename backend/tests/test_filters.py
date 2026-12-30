from datetime import timedelta

from app.records import today
from tests.helpers import _workbook

COLS = ["Company", "Title", "City", "Staff", "Joined", "Contact email"]


def _rows():
    t = today()
    data = [("Acme", "CEO", "Pune", 10, t), ("Bolt", "Director", "Pune", 20, t - timedelta(days=3)),
            ("Core", "director", "Delhi", 30, t - timedelta(days=40)), ("Dune", "", "Delhi", 40, t - timedelta(days=400)),
            ("Echo", "Intern", "Delhi", "", None), ("Acme", "Manager", "Pune", 50, t - timedelta(days=800))]
    return [COLS] + [[c, ti, ci, s, d.strftime("%d/%m/%Y") if d else "", f"p{i}@x.com"] for i, (c, ti, ci, s, d) in enumerate(data)]


def _setup(w):
    w.upload(w.pm, name="f.xlsx", content=_workbook([("Main", _rows())]))
    d = w.pm.get(f"/api/projects/{w.p1}/records").json()
    return {c["name"]: c for c in d["columns"]}


def _post(client, w, path, **body):
    r = client.post(f"/api/projects/{w.p1}/records/{path}", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _names(w, cols, **body):
    return [r["cells"][cols["Company"]["i"]] for r in _post(w.pm, w, "search", **body)["rows"]]


def _cond(cols, name, *conds, join="and"):
    return {"col": cols[name]["i"], "op": "cond", "join": join, "conds": [dict(zip(("op", "a", "b"), c)) for c in conds]}


def test_column_types(w):
    cols = _setup(w)
    assert cols["Staff"]["type"] == "number" and cols["Joined"]["type"] == "date" and cols["Title"]["type"] == "text"


def test_values_list_counts_blanks_and_follows_the_other_filters(w):
    cols = _setup(w)
    title, city = cols["Title"]["i"], cols["City"]["i"]
    v = _post(w.pm, w, "values", col=title)["values"]
    assert [(x["v"].lower(), x["n"]) for x in v] == [("director", 2), ("ceo", 1), ("intern", 1), ("manager", 1), ("", 1)]
    # another column's filter narrows the list; the column's own filter does not
    mine = {"col": title, "op": "in", "values": ["CEO"]}
    v = _post(w.pm, w, "values", col=title, filters=[mine, {"col": city, "op": "in", "values": ["Delhi"]}])["values"]
    assert sorted(x["v"].lower() for x in v) == ["", "director", "intern"]
    assert [x["v"] for x in _post(w.pm, w, "values", col=title, find="dir")["values"]] == ["Director"]
    dates = _post(w.pm, w, "values", col=cols["Joined"]["i"])["values"]
    assert dates[0]["d"] < dates[1]["d"] and dates[-1]["v"] == ""


def test_ticked_and_unticked_values(w):
    cols = _setup(w)
    t = cols["Title"]["i"]
    assert _names(w, cols, filters=[{"col": t, "op": "in", "values": ["director", ""]}]) == ["Bolt", "Core", "Dune"]
    assert _names(w, cols, filters=[{"col": t, "op": "not_in", "values": ["Director", ""]}]) == ["Acme", "Echo", "Acme"]


def test_text_number_and_date_conditions(w):
    cols = _setup(w)
    f = lambda *a, **k: _names(w, cols, filters=[_cond(cols, *a, **k)])
    assert f("Title", ("contains", "dir")) == ["Bolt", "Core"]
    assert f("Title", ("not_contains", "tor")) == ["Acme", "Dune", "Echo", "Acme"]
    assert f("Company", ("starts", "a"), ("ends", "o"), join="or") == ["Acme", "Echo", "Acme"]
    assert f("Title", ("empty",)) == ["Dune"]
    assert f("Staff", ("between", "20", "40")) == ["Bolt", "Core", "Dune"]
    assert f("Staff", ("gt", "20"), ("lt", "50")) == ["Core", "Dune"]
    assert f("Staff", ("top", "2")) == ["Dune", "Acme"]
    assert f("Staff", ("above_avg",)) == ["Dune", "Acme"]          # average 30
    assert f("Staff", ("neq", "10")) == ["Bolt", "Core", "Dune", "Echo", "Acme"]
    assert f("Joined", ("today",)) == ["Acme"]
    assert f("Joined", ("last_days", "7")) == ["Acme", "Bolt"]
    assert f("Joined", ("before", (today() - timedelta(days=100)).isoformat())) == ["Dune", "Acme"]
    assert len(f("Staff", ("gt", ""))) == 6                        # a condition not filled in filters nothing


def test_sorting_by_several_columns(w):
    cols = _setup(w)
    s = [{"col": cols["City"]["i"], "dir": "asc"}, {"col": cols["Staff"]["i"], "dir": "desc"}]
    assert _names(w, cols, sorts=s) == ["Dune", "Core", "Echo", "Acme", "Bolt", "Acme"]


def test_hidden_contact_details_have_no_values_list(w):
    cols = _setup(w)
    e = cols["Contact email"]["i"]
    assert _post(w.emp2, w, "values", col=e) == {"values": [], "distinct": 0}
    assert len(_post(w.pm, w, "values", col=e)["values"]) == 6


def test_saved_views_are_each_persons_own(w):
    url, at = "/api/views", f"?projects={w.p1}"
    state = {"filters": [{"col": "City"}], "sorts": []}
    names = lambda client, scope="records": [(v["name"], v["state"]) for v in client.get(url + at + f"&scope={scope}").json()["views"]]
    assert w.pm.put(url + at, json={"scope": "records", "name": "Pune", "state": state}).status_code == 200
    assert w.pm.put(url + at, json={"scope": "records", "name": "Pune", "state": {"sorts": [1]}}).status_code == 200
    assert names(w.pm) == [("Pune", {"sorts": [1]})]
    assert names(w.pm, "people") == [] and names(w.emp) == []
    assert w.outsider.get(url + at + "&scope=records").status_code == 404
    assert w.pm.delete(url + at + "&scope=records&name=Pune").status_code == 200
    assert names(w.pm) == []

