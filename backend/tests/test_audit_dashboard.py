import csv
import io

from tests.conftest import docx_bytes


def rows(resp):
    return list(csv.reader(io.StringIO(resp.content.decode("utf-8-sig"))))


def test_audit_export(w):
    w.upload(w.emp, name="=SUM(A1).docx", content=docx_bytes("x"))
    out = w.admin.get("/api/audit/export")
    assert out.status_code == 200 and out.headers["content-type"].startswith("text/csv")
    assert "attachment" in out.headers["content-disposition"] and ".csv" in out.headers["content-disposition"]
    data = rows(out)
    assert data[0] == ["When (UTC)", "Who", "Action", "Project", "Detail"] and len(data) > 1
    flat = [c for r in data for c in r]
    assert "=SUM(A1).docx" not in flat and any(c.startswith("'=SUM") or "'=SUM" in c for c in flat)   # formulas are defused
    # filters apply, and the export itself is logged
    only = rows(w.admin.get("/api/audit/export?action=uploaded"))
    assert len(only) > 1 and all("upload" in r[2].lower() for r in only[1:])
    assert any(r[2] == "Audit log exported" for r in rows(w.admin.get("/api/audit/export")))
    # a project manager gets their own projects only, an ordinary employee gets nothing
    pm = rows(w.pm.get("/api/audit/export"))
    assert len(pm) > 1 and "Beta" not in {r[3] for r in pm[1:]}
    assert w.emp.get("/api/audit/export").status_code == 403
    assert w.outsider.get("/api/audit/export").status_code == 403


def test_audit_export_is_scoped(w):
    w.mgr2.get("/api/audit/export")
    projects = {r[3] for r in rows(w.mgr2.get("/api/audit/export"))[1:]}
    assert "Alpha" not in projects                                    # another team's project never leaks


def test_search_history(w):
    r = lambda c, q, p=None: c.post("/api/search-history", json={"query": q, "project_id": p})
    assert r(w.emp, "x").json() == {"saved": False}                   # too short to be worth keeping
    assert r(w.emp, "  budget   2026 ").json()["saved"] and r(w.emp, "Budget 2026").json()["saved"]
    r(w.emp, "contracts"); r(w.emp, "report", w.p1)
    mine = w.emp.get("/api/search-history").json()
    assert [m["query"] for m in mine] == ["contracts", "Budget 2026"] and mine[1]["uses"] == 2
    assert [m["query"] for m in w.emp.get(f"/api/search-history?project_id={w.p1}").json()] == ["report"]
    assert w.pm.get("/api/search-history").json() == []               # nobody else's
    assert r(w.outsider, "secret", w.p1).status_code == 404           # cannot attach to a project they cannot see
    assert w.pm.delete(f"/api/search-history/{mine[0]['id']}").status_code == 404
    assert w.emp.delete(f"/api/search-history/{mine[0]['id']}").status_code == 200
    assert [h["query"] for h in w.emp.get("/api/privacy/my-data").json()["search_history"]][0] == "report"
    for i in range(35):
        r(w.emp, f"query number {i}")
    assert len(w.emp.get("/api/search-history?limit=30").json()) == 30
    assert w.emp.delete("/api/search-history").json()["removed"] == 30
    assert w.emp.get("/api/search-history").json() == []


def test_dashboard(w):
    w.upload(w.emp, name="a.docx", content=docx_bytes("a"))
    assert w.emp.get("/api/dashboard").status_code == 403
    d = w.admin.get("/api/dashboard").json()
    assert d["totals"]["files"] >= 1 and d["totals"]["bytes"] > 0 and d["totals"]["projects"] >= 2
    assert len(d["uploads_per_day"]) == 30 and sum(x["count"] for x in d["uploads_per_day"]) == d["totals"]["uploads_period"]
    assert d["file_types"][0]["type"] == "word" and d["top_uploaders"] and d["recent"]
    assert d["people"]["active"] >= 4 and "attention" in d
    pm = w.pm.get("/api/dashboard?days=7").json()
    assert len(pm["activity_per_day"]) == 7 and "people" not in pm                    # headcount is for administrators
    assert {p["name"] for p in pm["projects"]} == {"Alpha"}
    other = w.mgr2.get("/api/dashboard").json()
    assert "Alpha" not in {p["name"] for p in other["projects"]} and other["totals"]["files"] == 0
    assert w.admin.get("/api/dashboard?days=5").status_code == 422
