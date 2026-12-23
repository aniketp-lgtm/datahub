"""Helpers shared by the Google Sheets connection, the project search and the master sheet:
the service account, plain-words Google errors, number parsing and telling a workbook's tabs apart by content."""
import json
import re

from fastapi import HTTPException

from .config import get_settings
from .rows import _ID_NAME as _ID
from .rows import display, norm

MAX_TABS = 30
_AS_TEXT = re.compile(r"\b(phone|mobile|tel|telephone|zip|postal|postcode|pin|code)\b")
SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"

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



def _number(text: str) -> float | None:
    try:
        return float(text.replace(",", "").replace(" ", ""))
    except ValueError:
        return None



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
        heads = re.sub(r"\b(tab|sheet) names?\b", "", " ".join(norm(h) for h in rows[0]))
        if not why and not (keys["li"] or keys["name"]) and not re.search(
                r"\b(names?|e-?mail|phone|mobile|contact|company|linkedin|prospect|designation|title|institution|university)\b", heads):
            why = "no companies, people or links in it (notes, an index or a description)"
        info[name] = {"rows": len(rows) - 1, "cols": sum(1 for f in fill if f >= 0.3), "keys": keys, "why": why,
                      "entities": entities}
    if not any(not i["why"] for i in info.values()):  # nothing looks like records: read everything
        for i in info.values():
            i["why"] = ""
    live = {n: i for n, i in info.items() if not i["why"]}
    roles: dict[str, str] = {}
    report: list[dict] = []
    master = max(live, key=lambda n: live[n]["entities"] * max(live[n]["cols"], 1) * 1.0,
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


