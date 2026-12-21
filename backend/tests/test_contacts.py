"""Common contacts are read from spreadsheets and shown only for projects the user can see."""
from app import contacts as lib
from tests.test_duplicates import xlsx

PEOPLE = b"Full name,Company,E-mail,Phone,City\nAda Lovelace,Engines Ltd,ada@engines.example,+44 20 5550 0001,London\nBen Ode,Quay Co,,+351 21 555 0144,Porto\nNo Details,Quay Co,,,Faro\n"


def names(client, extra=""):
    return [c["name"] for c in client.get("/api/contacts" + extra).json()["items"]]


def test_columns_are_recognised():
    assert lib.columns(["supplier", "country", "capacity"]) is None            # no person, no contact details
    assert lib.columns(["name", "city"]) is None                               # a name alone is not a contact
    assert lib.columns(["Company name", "Email"]) is None                      # a company is not a person
    cols = lib.columns(["First Name", "Surname", "Organisation", "Job Title", "E-mail address", "Mobile no."])
    assert {k: v for k, v in cols.items()} == {"first": [0], "last": [1], "company": [2], "title": [3], "email": [4], "phone": [5]}


def test_contacts_are_read_and_follow_access(w):
    assert w.upload(w.emp, name="people.csv", content=PEOPLE).status_code == 201
    assert names(w.emp) == ["Ada Lovelace", "Ben Ode"]                         # the row without email or phone is skipped
    assert names(w.emp2) == ["Ada Lovelace", "Ben Ode"]                        # view access is enough
    assert names(w.outsider) == [] and w.outsider.get("/api/contacts").json()["facets"]["projects"] == []
    ada = w.emp.get("/api/contacts?q=engines").json()["items"][0]
    assert ada["email"] == "a•••@engines.example" and ada["location"] == "London"           # masked in the list
    assert w.emp.post("/api/contacts/reveal", json={"key": ada["key"]}).json()["email"] == "ada@engines.example"
    assert ada["sources"][0]["project"]["name"] == "Alpha" and ada["sources"][0]["file"]["name"] == "people.csv"
    assert names(w.emp, "?has=email") == ["Ada Lovelace"] and names(w.emp, "?company=quay co") == ["Ben Ode"]
    assert names(w.emp, "?sort=name&order=desc") == ["Ben Ode", "Ada Lovelace"]
    w.revoke(w.pm, "emp2")
    assert names(w.emp2) == []                                                 # access removed: contacts gone at once
    assert "Contacts read" in [i["action"] for i in w.admin.get("/api/audit").json()["items"]]


def test_same_person_in_two_projects_is_listed_once(w):
    w.upload(w.emp, name="people.csv", content=PEOPLE)
    other = xlsx([["Name", "Employer", "Email", "Town"], ["Ada Lovelace", "Engines Ltd", "ADA@engines.example", "Leeds"],
                  ["Cy Young", "Hill Co", "cy@hill.example", "York"]])
    assert w.upload(w.mgr2, name="list.xlsx", content=other, project=w.p2).status_code == 201
    assert names(w.emp) == ["Ada Lovelace", "Ben Ode"]                         # emp cannot see Beta
    ada = next(c for c in w.emp.get("/api/contacts").json()["items"] if c["name"] == "Ada Lovelace")
    assert len(ada["sources"]) == 1 and ada["also"] == {}                      # nothing leaks from the other project
    everything = w.admin.get("/api/contacts").json()
    assert [c["name"] for c in everything["items"]] == ["Ada Lovelace", "Ben Ode", "Cy Young"]
    ada = everything["items"][0]
    assert sorted(s["project"]["name"] for s in ada["sources"]) == ["Alpha", "Beta"]
    assert ada["location"] == "Leeds" and ada["also"] == {"location": ["London"]} and ada["phone"].endswith("001") and "5550" not in ada["phone"]
    assert names(w.admin, "?shared=true") == ["Ada Lovelace"]
    assert names(w.admin, f"?project_id={w.p2}") == ["Ada Lovelace", "Cy Young"]
    assert [p["name"] for p in everything["facets"]["projects"]] == ["Alpha", "Beta"]


