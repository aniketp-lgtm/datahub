import json

import pytest
from botocore.stub import ANY, Stubber

from app import assistant
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditLog
from tests.helpers import _workbook

HEAD = ["Name", "Company Name", "Job Title", "City", "Email", "Phone"]
ROWS = [["Asha Rao", "Asha Foods", "Director", "Pune", "asha@ashafoods.in", "9812345670"],
        ["Ravi Sen", "Sen Metals", "CEO", "Delhi", "ravi@senmetals.in", "9812345671"],
        ["Meera Das", "Das Retail", "Director", "Pune", "meera@dasretail.in", "9812345672"]]


@pytest.fixture
def on(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "ask_enabled", True)
    monkeypatch.setattr(s, "ask_model_id", "test-model")

    def script(*calls):
        """A stand-in model: asks for these tools one after another, then answers. Keeps what it was given."""
        seen = {"results": [], "system": ""}
        queue = list(calls)

        def fake(system, messages):
            seen["system"] = system
            last = messages[-1]["content"]
            seen["results"] += [(r["toolResult"]["status"], r["toolResult"]["content"][0]["text"]) for r in last if "toolResult" in r]
            if queue:
                name, args = queue.pop(0)
                return {"stopReason": "tool_use", "output": {"message": {"role": "assistant", "content": [
                    {"toolUse": {"toolUseId": f"t{len(queue)}", "name": name, "input": args}}]}}}
            return {"stopReason": "end_turn", "output": {"message": {"role": "assistant", "content": [{"text": "Done."}]}}}
        monkeypatch.setattr(assistant, "converse", fake)
        return seen
    return script


def setup(w, project=None):
    p = project or w.p1
    w.upload(w.admin, project=p, name="a.xlsx", content=_workbook([("Outreach", [HEAD, *ROWS])]))
    assert w.admin.post(f"/api/projects/{p}/master/rebuild").status_code == 200


def chat(client, text="how many directors"):
    return client.post("/api/assistant/chat", json={"messages": [{"role": "user", "text": text}]})


def test_off_unless_turned_on(w):
    assert w.admin.get("/api/config").json()["assistant"] is False
    assert chat(w.admin).status_code == 404


def test_searches_the_records_and_hides_contacts_even_from_an_administrator(w, on):
    setup(w)
    seen = on(("overview", {}), ("records", {"projects": [w.p1], "group_by": "Location",
                                            "filters": [{"column": "Job title", "op": "contains", "values": ["director"]}]}))
    d = chat(w.admin).json()
    assert d["reply"] == "Done." and d["looked_up"] == ["Looked at your projects", "Searched the records"] and d["left"] == 49
    status, text = seen["results"][1]
    found = json.loads(text)
    assert status == "success" and found["total"] == 2 and found["group_by"]["most_common"] == [{"v": "Pune", "n": 2}]
    assert "Asha Rao" in text and "asha@ashafoods.in" not in text and "9812345670" not in text
    assert "Administrator" in seen["system"]
    with SessionLocal() as db:
        assert db.query(AuditLog).filter(AuditLog.action == "Question asked").one().detail == "how many directors"


def test_only_what_the_person_may_see(w, on):
    setup(w)
    setup(w, w.p2)
    calls = (("overview", {}), ("records", {"projects": [w.p2]}), ("records", {"projects": [w.p1, w.p2]}),
             ("activity", {}), ("dashboard", {}), ("users", {}), ("project_members", {"project": w.p1}),
             ("records", {"projects": [w.p1], "filters": [{"column": "Email", "op": "contains", "values": ["ashafoods"]}]}),
             ("find_files", {"words": "Asha"}))
    seen = on(*calls[:5])                          # a model gets six rounds, so the calls go in two chats
    chat(w.emp2)                                   # view only, on Alpha
    assert "Alpha" in seen["results"][0][1] and "Beta" not in seen["results"][0][1]
    assert [s for s, _ in seen["results"][1:]] == ["error"] * 4
    seen = on(*calls[5:8])
    chat(w.emp2)
    assert [s for s, _ in seen["results"]] == ["error"] * 3
    seen = on(*calls[3:7])
    chat(w.pm)                                     # project manager of Alpha
    assert [s for s, _ in seen["results"]] == ["success", "success", "error", "success"]
    assert "Beta" not in "".join(t for _, t in seen["results"])
    seen = on(("users", {}))
    chat(w.admin)
    assert seen["results"][0][0] == "success" and "@example.com" not in seen["results"][0][1]
    seen = on(("find_files", {}))
    chat(w.outsider)
    assert json.loads(seen["results"][0][1])["total"] == 0


def test_documents(w, on):
    r = w.upload(w.admin, name="notes.docx")
    fid = r.json()["id"]
    seen = on(("find_files", {"words": "harbour"}), ("read_file", {"file_id": fid}))
    chat(w.admin)
    assert "harbour expansion" in seen["results"][0][1] and "harbour expansion" in seen["results"][1][1]
    seen = on(("read_file", {"file_id": fid}), ("read_file", {"file_id": "nonsense"}), ("delete_everything", {}))
    chat(w.outsider)
    assert [s for s, _ in seen["results"]] == ["error"] * 3


def test_limits_and_failures(w, on, monkeypatch):
    on()
    monkeypatch.setattr(get_settings(), "ask_daily_limit", 2)
    seen_calls = []

    def boom(*a):
        seen_calls.append(1)
        raise RuntimeError("no network")
    monkeypatch.setattr(assistant, "converse", boom)
    assert chat(w.admin).status_code == 502
    assert chat(w.admin, "x" * 1001).status_code == 422
    on()
    assert chat(w.admin).json()["left"] == 0
    assert chat(w.admin).status_code == 429


def test_history_takes_turns():
    history = [{"role": "assistant", "text": "hi"}, {"role": "user", "text": "a"}, {"role": "user", "text": "b"},
               {"role": "assistant", "text": "c"}, {"role": "user", "text": "d"}]
    assert [(m["role"], m["content"][0]["text"]) for m in assistant.turns(history)] == [("user", "a\nb"), ("assistant", "c"), ("user", "d")]


def test_the_bedrock_request_is_well_formed(monkeypatch):
    """Checked against AWS's own description of the call; nothing is sent."""
    import boto3
    monkeypatch.setattr(get_settings(), "ask_model_id", "test-model")
    client = boto3.client("bedrock-runtime", region_name="ap-south-1", aws_access_key_id="x", aws_secret_access_key="x")
    stub = Stubber(client)
    stub.add_response("converse", {"output": {"message": {"role": "assistant", "content": [{"text": "ok"}]}}, "stopReason": "end_turn",
                                   "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2}, "metrics": {"latencyMs": 1}},
                      {"modelId": "test-model", "system": ANY, "messages": ANY, "inferenceConfig": ANY, "toolConfig": ANY})
    monkeypatch.setattr(boto3, "client", lambda *a, **k: client)
    with stub:
        assert assistant.converse("be brief", assistant.turns([{"role": "user", "text": "hi"}]))["stopReason"] == "end_turn"
