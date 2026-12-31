"""Outside test mode there is no virus scanner: uploads pass only if that is accepted on purpose."""
import pytest

from app.config import get_settings


@pytest.mark.parametrize("allowed, status", [(False, "rejected"), (True, "ready")])
def test_uploads_without_a_scanner(w, monkeypatch, allowed, status):
    s = get_settings()
    monkeypatch.setattr(s, "test_mode", False)
    monkeypatch.setattr(s, "allow_unscanned_uploads", allowed)
    r = w.upload(w.pm)
    assert r.status_code == 201, r.text
    assert w.pm.get(f"/api/files/{r.json()['id']}").json()["status"] == status
