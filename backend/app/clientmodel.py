"""The client model: reading it (Google Sheets API or a file with the same layout), validating it,
comparing versions, and using it to map and check uploaded spreadsheets."""
import io
import json
import re
import uuid
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import ColumnAlias, File, FileMapping, ModelVersion, now
from .rows import display, norm, parse_sheets
from .storage import get_storage

TAB = "Variables"
COLUMNS = ["variable", "label", "type", "unit", "required", "allowed values", "min", "max", "key", "aliases",
           "description"]
TYPES = ("text", "number", "integer", "date", "yes/no", "choice")
_YES, _NO = {"yes", "y", "true", "1", "x"}, {"no", "n", "false", "0", ""}
_SHEET_ID = re.compile(r"/spreadsheets/d/([A-Za-z0-9_-]{20,})")
SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"


# ---- Google Sheets API (read-only) ----

def service_account_email() -> str | None:
    raw = get_settings().google_service_account_json
    if not raw:
        return None
    try:
        return json.loads(raw).get("client_email")
    except ValueError:
        return None


def sheet_id_from(url: str) -> str:
    m = _SHEET_ID.search(url)
    if not m:
        raise HTTPException(400, "That does not look like a Google Sheets link. Copy the address of the sheet "
                                 "from your browser (it contains /spreadsheets/d/…).")
    return m.group(1)


def google_problem(r, email: str, role: str) -> str | None:
    """Turns a refusal from Google into plain words, using the reason Google itself gives."""
    if r.status_code < 400:
        return None
    try:
        err = r.json().get("error", {})
    except ValueError:
        err = {}
    text = str(err.get("message", ""))
    reasons = {d.get("reason") for d in err.get("details", []) if isinstance(d, dict)}
    if "SERVICE_DISABLED" in reasons or "has not been used in project" in text or "is disabled" in text:
        return ("The Google Sheets API is not switched on in the Google Cloud project of the service account. "
                "In Google Cloud, open that project, search for “Google Sheets API” and press Enable. "
                "Then wait a few minutes and try again.")
    if "not supported for this document" in text:
        return ("This file is still in Excel format. Open it in Google Sheets and choose File → Save as Google "
                "Sheets, then use the link of the new sheet.")
    if r.status_code == 403:
        return (f"Google refused access to this sheet. Check that it is shared with {email} as {role}, and that "
                f"the link is the sheet you shared. Google said: {text[:200] or 'no reason given'}")
    if r.status_code == 404:
        return "Google could not find this sheet. Check the link."
    if r.status_code == 429:
        return "Google is limiting requests right now. Try again in a minute."
    return f"Google Sheets answered with an error ({r.status_code}): {text[:200]}"


def google_failure(exc: Exception) -> str:
    if type(exc).__name__ == "RefreshError":
        return ("Google rejected the service account key. Check that GOOGLE_SERVICE_ACCOUNT_JSON holds the whole "
                "key file and that the key was not deleted in Google Cloud.")
    return f"Google Sheets could not be reached ({type(exc).__name__})."


def fetch_google(sheet_id: str) -> list[list]:
    """Reads the Variables tab. DataHub can only read; it never writes to the model sheet."""
    email = service_account_email()
    if not email:
        raise HTTPException(409, "Google Sheets is not connected on this site yet (GOOGLE_SERVICE_ACCOUNT_JSON "
                                 "is not set). You can upload the model as a file instead.")
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account
    creds = service_account.Credentials.from_service_account_info(
        json.loads(get_settings().google_service_account_json), scopes=[SCOPE])
    url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/{TAB}"
    try:
        r = AuthorizedSession(creds).get(url, params={"valueRenderOption": "UNFORMATTED_VALUE",
                                                      "dateTimeRenderOption": "FORMATTED_STRING"}, timeout=20)
    except Exception as exc:
        raise HTTPException(502, google_failure(exc))
    if r.status_code == 400 and "Unable to parse range" in r.text:
        raise HTTPException(409, f"The sheet has no tab called “{TAB}”.")
    problem = google_problem(r, email, "a Viewer")
    if problem:
        raise HTTPException(409, problem)
    return r.json().get("values", [])


