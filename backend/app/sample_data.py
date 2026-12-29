"""Sample data for the test setup: people, projects, access, folders and generated files.

Everything is made up. Files go through the normal storage and processing steps, so search,
versions and the duplicate checks behave exactly as with real uploads.
"""
import hashlib
import io
import math
import secrets
import struct
import uuid
import wave

from fastapi import HTTPException
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import audit
from .extract import file_type_for
from .models import (AccessRequest, AuditLog, File, FileVersion, Folder, GroupManager, Project, ProjectAccess, ProjectGroup,
                     Tag, User, now)
from .processing import process_file
from .security import hash_password
from .storage import get_storage

PEOPLE = [  # key, name, department, system role
    ("maya", "Maya Fernandes", "Consulting", "manager"),
    ("ravi", "Ravi Menon", "Research", "manager"),
    ("priya", "Priya Nair", "Consulting", "user"),
    ("tom", "Tom Becker", "Consulting", "user"),
    ("sara", "Sara Lindqvist", "Finance", "user"),
    ("leo", "Leo Okafor", "Research", "user"),
]
EMAIL = "{}.sample@example.com"

SURVEY = (
    "Site survey for the harbour expansion. The northern basin will be dredged to a depth of fourteen metres "
    "and the main quay extended by two hundred metres. Work is planned in three stages across eighteen months, "
    "beginning with the survey and environmental review, followed by dredging, and ending with construction of "
    "the new berths and the installation of cranes, lighting and shore power. Sediment samples were taken at "
    "twelve points and show no contamination above the permitted thresholds. The tidal range limits dredging "
    "to two shifts a day during spring tides. Access for heavy vehicles is through the eastern gate only.")
SURVEY_FINAL = SURVEY + " Final version, approved by the steering committee after the December review."
REVIEW = ("Environmental review. The seagrass beds east of the breakwater must not be disturbed. "
          "Turbidity is to be monitored daily during dredging and work paused when limits are exceeded. "
          "Noise restrictions apply between ten at night and six in the morning.")
PROPOSAL = (
    "Proposal for the retail loyalty study. We will interview four hundred shoppers across six stores and "
    "analyse two years of transaction data to understand what drives repeat visits. Deliverables are a "
    "segmentation of members, a test plan for three reward structures, and a forecast of redemption costs. "
    "The study runs for ten weeks and is led by a project manager with two analysts.")
NOTES = (
    "Market notes on stationary battery storage. Lithium iron phosphate now dominates new grid installations "
    "because of cost and cycle life. Sodium ion suppliers are entering pilot production, with the first "
    "commercial cells expected at lower energy density but better cold weather performance. Prices per "
    "kilowatt hour fell again this year and integrators report lead times of five to seven months.")

CONTACTS = [["id", "name", "company", "city", "email"],
            [101, "Ana Ribeiro", "Porto Dredging", "Porto", "ana@portodredging.example"],
            [102, "Ben Castro", "Atlantic Cranes", "Lisbon", "ben@atlanticcranes.example"],
            [103, "Carla Dias", "Faro Marine Survey", "Faro", "carla@faromarine.example"],
            [104, "Duarte Melo", "Quay Electric", "Setubal", "duarte@quayelectric.example"],
            [105, "Eva Santos", "Harbour Authority", "Porto", "eva@harbour.example"]]
# February: Ben moved city (a conflict), two new contacts, one row entered twice (a repeat).
CONTACTS_FEB = [CONTACTS[0], CONTACTS[1], [102, "Ben Castro", "Atlantic Cranes", "Braga", "ben@atlanticcranes.example"],
                CONTACTS[3], CONTACTS[4], CONTACTS[5],
                [106, "Filipe Rocha", "Tagus Concrete", "Lisbon", "filipe@tagusconcrete.example"],
                [107, "Gita Rao", "Shore Power Systems", "Aveiro", "gita@shorepower.example"],
                [107, "Gita Rao", "Shore Power Systems", "Aveiro", "gita@shorepower.example"]]
BUDGET = [["item", "stage", "estimate_eur", "owner"], ["Survey", 1, 180000, "Faro Marine Survey"],
          ["Environmental review", 1, 95000, "Harbour Authority"], ["Dredging", 2, 4200000, "Porto Dredging"],
          ["Quay construction", 3, 7600000, "Tagus Concrete"], ["Cranes", 3, 3100000, "Atlantic Cranes"],
          ["Shore power", 3, 880000, "Quay Electric"]]
SURVEY_RESULTS = [["respondent", "store", "visits_per_month", "member", "satisfaction"]] + [
    [f"R{n:03d}", ["Central", "Riverside", "Airport"][n % 3], 1 + n % 7, "yes" if n % 4 else "no", 3 + n % 3]
    for n in range(1, 41)]
