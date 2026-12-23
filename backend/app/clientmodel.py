"""The client model: reading it (Google Sheets API or a file with the same layout), validating it,
comparing versions, and using it to map and check uploaded spreadsheets."""
import io
import json
import re
import uuid
from datetime import datetime
from difflib import SequenceMatcher

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import ColumnAlias, File, FileMapping, ModelVersion, now
from .rows import _ID_NAME as _ID
from .rows import Table, _build, display, norm, parse_sheets
from .storage import get_storage

TAB = "Variables"
MAX_TABS = 30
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


def fetch_google(sheet_id: str) -> list[tuple[str, list[list]]]:
    """Reads every tab of the sheet. DataHub can only read; it never writes to the model sheet."""
    email = service_account_email()
    if not email:
        raise HTTPException(409, "Google Sheets is not connected on this site yet (GOOGLE_SERVICE_ACCOUNT_JSON "
                                 "is not set). You can upload the model as a file instead.")
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account
    creds = service_account.Credentials.from_service_account_info(
        json.loads(get_settings().google_service_account_json), scopes=[SCOPE])
    base = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}"
    try:
        session = AuthorizedSession(creds)
        meta = session.get(base, params={"fields": "sheets.properties.title"}, timeout=20)
        problem = google_problem(meta, email, "a Viewer")
        if problem:
            raise HTTPException(409, problem)
        titles = [t["properties"]["title"] for t in meta.json().get("sheets", [])][:MAX_TABS]
        if not titles:
            return []
        r = session.get(f"{base}/values:batchGet", params={
            "ranges": ["'" + t.replace("'", "''") + "'" for t in titles], "valueRenderOption": "UNFORMATTED_VALUE",
            "dateTimeRenderOption": "FORMATTED_STRING"}, timeout=40)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, google_failure(exc))
    problem = google_problem(r, email, "a Viewer")
    if problem:
        raise HTTPException(409, problem)
    tabs = []
    for t, v in zip(titles, r.json().get("valueRanges", [])):
        sheet = _build(t, enumerate(v.get("values", []), start=1))  # finds the header row like an uploaded file does
        if sheet is not None:
            tabs.append((t, _table(sheet)))
    return tabs


def _table(sheet) -> Table:
    t = Table([sheet.headers] + [cells for _, cells in sheet.rows])
    t.groups = sheet.groups
    return t


def tabs_from_file(filename: str, data: bytes) -> list[tuple[str, list[list]]]:
    """Every tab of an .xlsx (or the one sheet of a .csv) as a table: header row first."""
    try:
        sheets = parse_sheets(filename, data)
    except Exception:
        raise HTTPException(400, "This file could not be read as a spreadsheet")
    if not sheets:
        raise HTTPException(400, "The file has no rows")
    return [(x.name, _table(x)) for x in sheets[:MAX_TABS]]


def table_from_file(filename: str, data: bytes) -> list[list]:
    """The tab called Variables, or else the first tab (kept for the template layout)."""
    tabs = tabs_from_file(filename, data)
    return next((t for n, t in tabs if norm(n) == norm(TAB)), tabs[0][1])


# ---- reading and validating the model ----

def _number(text: str) -> float | None:
    try:
        return float(text.replace(",", "").replace(" ", ""))
    except ValueError:
        return None


TYPE_WORDS = {"string": "text", "str": "text", "varchar": "text", "free text": "text", "alphanumeric": "text",
              "float": "number", "numeric": "number", "double": "number", "currency": "number", "percentage": "number",
              "percent": "number", "amount": "number", "int": "integer", "whole number": "integer", "count": "integer",
              "bool": "yes/no", "boolean": "yes/no", "yes-no": "yes/no", "yes / no": "yes/no", "yesno": "yes/no",
              "datetime": "date", "timestamp": "date", "enum": "choice", "list": "choice", "dropdown": "choice",
              "category": "choice", "categorical": "choice", "select": "choice"}
HEADER_WORDS = {
    "variable": ("variable name", "field", "field name", "column", "column name", "attribute", "parameter"),
    "label": ("display name", "title"), "type": ("data type", "datatype", "field type", "format"),
    "unit": ("units", "uom"), "required": ("mandatory", "is required"), "allowed values": (
        "options", "allowed", "valid values", "possible values", "choices", "categories", "values"),
    "min": ("minimum",), "max": ("maximum",), "key": ("identifier", "is key", "primary key"),
    "aliases": ("synonyms", "also known as", "alternative names", "other names"),
    "description": ("definition", "notes", "comment", "comments", "meaning")}