def table_from_file(filename: str, data: bytes) -> list[list]:
    """The same layout from an .xlsx or .csv file: the tab called Variables, or else the first tab."""
    try:
        sheets = parse_sheets(filename, data)
    except Exception:
        raise HTTPException(400, "This file could not be read as a spreadsheet")
    if not sheets:
        raise HTTPException(400, "The file has no rows")
    s = next((x for x in sheets if norm(x.name) == norm(TAB)), sheets[0])
    return [s.headers] + [cells for _, cells in s.rows]


# ---- reading and validating the model ----

def _number(text: str) -> float | None:
    try:
        return float(text.replace(",", "").replace(" ", ""))
    except ValueError:
        return None


def parse_model(table: list[list]) -> tuple[list[dict], list[str]]:
    """Turns the Variables table into a list of variables plus a list of problems, in plain words."""
    rows = [[display(c) for c in r] for r in table]
    rows = [r for r in rows if any(r)]
    if not rows:
        return [], [f"The “{TAB}” tab is empty."]
    header = [norm(h) for h in rows[0]]
    if "variable" not in header:
        return [], ["The first row must contain the column names, including “variable”. "
                    "Download the template to see the layout."]
    col = {name: header.index(name) for name in COLUMNS if name in header}
    get = lambda r, name: (r[col[name]] if name in col and col[name] < len(r) else "").strip()
    variables, errors, seen, names_used = [], [], {}, {}
    for n, r in enumerate(rows[1:], start=2):
        name = get(r, "variable")
        if not name:
            errors.append(f"Row {n}: the variable has no name.")
            continue
        where = f"Row {n} ({name})"
        if norm(name) in seen:
            errors.append(f"{where}: the name is already used in row {seen[norm(name)]}.")
            continue
        seen[norm(name)] = n
        vtype = norm(get(r, "type")) or "text"
        if vtype not in TYPES:
            errors.append(f"{where}: type “{get(r, 'type')}” is not known. Use one of: {', '.join(TYPES)}.")
            vtype = None
        allowed = [a.strip() for a in get(r, "allowed values").split(",") if a.strip()]
        if vtype == "choice" and not allowed:
            errors.append(f"{where}: a choice needs a list of allowed values.")
        lo, hi = get(r, "min"), get(r, "max")
        lo_n, hi_n = (_number(lo) if lo else None), (_number(hi) if hi else None)
        if (lo and lo_n is None) or (hi and hi_n is None):
            errors.append(f"{where}: min and max must be numbers.")
        elif lo_n is not None and hi_n is not None and lo_n > hi_n:
            errors.append(f"{where}: min is larger than max.")
        if (lo or hi) and vtype not in ("number", "integer", None):
            errors.append(f"{where}: min and max only apply to number and integer variables.")
        aliases = [a.strip() for a in get(r, "aliases").split(",") if a.strip()]
        label = get(r, "label")
        for used in {norm(x) for x in [name, label, *aliases] if x}:
            if used in names_used and names_used[used] != name:
                errors.append(f"{where}: “{used}” is also a name, label or alias of “{names_used[used]}”.")
            names_used[used] = name
        variables.append({"name": name, "label": label, "type": vtype or "text", "unit": get(r, "unit"),
                          "required": norm(get(r, "required")) in _YES, "allowed": allowed,
                          "min": lo_n, "max": hi_n, "key": norm(get(r, "key")) in _YES,
                          "aliases": aliases, "description": get(r, "description")})
    if not variables and not errors:
        errors.append("The model has no variables yet.")
    return variables, errors


FIELDS = {"label": "label", "type": "type", "unit": "unit", "required": "required", "allowed": "allowed values",
          "min": "min", "max": "max", "key": "key", "aliases": "aliases", "description": "description"}