# Contact lists with other column names. Ben and Gita also appear in the harbour project.
STORE_CONTACTS = [["Full name", "Job title", "Organisation", "Phone", "E-mail", "City"],
                  ["Hana Kim", "Store manager", "Central Store", "+44 20 5550 0101", "hana@centralstore.example", "London"],
                  ["Ivo Petrov", "Loyalty lead", "Riverside Store", "+44 20 5550 0102", "ivo@riverside.example", "London"],
                  ["Jo Mbeki", "Data analyst", "Airport Store", "+44 20 5550 0103", "", "Manchester"],
                  ["Ben Castro", "Account manager", "Atlantic Cranes", "+351 21 555 0144", "ben@atlanticcranes.example", "Lisbon"]]
SUPPLIER_CONTACTS = [["First name", "Last name", "Company", "Role", "Country", "Email", "Mobile"],
                     ["Klara", "Voss", "Voltaic Works", "Sales director", "Germany", "klara@voltaic.example", "+49 30 5550 0111"],
                     ["Lars", "Holm", "Nordcell", "Key accounts", "Sweden", "lars@nordcell.example", ""],
                     ["Meera", "Shah", "Sodara", "Founder", "India", "meera@sodara.example", "+91 22 5550 0133"],
                     ["Gita", "Rao", "Shore Power Systems", "Engineer", "Portugal", "gita@shorepower.example", ""]]
SUPPLIERS = [["supplier", "country", "chemistry", "capacity_gwh"], ["Voltaic Works", "Germany", "LFP", 12],
             ["Nordcell", "Sweden", "NMC", 16], ["Sodara", "India", "Sodium ion", 2],
             ["Helios Storage", "Spain", "LFP", 6]]


# ---- generated files ----

def docx(*paragraphs: str) -> bytes:
    from docx import Document
    d = Document()
    for p in paragraphs:
        d.add_paragraph(p)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def xlsx(rows: list[list]) -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def csv_bytes(rows: list[list]) -> bytes:
    return ("\n".join(",".join(str(c) for c in r) for r in rows) + "\n").encode()


def pptx(*slides: tuple[str, str]) -> bytes:
    from pptx import Presentation
    p = Presentation()
    for title, body in slides:
        s = p.slides.add_slide(p.slide_layouts[1])
        s.shapes.title.text = title
        s.placeholders[1].text = body
    buf = io.BytesIO()
    p.save(buf)
    return buf.getvalue()


def pdf(text: str) -> bytes:
    """A minimal one-page PDF with plain text."""
    words, lines, line = text.split(), [], ""
    for w in words:
        if len(line) + len(w) > 80:
            lines.append(line)
            line = ""
        line = (line + " " + w).strip()
    lines.append(line)
    esc = lambda s: s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = "BT /F1 11 Tf 56 780 Td 15 TL " + " ".join(f"({esc(l)}) Tj T*" for l in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
            "/Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def wav(seconds: float = 2.0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"".join(struct.pack("<h", int(6000 * math.sin(2 * math.pi * 440 * i / 8000)))
                               for i in range(int(8000 * seconds))))
    return buf.getvalue()


# ---- loading ----

def _add_file(db: Session, project: Project, folder: Folder | None, uploader: User, name: str, data: bytes,
              tags: tuple[str, ...] = ()) -> File:
    file_id = uuid.uuid4()
    key = f"projects/{project.id}/{file_id}/v1"
    checksum = hashlib.sha256(data).hexdigest()
    get_storage().put(key, io.BytesIO(data))
    f = File(id=file_id, project_id=project.id, folder_id=folder.id if folder else None, name=name,
             file_type=file_type_for(name), size_bytes=len(data), checksum=checksum, storage_key=key,
             uploaded_by=uploader.id)
    db.add(f)
    db.flush()
    db.add(FileVersion(file_id=f.id, version_no=1, storage_key=key, size_bytes=len(data), checksum=checksum,
                       uploaded_by=uploader.id))
    for t in tags:
        tag = db.scalar(select(Tag).where(Tag.name == t)) or Tag(name=t)
        f.tags.append(tag)
    audit.log(db, uploader, "File uploaded", project_id=project.id, file_id=f.id, detail=name)
    db.commit()
    process_file(f.id, quiet=True)  # one at a time, so later files are compared with earlier ones
    return f


PROJECT_NAMES = ("Harbour Expansion (sample)", "Retail Loyalty Study (sample)", "Battery Market Scan (sample)")


def exists(db: Session) -> bool:
    return db.scalar(select(User.id).where(User.email == EMAIL.format("maya"))) is not None