_CANON = {w: k for k, ws in HEADER_WORDS.items() for w in ws} | {k: k for k in HEADER_WORDS}


def definition_table(table: list[list]) -> list[list] | None:
    """If this tab lists variables (one per row, with columns such as type or description), returns it with the
    column names changed to the standard ones. Otherwise None."""
    rows = [[display(c) for c in r] for r in table]
    rows = [r for r in rows if any(r)]
    if len(rows) < 2:
        return None
    header = [_CANON.get(norm(h), norm(h)) for h in rows[0]]
    if "variable" not in header and "name" in header and "type" in header:
        header[header.index("name")] = "variable"
    others = {h for h in header if h in HEADER_WORDS and h != "variable"}
    if "variable" in header and (len(others) >= 2 or "variable" in [norm(h) for h in rows[0]]):
        return [header] + rows[1:]
    return None


def _kind(values: list[str]) -> str:
    """The best type for a column, judged from what is in it."""
    if all(norm(v) in _YES | _NO - {""} for v in values) and len({norm(v) for v in values}) > 1 \
            and not all(norm(v).isdigit() for v in values):
        return "yes/no"
    numbers = [_number(v) for v in values]
    if all(n is not None for n in numbers):
        return "integer" if all(n.is_integer() for n in numbers) else "number"
    if all(_is_date(v) for v in values):
        return "date"
    distinct = {norm(v) for v in values}
    if 2 <= len(distinct) <= 10 and len(values) >= 3 * len(distinct):
        return "choice"
    return "text"


_GENERIC = re.compile(r"^column \d+$")


_TIERS = (  # (tier, words): who someone is first, then how to reach or place them, then the rest
    (1, r"(full|first|last|sur|given|family|client|customer|contact|person|company|business|organi[sz]ation|firm|"
        r"employer|account|candidate|lead)?\s?(name|surname)\b|\b(company|organi[sz]ation|employer|firm|business|"
        r"occupation|profession|job|title|role|position|designation|e-?mail)\b"),
    (2, r"\b(phone|mobile|tel|telephone|contact number|city|town|country|region|state|location|address|industry|sector|"
        r"department|status|stage|segment|category|type|owner|manager|revenue|value|amount|price|size|score|rating|"
        r"id|code|ref|reference|number)\b"),
    (4, r"\b(note|notes|comment|comments|remark|remarks|description|created|updated|modified|timestamp|internal|"
        r"misc|other|unnamed)\b"),
)


_FIRST = (r"(name|surname)\b", r"\b(company|organi[sz]ation|employer|firm|business)\b",
          r"\b(occupation|profession|job|title|role|position|designation)\b", r"\be-?mail\b")
_AS_TEXT = re.compile(r"\b(phone|mobile|tel|telephone|zip|postal|postcode|pin|code)\b")


def _sub(name: str) -> int:
    n = norm(name)
    return next((i for i, p in enumerate(_FIRST) if re.search(p, n)), len(_FIRST))


def _tier(name: str, key: bool, kind: str) -> int:
    n = norm(name)
    for tier, pattern in _TIERS:
        if re.search(pattern, n):
            return tier
    if key:
        return 2
    return 3 if kind != "text" else 3


def rank(variables: list[dict], stats: dict[str, tuple[float, int, int]]) -> list[dict]:
    """Most important first. Importance comes from what the variable is (names, companies and job titles lead, then
    ways to reach or place a person, then the rest, then notes and timestamps), then how complete it is, how many
    tabs it appears in, and finally the order it had in the file."""
    scored = []
    for i, v in enumerate(variables):
        fill, tabs, pos = stats.get(norm(v["name"]), (0.0, 1, i))
        v["priority"] = _tier(v["name"], v["key"], v["type"])
        scored.append((v.get("role") == "activity", v["priority"], _sub(v["name"]) if v["priority"] == 1 else 0,
                       -(fill * 10 + min(tabs, 5)), pos, i, v))
    return [x[-1] for x in sorted(scored, key=lambda t: t[:6])]


_ENTITY = re.compile(r"\b(linkedin|company|companies|institution|institute|organi[sz]ation|account|firm|business|campus|"
                     r"college|school|university|client|customer|prospect|employer)\b")
_LI = re.compile(r"linkedin\.com/([^?#\s]+)", re.I)