def diff(old: list[dict], new: list[dict]) -> dict:
    a, b = {norm(v["name"]): v for v in old}, {norm(v["name"]): v for v in new}
    changed = []
    for k in a.keys() & b.keys():
        fields = [{"field": label, "from": a[k].get(f), "to": b[k].get(f)} for f, label in FIELDS.items()
                  if a[k].get(f) != b[k].get(f)]
        if fields:
            changed.append({"name": b[k]["name"], "fields": fields})
    return {"added": [b[k]["name"] for k in b.keys() - a.keys()],
            "removed": [a[k]["name"] for k in a.keys() - b.keys()],
            "changed": sorted(changed, key=lambda c: c["name"])}


def current(db: Session, project_id: uuid.UUID) -> ModelVersion | None:
    return db.scalar(select(ModelVersion).where(ModelVersion.project_id == project_id,
                                                ModelVersion.status == "published")
                     .order_by(ModelVersion.version_no.desc()).limit(1))


# ---- mapping spreadsheets to the model and checking the values ----

_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d", "%d %b %Y", "%d %B %Y",
                 "%Y-%m-%d %H:%M:%S")


def _is_date(text: str) -> bool:
    for fmt in _DATE_FORMATS:
        try:
            datetime.strptime(text, fmt)
            return True
        except ValueError:
            pass
    return False


def problem_with(v: dict, text: str) -> str | None:
    """Why a value breaks the variable's rules, or None when it is fine."""
    if text == "":
        return "missing" if v["required"] else None
    t = v["type"]
    if t in ("number", "integer"):
        n = _number(text)
        if n is None:
            return "not a number"
        if t == "integer" and not n.is_integer():
            return "not a whole number"
        if v["min"] is not None and n < v["min"]:
            return f"below the minimum ({v['min']:g})"
        if v["max"] is not None and n > v["max"]:
            return f"above the maximum ({v['max']:g})"
    elif t == "date" and not _is_date(text):
        return "not a date"
    elif t == "yes/no" and norm(text) not in _YES | _NO:
        return "not yes or no"
    elif t == "choice" and norm(text) not in {norm(a) for a in v["allowed"]}:
        return "not one of the allowed values"
    return None


def _lookup(variables: list[dict], learned: dict[str, str | None]) -> dict[str, tuple[str | None, str]]:
    """Column name (normalised) -> (variable name or None for 'not part of the model', how it was matched)."""
    out = {}
    for v in variables:
        for a in v["aliases"]:
            out[norm(a)] = (v["name"], "alias")
    for v in variables:
        if v["label"]:
            out[norm(v["label"])] = (v["name"], "label")
    for v in variables:
        out[norm(v["name"])] = (v["name"], "name")
    names = {v["name"] for v in variables}
    for column, variable in learned.items():  # a person's earlier choice wins
        if variable is None or variable in names:
            out[column] = (variable, "remembered")
    return out