def _remove_projects(db: Session) -> int:
    """Removes the sample projects with everything in them. Other projects and the audit log stay."""
    projects = db.scalars(select(Project).where(Project.name.in_(PROJECT_NAMES))).all()
    storage = get_storage()
    for p in projects:
        for key in db.scalars(select(FileVersion.storage_key).join(File, File.id == FileVersion.file_id)
                              .where(File.project_id == p.id)):
            storage.delete(key)
        db.execute(delete(File).where(File.project_id == p.id))
        db.execute(delete(Project).where(Project.id == p.id))  # access, folders, model and findings go with it
    db.flush()
    db.expire_all()
    return len(projects)


def delete_all(db: Session, admin: User) -> dict:
    """Removes the sample projects, files and the six sample people, and nothing else. Their audit entries go too.
    The two sample groups are removed only if they are empty afterwards. Test setup only."""
    people = db.scalars(select(User).where(User.email.in_([EMAIL.format(k) for k, *_ in PEOPLE]))).all()
    projects = db.scalars(select(Project).where(Project.name.in_(PROJECT_NAMES))).all()
    person_ids, project_ids = [p.id for p in people], [p.id for p in projects]
    file_ids = list(db.scalars(select(File.id).where(File.project_id.in_(project_ids)))) if project_ids else []
    if not people and not projects:
        raise HTTPException(404, "There is no sample data to delete")
    conds = [AuditLog.action.in_(("Sample data loaded", "Sample data reset"))]
    if person_ids:
        conds.append(AuditLog.user_id.in_(person_ids))
    if project_ids:
        conds.append(AuditLog.project_id.in_(project_ids))
    if file_ids:
        conds.append(AuditLog.file_id.in_(file_ids))
    db.execute(delete(AuditLog).where(or_(*conds)))
    removed_projects = _remove_projects(db)
    try:
        with db.begin_nested():
            if person_ids:
                db.execute(delete(User).where(User.id.in_(person_ids)))
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A sample person is used by something that is not sample data (for example, a project you created for them), so nothing was deleted.")
    groups = 0
    for g in db.scalars(select(ProjectGroup).where(ProjectGroup.name.in_(("Consulting", "Research")))):
        if not db.scalar(select(Project.id).where(Project.group_id == g.id).limit(1)) \
                and not db.scalar(select(GroupManager.user_id).where(GroupManager.group_id == g.id).limit(1)):
            db.delete(g)
            groups += 1
    db.flush()
    db.commit()
    return {"projects": removed_projects, "people": len(people), "groups": groups}