def _rows_of(table: list[list]) -> list[list[str]]:
    return [r for r in ([display(c) for c in r] for r in table) if any(r)]


def _keys(rows: list[list[str]]) -> dict[str, set[str]]:
    """Who each row is about: the LinkedIn page and the company or institution name, as comparable text."""
    out: dict[str, set[str]] = {"li": set(), "name": set()}
    names = [i for i, h in enumerate(rows[0]) if _ENTITY.search(norm(h)) and "linkedin" not in norm(h)]
    for r in rows[1:]:
        for c in r:
            m = _LI.search(c)
            if m:
                out["li"].add(m.group(1).rstrip("/").lower())
        for i in names:
            v = norm(r[i]) if i < len(r) else ""
            if len(v) >= 3 and not v.isdigit():
                out["name"].add(v)
    return out


def _overlap(a: dict[str, set[str]], b: dict[str, set[str]]) -> float:
    """How much of tab a is about the same companies as tab b (0 to 1)."""
    best = 0.0
    for kind in ("li", "name"):
        if len(a[kind]) >= 2 and b[kind]:
            best = max(best, len(a[kind] & b[kind]) / len(a[kind]))
    return best


def classify_tabs(tabs: list[tuple[str, list[list]]]) -> tuple[dict[str, str], list[dict]]:
    """Decides what each tab is from what is in it, not from its name or position:
    master (the main list: the most companies and the most filled columns), activity (rows about the same companies
    as the master: outreach, meetings, follow-ups), records (another list of its own) or reference (notes, an index,
    logic text: not a table of records). Anything doubtful is read as records, because reading too much costs little
    and skipping a real tab loses columns."""
    names = {norm(n) for n, _ in tabs}
    info: dict[str, dict] = {}
    for name, table in tabs:
        rows = _rows_of(table)
        if len(rows) < 2:
            continue
        cells = [c.strip() for r in rows[1:] for c in r if c.strip()]
        width = len(rows[0])
        fill = [sum(1 for r in rows[1:] if i < len(r) and r[i].strip()) / (len(rows) - 1) for i in range(width)]
        keys = _keys(rows)
        entities = len(keys["li"]) or len(keys["name"]) or (len(rows) - 1)
        why = ""
        if len(rows) - 1 < 3:
            why = "fewer than 3 rows"
        elif sum(1 for h in rows[0] if h.strip()) <= 1:
            why = "only one column"
        elif len(cells) >= 5 and sum(len(c) > 120 for c in cells) / len(cells) >= 0.4:
            why = "mostly long text, not a table of records"
        elif len(cells) >= 5 and sum(norm(c) in names for c in cells) / len(cells) >= 0.3:
            why = "lists the names of the other tabs (an index)"
        info[name] = {"rows": len(rows) - 1, "cols": sum(1 for f in fill if f >= 0.3), "keys": keys, "why": why,
                      "entities": entities}
    if not any(not i["why"] for i in info.values()):  # nothing looks like records: read everything
        for i in info.values():
            i["why"] = ""
    live = {n: i for n, i in info.items() if not i["why"]}
    roles: dict[str, str] = {}
    report: list[dict] = []
    master = max(live, key=lambda n: live[n]["entities"] * max(live[n]["cols"], 1) * (1.15 if "model" in norm(n) else 1.0),
                 default=None)
    for name, _ in tabs:
        i = info.get(name)
        if i is None:
            roles[name] = "reference"
            report.append({"tab": name, "role": "reference", "rows": 0, "columns": 0, "note": "no header row with data under it"})
            continue
        if i["why"]:
            roles[name] = "reference"
            report.append({"tab": name, "role": "reference", "rows": i["rows"], "columns": i["cols"], "note": "skipped: " + i["why"]})
        elif name == master:
            roles[name] = "master"
            report.append({"tab": name, "role": "master", "rows": i["rows"], "columns": i["cols"],
                           "note": f"main list: {i['entities']} {'company' if i['entities'] == 1 else 'companies'} and {i['cols']} filled columns"})
        else:
            share = _overlap(i["keys"], info[master]["keys"]) if master else 0.0
            if share >= 0.5:
                roles[name] = "activity"
                report.append({"tab": name, "role": "activity", "rows": i["rows"], "columns": i["cols"],
                               "note": f"activity on the same companies as “{master}” ({round(share * 100)}% of its companies are there)"})
            else:
                roles[name] = "records"
                report.append({"tab": name, "role": "records", "rows": i["rows"], "columns": i["cols"],
                               "note": "a separate list of its own"})
    return roles, report


