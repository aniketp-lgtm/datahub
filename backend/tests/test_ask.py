import pytest
from botocore.stub import ANY, Stubber

from app import ask
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditLog
from tests.helpers import _workbook

HEAD = ["Name", "Company Name", "Job Title", "City", "Email", "Phone", "Message"]
ROWS = [["Asha Rao", "Asha Foods", "Director", "Pune", "asha@ashafoods.in", "9812345670", "Hello Asha, we help food firms grow."],
        ["Ravi Sen", "Sen Metals", "CEO", "Delhi", "ravi@senmetals.in", "9812345671", "Hi Ravi, a note on our market scan."],
        ["Meera Das", "Das Retail", "Director", "Pune", "meera@dasretail.in", "9812345672", ""],
        ["Kiran Nair", "Nair Labs", "Founder", "Chennai", "kiran@nairlabs.in", "9812345673", ""]]


@pytest.fixture
def on(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "ask_enabled", True)
    monkeypatch.setattr(s, "ask_model_id", "test-model")
    sent = []

    def plan(p):
        def fake(question, tables, today, rows_are):
            sent.append(tables)
            return p
        monkeypatch.setattr(ask, "call_model", fake)
    plan.sent = sent
    return plan


def setup(w, project=None):
    w.upload(w.admin, project=project or w.p1, name="a.xlsx", content=_workbook([("Outreach", [HEAD, *ROWS])]))
    r = w.admin.post(f"/api/projects/{project or w.p1}/master/rebuild")
    assert r.status_code == 200, r.text


def post(client, *projects, question="how many directors in pune"):
    return client.post("/api/master/ask", json={"question": question, "projects": list(projects)})


def director_pune(**more):
    return {"view": "people", "action": "count", "filters": [{"column": "Job title", "op": "contains", "values": ["director"]},
            {"column": "Location", "op": "is_one_of", "values": ["Pune"]}], **more}


def columns(client, p):
    return {c["name"].casefold(): c["name"] for c in client.get(f"/api/projects/{p}/master").json()["columns"]}


def plan_for(w, p, **more):
    """director_pune() with the master's own column names."""
    names = columns(w.admin, p)
    out = director_pune(**more)
    for f in out["filters"]:
        f["column"] = names[f["column"].casefold()]
    return out


def test_off_unless_turned_on(w):
    setup(w)
    assert w.admin.get("/api/config").json()["ask"] is False
    assert post(w.admin, w.p1).status_code == 404


def test_counts_with_the_filters_it_reports(w, on):
    setup(w)
    on(plan_for(w, w.p1))
    r = post(w.admin, w.p1)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["answered"] and d["total"] == 2 and d["message"] == "2 people match." and d["left"] == 49
    assert [f["op"] for f in d["state"]["filters"]] == ["cond", "in"]
    with SessionLocal() as db:
        assert "how many directors" in db.query(AuditLog).filter(AuditLog.action == "Question asked").one().detail


def test_breakdown_and_several_values(w, on):
    setup(w)
    names = columns(w.admin, w.p1)
    on({"view": "people", "action": "breakdown", "group_by": names["location"],
        "filters": [{"column": names["job title"], "op": "contains", "values": ["director", "ceo", "founder"]}]})
    d = post(w.admin, w.p1).json()
    assert d["total"] == 4 and d["breakdown"]["top"][0] == {"v": "Pune", "n": 2}
    assert d["state"]["groups"][0]["join"] == "or"


def test_the_ai_is_sent_category_values_but_no_records(w, on):
    setup(w)
    on(plan_for(w, w.p1))
    post(w.admin, w.p1)
    text = str(on.sent[0])
    assert "Pune" in text and "Director" in text
    for private in ("Asha", "Ravi", "ashafoods", "981234567", "market scan"):
        assert private not in text


def test_permissions(w, on):
    setup(w)
    on(plan_for(w, w.p1))
    assert post(w.outsider, w.p1).status_code == 404
    assert post(w.emp2, w.p1, w.p2).status_code == 404        # one of the projects is not theirs
    assert post(w.emp2, w.p1).json()["total"] == 2
    email = columns(w.admin, w.p1)["email"]
    on({"view": "people", "action": "count", "filters": [{"column": email, "op": "contains", "values": ["ashafoods"]}]})
    r = post(w.emp2, w.p1)
    assert r.status_code == 422 and "hidden" in r.json()["detail"]
    on({"view": "people", "action": "breakdown", "group_by": email})
    assert post(w.emp2, w.p1).status_code == 422
    on({"view": "people", "action": "count", "search": "ashafoods.in"})
    assert post(w.emp2, w.p1).json()["total"] == 0              # hidden text cannot be searched


def test_combined_projects(w, on):
    setup(w)
    setup(w, w.p2)
    on(plan_for(w, w.p1))
    assert post(w.admin, w.p1, w.p2).json()["total"] == 2


def test_never_guesses(w, on):
    setup(w)
    on({"view": "people", "action": "count", "filters": [{"column": "Salary", "op": "contains", "values": ["x"]}]})
    r = post(w.admin, w.p1)
    assert r.status_code == 422 and "Salary" in r.json()["detail"]
    city = columns(w.admin, w.p1)["location"]
    for bad in ({"column": city, "op": "gt", "values": ["3"]}, {"column": city, "op": "contains", "values": []},
                {"column": city, "op": "is_one_of"}):
        on({"view": "people", "action": "count", "filters": [bad]})
        assert post(w.admin, w.p1).status_code == 422, bad
    on({"view": "people", "action": "count", "cannot_answer": "DataHub has no column about interest."})
    d = post(w.admin, w.p1).json()
    assert d["answered"] is False and "interest" in d["message"]


def test_a_sheet_of_companies_is_counted_as_companies(w, on):
    w.upload(w.admin, name="c.xlsx", content=_workbook([("Firms", [["Company Name", "City"], ["Asha Foods", "Pune"], ["Sen Metals", "Delhi"]])]))
    assert w.admin.post(f"/api/projects/{w.p1}/master/rebuild").status_code == 200
    on({"view": "people", "action": "count"})
    assert post(w.admin, w.p1).json()["message"] == "2 companies match."


def test_daily_limit_and_failures(w, on, monkeypatch):
    setup(w)
    monkeypatch.setattr(get_settings(), "ask_daily_limit", 2)

    def boom(*a):
        raise RuntimeError("no network")
    monkeypatch.setattr(ask, "call_model", boom)
    assert post(w.admin, w.p1).status_code == 502
    on(plan_for(w, w.p1))
    assert post(w.admin, w.p1).json()["left"] == 0
    assert post(w.admin, w.p1).status_code == 429


def test_the_bedrock_request_is_well_formed(monkeypatch):
    """Checked against AWS's own description of the call; nothing is sent."""
    import boto3
    monkeypatch.setattr(get_settings(), "ask_model_id", "test-model")
    client = boto3.client("bedrock-runtime", region_name="ap-south-1", aws_access_key_id="x", aws_secret_access_key="x")
    stub = Stubber(client)
    stub.add_response("converse", {"output": {"message": {"role": "assistant", "content": [
        {"toolUse": {"toolUseId": "t1", "name": "plan", "input": {"view": "people", "action": "count"}}}]}},
        "stopReason": "tool_use", "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2}, "metrics": {"latencyMs": 1}},
        {"modelId": "test-model", "system": ANY, "messages": ANY, "inferenceConfig": ANY, "toolConfig": ANY})
    monkeypatch.setattr(boto3, "client", lambda *a, **k: client)
    with stub:
        assert ask.call_model("how many?", {"people": []}, "2026-12-30") == {"view": "people", "action": "count"}