def map_file(db: Session, f: File, data: bytes | None = None) -> None:
    """(Re)computes the mapping of one spreadsheet. Without a published model there is nothing to map."""
    db.execute(delete(FileMapping).where(FileMapping.file_id == f.id))
    model = current(db, f.project_id)
    if model is None or f.file_type != "spreadsheet" or f.status != "ready" or f.deleted_at is not None:
        return
    try:
        if data is None:
            with get_storage().open(f.storage_key) as src:
                data = src.read()
        sheets = parse_sheets(f.name, data)
    except Exception:
        return
    variables = {v["name"]: v for v in model.variables}
    learned = dict(db.execute(select(ColumnAlias.column_norm, ColumnAlias.variable)
                              .where(ColumnAlias.project_id == f.project_id)).all())
    lookup = _lookup(model.variables, learned)
    out, unmapped, problems = [], 0, 0
    for s in sheets:
        columns, used = [], set()
        for i, header in enumerate(s.headers):
            variable, how = lookup.get(s.norm_headers[i], ("", "none"))
            if variable and variable in used:  # two columns for one variable: the second needs a person
                variable, how = "", "none"
            if variable:
                used.add(variable)
            entry = {"column": header, "variable": variable, "how": how}
            if how == "none":
                unmapped += 1
                entry["samples"] = [c for c in dict.fromkeys(cells[i] for _, cells in s.rows[:200]) if c][:3]
            columns.append(entry)
        issues = []
        for i, c in enumerate(columns):
            if not c["variable"]:
                continue
            v, found = variables[c["variable"]], {}
            for row_no, cells in s.rows:
                why = problem_with(v, cells[i])
                if why:
                    kind = found.setdefault(why, {"count": 0, "examples": []})
                    kind["count"] += 1
                    if len(kind["examples"]) < 3:
                        kind["examples"].append({"row": row_no, "value": cells[i][:80]})
            for why, k in found.items():
                issues.append({"variable": v["name"], "column": c["column"], "problem": why, **k})
                problems += k["count"]
        missing = [v["name"] for v in model.variables if v["required"] and v["name"] not in used]
        problems += len(missing)
        out.append({"sheet": s.name, "rows": len(s.rows), "columns": columns, "issues": issues,
                    "missing_required": missing})
    db.add(FileMapping(file_id=f.id, project_id=f.project_id, model_version_no=model.version_no,
                       status="needs_review" if unmapped else "mapped", unmapped=unmapped, problems=problems,
                       detail={"sheets": out}, updated_at=now()))


def remap_project(project_id: uuid.UUID) -> None:
    """After a new model version or a new remembered column: every spreadsheet of the project is checked again."""
    from .db import SessionLocal
    with SessionLocal() as db:
        files = db.scalars(select(File).where(File.project_id == project_id, File.file_type == "spreadsheet",
                                              File.status == "ready", File.deleted_at.is_(None))
                           .order_by(File.updated_at.desc()).limit(300)).all()
        for f in files:
            map_file(db, f)
            db.commit()


def template_xlsx() -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = TAB
    ws.append(COLUMNS)
    for c in ws[1]:
        c.font = Font(bold=True)
    for row in [
        ["contact_id", "Contact ID", "integer", "", "yes", "", 1, "", "yes", "id", "Unique number of the contact"],
        ["name", "Full name", "text", "", "yes", "", "", "", "", "contact name", ""],
        ["company", "Company", "text", "", "yes", "", "", "", "", "organisation, organization", ""],
        ["city", "City", "text", "", "", "", "", "", "", "town", ""],
        ["email", "Email", "text", "", "", "", "", "", "", "e-mail, email address", ""],
        ["status", "Status", "choice", "", "", "active, inactive", "", "", "", "", "Whether we still work with them"],
        ["contract_value", "Contract value", "number", "EUR", "", "", 0, 10000000, "", "value", ""],
        ["signed_on", "Signed on", "date", "", "", "", "", "", "", "date signed", ""],
    ]:
        ws.append(row)
    for letter, width in zip("ABCDEFGHIJK", (18, 18, 10, 8, 10, 22, 8, 12, 6, 28, 36)):
        ws.column_dimensions[letter].width = width
    help_ws = wb.create_sheet("How to fill this in")
    for line in [
        ["One row per variable, on the tab called Variables. Do not rename that tab or the column names."],
        ["variable: the name of the variable. Must be unique."],
        ["label: a friendlier name. Columns with this name are matched too."],
        ["type: text, number, integer, date, yes/no or choice."],
        ["unit: for information, for example EUR or kg."],
        ["required: yes if every row must have a value."],
        ["allowed values: for type choice, the values separated by commas."],
        ["min / max: for number and integer."],
        ["key: yes for the variable that identifies a record (for example an ID)."],
        ["aliases: other column names that mean the same, separated by commas."],
        ["description: for people; not used by DataHub."],
    ]:
        help_ws.append(line)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