def _family(kind: str) -> str:
    return {"integer": "number", "number": "number", "choice": "text", "text": "text"}.get(kind, kind)


def infer_model(tabs: list[tuple[str, list[list]]], roles: dict[str, str] | None = None) -> tuple[list[dict], dict, list]:
    """Works out the variables from the columns of every tab: each column name becomes a variable, its type
    and allowed values are judged from the values under it. The same column in several tabs is one variable, unless
    the values are a different kind of thing (a number in one, words in another): then it is two. A column found only
    in tabs of activity (outreach, meetings) is marked as activity."""
    roles = roles or {}
    columns: dict[str, dict] = {}
    splits: list[tuple[str, str]] = []
    pos = 0
    for tab, table in tabs:
        rows = [[display(c) for c in r] for r in table]
        rows = [r for r in rows if any(r)]
        if len(rows) < 2:
            continue
        groups = getattr(table, "groups", None) or []
        for i, head in enumerate(rows[0]):
            head = head.strip()
            if not head or _GENERIC.match(norm(head)):
                continue
            mine = [r[i].strip() for r in rows[1:] if i < len(r) and r[i].strip()]
            key = norm(head)
            alias = ""
            if key not in columns and roles.get(tab) == "activity" and _ENTITY.search(key) and "linkedin" not in key:
                names = {norm(v) for v in mine}  # the company column of an activity tab, named differently: same variable
                same = next((k for k, o in columns.items() if _ENTITY.search(k) and "linkedin" not in k and len(names) >= 2
                             and len(names & {norm(v) for v in o["values"]}) >= 0.5 * len(names)), None)
                if same:
                    alias, key = head, same
            old = columns.get(key)
            if old is not None and len(mine) >= 3 and len(old["values"]) >= 3 \
                    and _family(_kind(mine)) != _family(_kind(old["values"])):
                splits.append((head, f"{head} ({tab})"))
                key, head = f"{key}@{norm(tab)}", f"{head} ({tab})"
                old = columns.get(key)
            c = columns.setdefault(key, {"name": head, "values": [], "rows": 0, "tabs": set(), "pos": pos, "roles": set(),
                                         "group": ""})
            pos += 1
            c["tabs"].add(tab)
            if alias:
                c.setdefault("aliases", []).append(alias)
            c["roles"].add(roles.get(tab, "master"))
            if not c["group"]:
                c["group"] = (groups[i] if i < len(groups) else "") or ""
            for r in rows[1:]:
                c["rows"] += 1
                if i < len(r) and r[i].strip():
                    c["values"].append(r[i].strip())
    out, stats, key_taken = [], {}, False
    for k, c in columns.items():
        if not c["values"]:
            continue
        vals, kind = c["values"], _kind(c["values"])
        if _AS_TEXT.search(norm(c["name"])) and kind in ("integer", "number", "choice"):
            kind = "text"  # phone numbers and codes are not quantities
        allowed = list({norm(v): v for v in sorted(vals, key=str.casefold)}.values()) if kind == "choice" else []
        unique = len({norm(v) for v in vals}) == len(vals) == c["rows"] and len(vals) >= 3
        key = unique and not key_taken and bool(_ID.search(norm(c["name"])))
        key_taken = key_taken or key
        activity = c["roles"] == {"activity"}
        out.append({"name": c["name"], "label": "", "type": kind, "unit": "", "required": False, "allowed": allowed,
                    "min": None, "max": None, "key": key, "aliases": c.get("aliases", []),
                    "group": c["group"], "role": "activity" if activity else "model",
                    "description": "Found in: " + ", ".join(sorted(c["tabs"]))[:200]})
        stats[norm(c["name"])] = (len(vals) / max(c["rows"], 1), len(c["tabs"]), c["pos"])
    return out, stats, splits