def load(db: Session, admin: User, reset: bool = False) -> dict:
    if exists(db) and not reset:
        raise HTTPException(409, "Sample data has already been loaded")
    if reset:
        _remove_projects(db)
    password = secrets.token_urlsafe(9)
    hashed = hash_password(password)

    groups = {}
    for name in ("Consulting", "Research"):
        g = db.scalar(select(ProjectGroup).where(func.lower(ProjectGroup.name) == name.lower()))
        if g is None:
            g = ProjectGroup(name=name)
            db.add(g)
        groups[name] = g
    db.flush()
    u = {}
    for key, name, dept, role in PEOPLE:  # on a reset the same people are reused, with a new password
        person = db.scalar(select(User).where(User.email == EMAIL.format(key))) or User(email=EMAIL.format(key))
        person.name, person.department, person.system_role = name, dept, role
        person.password_hash, person.is_active, person.failed_logins, person.locked_until = hashed, True, 0, None
        db.add(person)
        u[key] = person
    db.flush()
    for who, group in (("maya", "Consulting"), ("ravi", "Research")):
        if db.get(GroupManager, (u[who].id, groups[group].id)) is None:
            db.add(GroupManager(user_id=u[who].id, group_id=groups[group].id))

    def project(name, description, group, creator):
        if db.scalar(select(Project).where(Project.group_id == groups[group].id, Project.name == name, Project.deleted_at.is_(None))):
            raise HTTPException(409, f"A project called “{name}” already exists. Rename it and try again.")
        p = Project(name=name, description=description, group_id=groups[group].id, created_by=creator.id)
        db.add(p)
        db.flush()
        audit.log(db, creator, "Project created", project_id=p.id, detail=name)
        return p

    harbour = project("Harbour Expansion (sample)", "Feasibility and planning for the northern basin.", "Consulting", u["maya"])
    retail = project("Retail Loyalty Study (sample)", "Member research for a grocery chain.", "Consulting", u["maya"])
    battery = project("Battery Market Scan (sample)", "Suppliers and prices for grid storage.", "Research", u["ravi"])

    def grant(p, who, level, by):
        db.add(ProjectAccess(user_id=u[who].id, project_id=p.id, level=level, granted_by=by.id))
        audit.log(db, by, "Access granted", project_id=p.id, detail=f"{u[who].email}: {level}")

    grant(harbour, "priya", "project_manager", u["maya"])
    grant(harbour, "tom", "upload", u["priya"])
    grant(harbour, "sara", "view", u["priya"])
    grant(harbour, "leo", "view", admin)            # set by the administrator: lower roles cannot change it
    grant(retail, "tom", "project_manager", u["maya"])
    grant(retail, "sara", "upload", u["tom"])
    grant(battery, "leo", "project_manager", u["ravi"])
    grant(battery, "priya", "view", u["leo"])
    for who, p, level in (("sara", battery, "view"), ("leo", retail, "upload")):
        db.add(AccessRequest(user_id=u[who].id, project_id=p.id, level=level))
        audit.log(db, u[who], "Access requested", project_id=p.id, detail=level)

    def folder(p, name, parent=None, by="priya"):
        f = Folder(project_id=p.id, name=name, parent_id=parent.id if parent else None, created_by=u[by].id)
        db.add(f)
        db.flush()
        return f

    reports, finance, meetings = folder(harbour, "Reports"), folder(harbour, "Finance"), folder(harbour, "Meetings")
    contacts = folder(harbour, "Contacts", finance)
    fieldwork = folder(retail, "Fieldwork", by="tom")
    db.commit()

    files = [
        (harbour, reports, "tom", "site-survey.docx", docx(SURVEY), ("survey",)),
        (harbour, reports, "priya", "site-survey-final.docx", docx(SURVEY_FINAL), ("survey", "approved")),
        (harbour, reports, "priya", "environmental-review.pdf", pdf(REVIEW), ("environment",)),
        (harbour, reports, "maya", "board-update.pptx", pptx(
            ("Harbour expansion: board update", "Survey complete. Dredging tender opens in February."),
            ("Budget", "Total estimate 16 million euro across three stages."),
            ("Risks", "Seagrass protection, tidal windows, crane delivery lead time.")), ("board",)),
        (harbour, finance, "priya", "budget.xlsx", xlsx(BUDGET), ("budget",)),
        (harbour, contacts, "tom", "contacts-january.csv", csv_bytes(CONTACTS), ("contacts",)),
        (harbour, contacts, "priya", "contacts-february.xlsx", xlsx(CONTACTS_FEB), ("contacts",)),
        (harbour, meetings, "tom", "kickoff-call.wav", wav(), ("meeting",)),
        (harbour, None, "maya", "project-brief.docx", docx(
            "Project brief. The client wants a costed plan for extending the harbour within two years. "
            "Our team delivers the survey, the environmental review, the budget and a tender pack."), ()),
        (retail, None, "tom", "loyalty-proposal.docx", docx(PROPOSAL), ("proposal",)),
        (retail, fieldwork, "sara", "survey-results.xlsx", xlsx(SURVEY_RESULTS), ("survey",)),
        (retail, None, "tom", "pricing-deck.pptx", pptx(
            ("Reward structures to test", "Points, cashback and tiered discounts."),
            ("Timeline", "Ten weeks from kickoff to final report.")), ()),
        (retail, fieldwork, "tom", "store-contacts.xlsx", xlsx(STORE_CONTACTS), ("contacts",)),
        (battery, None, "leo", "supplier-list.csv", csv_bytes(SUPPLIERS), ("suppliers",)),
        (battery, None, "leo", "supplier-contacts.csv", csv_bytes(SUPPLIER_CONTACTS), ("contacts", "suppliers")),
        (battery, None, "leo", "market-notes.docx", docx(NOTES), ("notes",)),
        (battery, None, "ravi", "old-price-list.csv", csv_bytes([["chemistry", "eur_per_kwh"], ["LFP", 95], ["NMC", 118]]), ()),
    ]
    made = [_add_file(db, p, fo, u[who], name, data, tags) for p, fo, who, name, data, tags in files]

    old = made[-1]  # one file in the trash
    old.deleted_at, old.deleted_by = now(), u["ravi"].id
    audit.log(db, u["ravi"], "File moved to trash", project_id=old.project_id, file_id=old.id, detail=old.name)
    audit.log(db, admin, "Sample data reset" if reset else "Sample data loaded")
    db.commit()
    return {"password": password, "projects": 3, "files": len(made),
            "people": [{"name": name, "email": EMAIL.format(key),
                        "role": {"maya": "Manager of Consulting", "ravi": "Manager of Research",
                                 "priya": "Project manager, Harbour Expansion", "tom": "Project manager, Retail Loyalty Study",
                                 "leo": "Project manager, Battery Market Scan", "sara": "Employee"}[key]}
                       for key, name, _, _ in PEOPLE]}
