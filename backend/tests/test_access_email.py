"""Access requests and their answers also go out by email, when email is set up."""
import pytest

from app import mailer
from app.config import get_settings


class FakeSMTP:
    sent: list = []
    broken = False

    def __init__(self, host, port, timeout=None):
        if self.broken:
            raise OSError("network is unreachable")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        pass

    def login(self, user, password):
        pass

    def send_message(self, msg):
        self.sent.append(msg)


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.sent, FakeSMTP.broken = [], False
    s = get_settings()
    monkeypatch.setattr(s, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(s, "smtp_from", "datahub@example.com")
    monkeypatch.setattr(s, "public_url", "https://hub.example.com")
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    return FakeSMTP


def ask(w, reason="Private reason"):
    r = w.outsider.post("/api/access-requests", json={"project_id": w.p1, "level": "view", "reason": reason})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_the_people_who_decide_are_emailed(w, smtp):
    ask(w)
    assert sorted(m["To"] for m in smtp.sent) == ["admin@example.com", "mgr@example.com", "pm@example.com"]
    body = smtp.sent[0].get_content()
    assert "asks for View access to Alpha" in body and "https://hub.example.com/access?project=" in body
    assert "Private reason" not in body


@pytest.mark.parametrize("decision, word", [("approve", "approved"), ("decline", "declined")])
def test_the_person_who_asked_is_emailed_the_answer(w, smtp, decision, word):
    request_id = ask(w)
    smtp.sent.clear()
    assert w.pm.post(f"/api/access-requests/{request_id}/{decision}").status_code == 200
    assert [m["To"] for m in smtp.sent] == ["outsider@example.com"]
    assert word in smtp.sent[0]["Subject"]


def test_switching_off_access_updates_stops_the_email(w, smtp):
    assert w.pm.put("/api/settings/notifications", json={"access": False, "files": True}).status_code == 200
    ask(w)
    assert sorted(m["To"] for m in smtp.sent) == ["admin@example.com", "mgr@example.com"]


def test_a_mail_problem_does_not_stop_the_request(w, smtp):
    smtp.broken = True
    ask(w)
    assert len(w.pm.get("/api/access-requests").json()["to_decide"]) == 1


def test_nothing_is_sent_without_email_set_up(w, monkeypatch):
    monkeypatch.setattr(mailer.smtplib, "SMTP", lambda *a, **k: pytest.fail("no email should be sent"))
    ask(w)


def test_a_name_with_a_line_break_cannot_add_headers(smtp):
    assert mailer.send(["a@example.com"], "DataHub: Eve\r\nBcc: other@example.com asks", "x") == 1
    assert smtp.sent[0]["Bcc"] is None