def build_model(tabs: list[tuple[str, list[list]]]) -> tuple[list[dict], list[str], str, list[dict]]:
    """Reads every tab. Tabs that list variables (name, type, allowed values, …) give the definitions; every other tab
    is classified from its content (see classify_tabs) and the ones that hold records add the columns they have that
    are not defined yet, with their types judged from the data. The result is ordered by importance, with the columns
    of activity tabs after the rest. Returns variables, problems, how it was read, and a note for each tab."""
    defined = [(n, t) for n, t in ((n, definition_table(t)) for n, t in tabs) if t is not None]
    used = {n for n, _ in defined}
    variables, errors, parts, report = [], [], [], []
    for name, table in sorted(defined, key=lambda x: norm(x[0]) != norm(TAB)):
        vs, errs = parse_model(table)
        have = {norm(x) for v in variables for x in [v["name"], v["label"], *v["aliases"]] if x}
        variables += [v for v in vs if norm(v["name"]) not in have]
        errors += [f"{name}: {e}" for e in errs] if len(defined) > 1 else errs
        parts.append(f"definitions from “{name}”")
        report.append({"tab": name, "role": "definitions", "rows": len(table) - 1, "columns": len(table[0]),
                       "note": "lists the variables"})
    data_tabs = [(n, t) for n, t in tabs if n not in used]
    roles, notes = classify_tabs(data_tabs)
    report += notes
    read = [(n, t) for n, t in data_tabs if roles.get(n) != "reference"]
    read.sort(key=lambda x: roles.get(x[0]) == "activity")  # the main list first, activity last
    found, stats, splits = infer_model(read, roles)
    for old, new in splits:
        report.append({"tab": "", "role": "split", "rows": 0, "columns": 1,
                       "note": f"“{old}” holds different kinds of values in different tabs, so it is two variables: “{old}” and “{new}”"})
    if found:
        have = {norm(x) for v in variables for x in [v["name"], v["label"], *v["aliases"]] if x}
        added = [v for v in found if norm(v["name"]) not in have]
        variables += added
        skipped = len(data_tabs) - len(read)
        extra = f", {skipped} skipped as reference" if skipped else ""
        label = f"{len(read)} {'tab' if len(read) == 1 else 'tabs'}"
        parts.append(f"{len(added)} columns found in {label}{extra}" if defined else f"columns of {label}{extra}")
    if not variables and not errors:
        errors = ["No variables could be found: none of the tabs has a header row with data underneath it."]
    # defined variables use the data's completeness too, when the same column appears in a data tab
    for v in variables:
        for x in [v["name"], v["label"], *v["aliases"]]:
            if x and norm(x) in stats:
                stats.setdefault(norm(v["name"]), stats[norm(x)])
    return rank(variables, stats), errors, "worked out from " + " and ".join(parts) if parts else "empty", report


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
        vtype = TYPE_WORDS.get(vtype, vtype)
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


_STOP = {"of", "the", "a", "an", "and", "for", "in", "on", "to", "per", "your", "our", "is", "are", "official", "main", "primary"}
_SAME = [  # words that mean the same thing in a column name
    {"company", "companies", "organisation", "organization", "org", "institution", "employer", "firm", "business",
     "account", "client", "customer", "university", "college", "school"},
    {"phone", "mobile", "tel", "telephone", "cell"}, {"role", "job", "title", "occupation", "position",
                                                                 "designation", "profession"},
    {"city", "town", "location"}, {"state", "province", "region", "county"}, {"email", "mail", "emailaddress"},
    {"website", "site", "url", "web", "link", "webpage", "homepage"}, {"no", "number", "num", "nr", "id", "ref",
                                                                       "reference", "code", "sno", "sl"},
    {"revenue", "turnover", "sales", "income"}, {"size", "strength", "headcount", "employees", "staff"},
    {"desc", "description", "details", "detail", "notes", "note", "remarks", "comment", "comments"},
    {"type", "kind", "category", "class"}, {"date", "dated", "day"}, {"address", "addr"}]
_SYN = {w: min(g) for g in _SAME for w in g}


def _stem(w: str) -> str:
    for end, to in (("ies", "y"), ("ses", "s"), ("s", "")):
        if len(w) > 3 and w.endswith(end) and not w.endswith("ss"):
            return w[: -len(end)] + to
    return w


def _tokens(text: str) -> list[str]:
    t = norm(text).replace("&", " and ").replace("e-mail", "email")
    words = [w for w in re.split(r"[^a-z0-9]+", t) if w and w not in _STOP]
    words = list(dict.fromkeys(_SYN.get(_stem(w), _stem(w)) for w in words))
    weak = [w for w in words if w not in ("name", "code", "addr")]  # 'Organisation Name' is the 'Organisation'
    return weak or words


def _forms(text: str) -> list[list[str]]:
    """The words of a name, and again without any (bracketed) part: 'Strength (Hostel / Campus)' -> 'Strength'."""
    full = _tokens(text)
    plain = _tokens(re.sub(r"[\(\[].*?[\)\]]", " ", text))
    return [x for x in (full, plain) if x] if plain != full else ([full] if full else [])


