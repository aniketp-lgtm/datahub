import io
import os
import tempfile

os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@127.0.0.1:5433/datahub_test")
os.environ["LOCAL_STORAGE_DIR"] = tempfile.mkdtemp(prefix="dh-test-")
os.environ["STORAGE_BACKEND"] = "local"
os.environ["TEST_MODE"] = "true"
os.environ["BOOTSTRAP_ADMIN_EMAIL"] = ""
os.environ["SMTP_HOST"] = ""
os.environ["MASTER_AUTO"] = "false"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.security import hash_password  # noqa: E402

PASSWORD = "correct horse battery"
_HASH = hash_password(PASSWORD)


@pytest.fixture(scope="session", autouse=True)
def schema():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield


@pytest.fixture(autouse=True)
def clean(schema):
    with engine.begin() as conn:
        tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    yield


def client_for(email: str) -> TestClient:
    c = TestClient(app, headers={"X-DataHub": "1"})
    r = c.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return c


def make_user(email: str, role: str = "user", name: str | None = None) -> str:
    with SessionLocal() as db:
        u = User(email=email, name=name or email.split("@")[0].title(), system_role=role, password_hash=_HASH)
        db.add(u)
        db.commit()
        return str(u.id)


def docx_bytes(text_: str) -> bytes:
    from docx import Document
    d = Document()
    d.add_paragraph(text_)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


class World:
    """Admin, two managers (one per group), a PM, two employees, an outsider, and two projects."""

    def __init__(self):
        self.ids = {}
        for key, role in [("admin", "admin"), ("mgr", "manager"), ("mgr2", "manager"), ("pm", "user"),
                          ("emp", "user"), ("emp2", "user"), ("outsider", "user")]:
            self.ids[key] = make_user(f"{key}@example.com", role)
        self.admin = client_for("admin@example.com")
        self.g1 = self.admin.post("/api/admin/groups", json={"name": "Consulting"}).json()["id"]
        self.g2 = self.admin.post("/api/admin/groups", json={"name": "Research"}).json()["id"]
        assert self.admin.patch(f"/api/admin/users/{self.ids['mgr']}", json={"group_ids": [self.g1]}).status_code == 200
        assert self.admin.patch(f"/api/admin/users/{self.ids['mgr2']}", json={"group_ids": [self.g2]}).status_code == 200
        self.p1 = self.admin.post("/api/projects", json={"name": "Alpha", "group_id": self.g1}).json()["id"]
        self.p2 = self.admin.post("/api/projects", json={"name": "Beta", "group_id": self.g2}).json()["id"]
        self.mgr = client_for("mgr@example.com")
        self.mgr2 = client_for("mgr2@example.com")
        # manager makes the PM; PM gives emp Upload; emp2 gets View
        assert self.grant(self.mgr, "pm", "project_manager").status_code == 200
        self.pm = client_for("pm@example.com")
        assert self.grant(self.pm, "emp", "upload").status_code == 200
        assert self.grant(self.pm, "emp2", "view").status_code == 200
        self.emp = client_for("emp@example.com")
        self.emp2 = client_for("emp2@example.com")
        self.outsider = client_for("outsider@example.com")

    def grant(self, client, who: str, level: str, project=None):
        return client.put(f"/api/projects/{project or self.p1}/access/{self.ids[who]}", json={"level": level})

    def revoke(self, client, who: str, project=None):
        return client.delete(f"/api/projects/{project or self.p1}/access/{self.ids[who]}")

    def upload(self, client, name="notes.docx", content=None, project=None, tags=""):
        content = content if content is not None else docx_bytes("Quarterly forecast for the harbour expansion")
        return client.post(f"/api/projects/{project or self.p1}/files", files={"file": (name, content)},
                           data={"tags": tags})


@pytest.fixture
def w():
    return World()