def test_contacts_follow_the_file(w):
    fid = w.upload(w.emp, name="people.csv", content=PEOPLE).json()["id"]
    newer = b"Full name,Company,E-mail\nDee Dee,New Co,dee@new.example\n"
    assert w.emp.post(f"/api/files/{fid}/versions", files={"file": ("people.csv", newer)}).status_code in (200, 201)
    assert names(w.emp) == ["Dee Dee"]                                         # a new version replaces them
    assert w.emp.delete(f"/api/files/{fid}").status_code == 200
    assert names(w.emp) == []                                                  # in the trash: hidden
    assert w.emp.post(f"/api/files/{fid}/restore").status_code == 200
    assert names(w.emp) == ["Dee Dee"]
    w.emp.delete(f"/api/files/{fid}")
    assert w.admin.delete(f"/api/files/{fid}/purge").status_code == 200
    assert names(w.admin) == []


def _ada(client, **kw):
    return next(c for c in client.get("/api/contacts").json()["items"] if c["name"] == "Ada Lovelace")


def test_details_are_masked_and_revealing_is_limited_and_logged(w):
    w.upload(w.emp, name="people.csv", content=PEOPLE)
    for client in (w.emp, w.emp2, w.admin):
        ada = _ada(client)
        assert "ada@" not in str(ada) and "5550" not in str(ada) and ada["has_email"]
    # View-only people cannot reveal and cannot find a person by email or phone
    assert _ada(w.emp2)["can_reveal"] is False and _ada(w.emp)["can_reveal"] is True
    ada_key = _ada(w.emp)["key"]
    assert w.emp2.post("/api/contacts/reveal", json={"key": ada_key}).status_code == 403
    assert w.outsider.post("/api/contacts/reveal", json={"key": ada_key}).status_code == 404
    assert names(w.emp2, "?q=ada@engines.example") == [] and names(w.emp, "?q=ada@engines.example") == ["Ada Lovelace"]
    assert names(w.emp2, "?q=5550") == [] and names(w.emp, "?q=5550") == ["Ada Lovelace"]
    r = w.emp.post("/api/contacts/reveal", json={"key": ada_key}).json()
    assert r["email"] == "ada@engines.example" and r["phone"] == "+44 20 5550 0001"
    log = [i for i in w.admin.get("/api/audit").json()["items"] if i["action"] == "Contact details viewed"]
    assert len(log) == 1 and log[0]["user"] == "Emp" and "ada@" not in str(log[0])


def test_removed_people_are_not_read_in_again(w):
    w.upload(w.emp, name="people.csv", content=PEOPLE)
    key = _ada(w.emp)["key"]
    assert w.emp.post("/api/contacts/remove", json={"key": key}).status_code == 403
    assert w.mgr.post("/api/contacts/remove", json={"key": key}).status_code == 403
    assert w.admin.post("/api/contacts/remove", json={"key": key, "reason": "Asked to be removed"}).status_code == 200
    assert names(w.emp) == ["Ben Ode"]
    # the same file again (a new version) does not bring her back, nor does the same email in another file
    w.upload(w.emp, name="people.csv", content=PEOPLE + b"Ada L,Engines,ADA@engines.example,,Leeds\n")
    assert "Ada Lovelace" not in names(w.emp) and "Ada L" not in names(w.emp)
    listed = w.admin.get("/api/contacts/removed").json()
    assert len(listed) == 1 and listed[0]["label"].startswith("A.L.") and "ada@engines.example" not in str(listed)
    assert w.emp.get("/api/contacts/removed").status_code == 403
    # allowed back: she reappears at once
    assert w.admin.post(f"/api/contacts/removed/{listed[0]['id']}/restore").status_code == 200
    assert "Ada Lovelace" in names(w.emp)
    assert w.admin.get("/api/contacts/removed").json() == []


def test_erasing_an_account_also_keeps_the_person_out_of_contacts(w):
    w.upload(w.emp, name="people.csv", content=b"Name,Email\nEmp Person,emp@example.com\n")
    assert names(w.admin) == ["Emp Person"]
    from app import privacy
    from app.db import SessionLocal
    from app.models import User
    with SessionLocal() as db:
        privacy.erase(db, db.get(User, w.ids["emp"]), None)
        db.commit()
    assert names(w.admin) == []
    w.upload(w.pm, name="again.csv", content=b"Name,Email\nEmp Person,emp@example.com\n")
    assert names(w.admin) == []