def _name_score(column: str, v: dict) -> float:
    best = 0.0
    mine = _forms(column)
    for other in [v["name"], v["label"], *v["aliases"]]:
        for a in mine:
            for b in _forms(other or ""):
                sa, sb = set(a), set(b)
                if sa == sb:
                    sc = 0.97 if a == b else 0.94
                else:
                    jac = len(sa & sb) / len(sa | sb)
                    sc = max(SequenceMatcher(None, " ".join(sorted(a)), " ".join(sorted(b))).ratio() * 0.92, jac * 0.9)
                    if (sa < sb or sb < sa) and min(len(sa), len(sb)) >= 2:
                        sc = max(sc, 0.86)
                    elif (sa < sb or sb < sa):
                        sc = max(sc, 0.7)
                best = max(best, sc)
    return best


def _fit(v: dict, samples: list[str]) -> float:
    """Share of the column's values that suit the variable's type and rules."""
    if not samples:
        return 1.0
    return sum(problem_with({**v, "required": False}, x) is None for x in samples) / len(samples)


def _score(v: dict, column: str, samples: list[str]) -> tuple[float, float]:
    """(how likely this column is this variable, how well its values fit)."""
    name, fit = _name_score(column, v), _fit(v, samples)
    if v["type"] == "choice" and v["allowed"] and samples:
        name = max(name, 0.9 * fit if fit >= 0.7 and len({norm(x) for x in samples}) > 1 else 0)
    if fit < 0.6:  # the values do not look like this variable at all
        name *= 0.7
    return name, fit


AUTO, ASK = 0.9, 0.62
MATCHING = 5  # raise when the matching rules change: files are then re-checked the next time they are opened


def suggest(columns: list[dict], samples: dict[int, list[str]], variables: list[dict], used: set[str]) -> None:
    """Matches the columns that no rule matched, by themselves: each column takes the variable it most resembles
    (by name, and by what is in it). Nothing waits for a person. `score` says how sure the match is."""
    scores = {}
    for i, c in enumerate(columns):
        if c["variable"] or c["how"] == "empty":
            continue
        for v in variables:
            if v["name"] not in used:
                scores[(i, v["name"])] = _score(v, c["column"], samples.get(i, []))
    ranked = sorted(((sc, i, n) for (i, n), (sc, _) in scores.items() if sc >= ASK), reverse=True)
    taken_c, taken_v = set(), set()
    for sc, i, name in ranked:
        if i in taken_c or name in taken_v:
            continue
        taken_c.add(i)
        taken_v.add(name)
        columns[i].update(variable=name, how="auto", score=round(sc, 2))
        columns[i].pop("samples", None)
        used.add(name)


def map_file(db: Session, f: File, data: bytes | None = None) -> None:
    """(Re)computes the mapping of one spreadsheet. Without a published model there is nothing to map.
    If the file cannot be read (for example it is gone from temporary storage) the earlier result is kept."""
    model = current(db, f.project_id)
    if model is None or f.file_type != "spreadsheet" or f.status != "ready" or f.deleted_at is not None:
        db.execute(delete(FileMapping).where(FileMapping.file_id == f.id))
        return
    try:
        if data is None:
            with get_storage().open(f.storage_key) as src:
                data = src.read()
        sheets = parse_sheets(f.name, data)
    except Exception:  # keep the earlier result, and remember that the file could not be read
        old = db.get(FileMapping, f.id)
        if old is not None and not old.detail.get("unreadable"):
            old.detail = {**old.detail, "unreadable": True}
        return
    db.execute(delete(FileMapping).where(FileMapping.file_id == f.id))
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
                entry["samples"] = [c for c in dict.fromkeys(cells[i] for _, cells in s.rows[:200]) if c][:3]
                if not entry["samples"]:
                    entry["how"] = "empty"  # nothing in it, so there is nothing to match
            columns.append(entry)
        suggest(columns, {i: [cells[i] for _, cells in s.rows[:300] if cells[i]] for i in range(len(columns))},
                model.variables, used)
        for c in columns:  # what is left has no counterpart in the model: nothing to do, the column is just not part of it
            if c["how"] == "none":
                c["how"] = "extra"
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
                       status="mapped", unmapped=0, problems=problems,
                       detail={"sheets": out, "matching": MATCHING}, updated_at=now()))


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
