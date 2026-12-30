from datetime import timedelta

from app.records import _paste_safe, today
from tests.helpers import _workbook
from tests.test_filters import _setup


def _sel(client, w, **body):
    return client.post(f"/api/projects/{w.p1}/records/select", json=body)


def test_figures_for_columns_and_blocks(w):
    cols = _setup(w)
    title, staff, joined, city = (cols[n]["i"] for n in ("Title", "Staff", "Joined", "City"))
    d = _sel(w.pm, w, cols=[title]).json()
    assert (d["cells"], d["records"], d["columns"], d["filled"], d["blank"], d["unique"]) == (6, 6, 1, 5, 1, 4)
    assert sorted(v.lower() for v in d["values"]) == ["", "ceo", "director", "intern", "manager"]
    n = _sel(w.pm, w, cols=[staff]).json()["number"]
    assert n == {"sum": 150, "average": 30, "min": 10, "max": 50}
    assert _sel(w.pm, w, cols=[joined]).json()["date"]["latest"] == today().isoformat()
    # whole columns cover what the filters leave; a block adds its own cells; a cell picked twice counts once
    pune = [{"col": city, "op": "in", "values": ["Pune"]}]
    d = _sel(w.pm, w, cols=[staff], filters=pune).json()
    assert d["records"] == 3 and d["number"]["sum"] == 80
    d = _sel(w.pm, w, blocks=[{"rows": [2, 3], "cols": [staff, city]}, {"rows": [2], "cols": [staff]}]).json()
    assert (d["cells"], d["rows"], d["columns"]) == (4, 2, 2) and "number" not in d and "values" not in d


def test_copying_for_the_private_clipboard_is_logged(w):
    cols = _setup(w)
    company, staff = cols["Company"]["i"], cols["Staff"]["i"]
    assert _sel(w.emp, w, cols=[company], copy_text=True).status_code == 200
    d = _sel(w.pm, w, cols=[company, staff], order=[staff, company], sorts=[{"col": staff, "dir": "desc"}], copy_text=True).json()
    assert d["text"].split("\n")[:3] == ["Staff\tCompany", "50\tAcme", "40\tDune"]
    d = _sel(w.admin, w, blocks=[{"rows": [2], "cols": [company]}], copy_text=True).json()
    assert d["text"] == "Acme"                                              # a few cells: no heading line
    log = w.admin.get("/api/audit").json()
    assert "Cells copied" in str(log)


def test_hidden_contact_details_stay_hidden_in_a_selection(w):
    cols = _setup(w)
    email = cols["Contact email"]["i"]
    d = _sel(w.emp2, w, cols=[email]).json()
    assert d["cells"] == 6 and "values" not in d
    assert _sel(w.outsider, w, cols=[email]).status_code == 404


def test_copied_text_cannot_run_as_a_formula():
    assert _paste_safe("=HYPERLINK(1)") == "'=HYPERLINK(1)" and _paste_safe("@x") == "'@x"
    assert _paste_safe("+91 98765 43210") == "+91 98765 43210" and _paste_safe("-5") == "-5"
    assert _paste_safe("a\tb\nc") == "a b c"


def test_selection_on_master_and_combined_master(w):
    w.upload(w.admin, project=w.p1, name="a.xlsx", content=_workbook([("Main", [["Name", "Company Name", "Email"], ["Asha Rao", "Asha Foods", "a@x.in"], ["Ravi Sen", "Sen Metals", "r@x.in"]])]))
    w.upload(w.admin, project=w.p2, name="b.xlsx", content=_workbook([("Main", [["Name", "Company Name", "Email"], ["Meera Das", "Das Retail", "m@x.in"], ["Kiran Nair", "Nair Labs", "k@x.in"]])]))
    assert w.admin.post(f"/api/projects/{w.p1}/master/rebuild").status_code == 200
    one, both = f"/api/projects/{w.p1}/master", "/api/master/combined"
    for base, q, total in ((one, "", 2), (both, f"?projects={w.p1},{w.p2}", 4)):
        cols = {c["name"]: c["i"] for c in w.admin.get(base + q).json()["columns"]}
        d = w.admin.post(f"{base}/select{q}", json={"cols": [cols["Name"]], "copy_text": True}).json()
        assert d["rows"] == total and len(d["text"].split("\n")) == total + 1


def test_a_block_can_be_given_as_positions_in_the_sorted_result(w):
    """The table fetches rows as they scroll into view, so a selection names places in the list, fetched or not."""
    f = w.upload(w.pm, name="span.xlsx", content=_workbook([("P", [["Name", "City"], ["Cara", "Pune"], ["Asha", "Delhi"], ["Bela", "Pune"]])]))
    assert f
    base = f"/api/projects/{w.p1}/records"
    d = w.pm.get(base).json()
    name = d["columns"][0]["i"]
    body = {"file_id": d["file"]["id"], "sorts": [{"col": name, "dir": "asc"}], "blocks": [{"span": [1, 2], "cols": [name]}], "copy_text": True}
    assert w.pm.post(f"{base}/select", json=body).json()["text"] == "Bela\nCara"
