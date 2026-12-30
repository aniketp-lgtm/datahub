"""Search the main list of a project's spreadsheet: reading it, describing its columns, filtering and sorting."""
import re
import threading
from collections import Counter, OrderedDict
from datetime import date, datetime, timedelta, timezone

from . import sheetutil as cm
from .contacts import hide_contacts, mask_email, mask_phone
from .rows import Sheet, norm, parse_sheets

MAX_CHOICES = 25
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_COL = re.compile(r"\b(phone|mobile|tel|telephone|contact number|whatsapp)\b")
_EMAIL_COL = re.compile(r"e-?mail")
_cache: "OrderedDict[tuple, dict]" = OrderedDict()
_lock = threading.Lock()


def _main_sheet(sheets: list[Sheet]) -> tuple[Sheet, list[str], dict[str, str]]:
    """The tab that holds the main list, found from the content of the tabs; the names of the others; every tab's role."""
    roles, _ = cm.classify_tabs([(s.name, [s.headers] + [c for _, c in s.rows]) for s in sheets])
    main = next((s for s in sheets if roles.get(s.name) == "master"), None) or max(sheets, key=lambda s: len(s.rows))
    return main, [s.name for s in sheets if s is not main], roles


def _kind(values: list[str], name: str) -> str:
    if not values:
        return "text"
    if cm._AS_TEXT.search(norm(name)) or cm._ID.search(norm(name)):
        return "text"
    distinct = {norm(v) for v in values}
    if len(values) >= 3 and all(cm._number(v) is not None for v in values):
        return "number"
    if 2 <= len(distinct) <= MAX_CHOICES and len(values) >= 2 * len(distinct):
        return "choice"
    return "text"


_GENERIC = re.compile(r"^column \d+$", re.I)
_PHONE = re.compile(r"^\+?[\d][\d\s().-]{6,}$")


def _guess_name(values: list[str]) -> str:
    """A name for a column that has no header, from what is in it."""
    if not values:
        return "Empty column"
    share = lambda test: sum(1 for v in values if test(v)) / len(values)
    if share(lambda v: bool(_EMAIL.match(v))) >= 0.6:
        return "Email"
    if share(lambda v: "linkedin.com" in v.lower()) >= 0.6:
        return "LinkedIn URL"
    if share(lambda v: bool(re.match(r"^(https?://|www\.)", v, re.I))) >= 0.6:
        return "Website"
    if len(values) >= 3 and share(lambda v: parse_date(v) is not None) >= 0.8:
        return "Date"
    if share(lambda v: bool(_PHONE.match(v))) >= 0.6:
        return "Phone"
    if len(values) >= 3 and all(cm._number(v) is not None for v in values):
        return "Number"
    if sum(len(v) for v in values) / len(values) > 80:
        return "Notes"
    return f"Unnamed (e.g. {values[0][:18]})"


def display_names(sheet: Sheet) -> list[str]:
    """The headers as the person sees them: a column the sheet left unnamed ('column 7') is named after what it holds."""
    used = {norm(h) for h in sheet.headers if not _GENERIC.match(h.strip())}
    out = []
    for i, h in enumerate(sheet.headers):
        if not _GENERIC.match(h.strip()):
            out.append(h)
            continue
        base = _guess_name([c[i] for _, c in sheet.rows[:300] if c[i]])
        name, n = base, 2
        while norm(name) in used:
            name, n = f"{base} ({n})", n + 1
        used.add(norm(name))
        out.append(name)
    return out


def _describe(sheet: Sheet) -> list[dict]:
    out = []
    names = display_names(sheet)
    for i, name in enumerate(names):
        values = [c[i] for _, c in sheet.rows if c[i]]
        n = norm(name)
        sensitive = bool(_EMAIL_COL.search(n) or _PHONE_COL.search(n)) or \
            (len(values) >= 3 and sum(bool(_EMAIL.match(v)) for v in values[:200]) >= 0.6 * min(len(values), 200))
        kind = "text" if sensitive else _kind(values, name)
        col = {"i": i, "name": name, "group": sheet.groups[i] if i < len(sheet.groups) else "", "kind": kind,
               "filled": round(len(values) / max(len(sheet.rows), 1), 2), "sensitive": sensitive}
        if kind == "choice":
            col["values"] = sorted({v for v in values}, key=str.casefold)
            seen = {}
            for v in col["values"]:
                seen.setdefault(norm(v), v)
            col["values"] = list(seen.values())
        if kind == "number":
            nums = [cm._number(v) for v in values]
            col["min"], col["max"] = min(nums), max(nums)
        out.append(col)
    return out


_DATE_FORMATS = ("%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%d-%b-%Y", "%d-%b-%y")


def parse_date(text: str) -> date | None:
    """ISO dates, day-first dates (12/09/2026, as written in India) and dates with a month name."""
    t = re.sub(r"^(\d{1,2})(st|nd|rd|th)\b", r"\1", (text or "").strip())  # "26th Feb 2026"
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", t)
    try:
        if m:
            return date(int(m[1]), int(m[2]), int(m[3]))
        m = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2}|\d{4})$", t)
        if m:
            y = int(m[3])
            return date(y + 2000 if y < 100 else y, int(m[2]), int(m[1]))
    except ValueError:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    return None


def _entity_columns(headers: list[str]) -> list[int]:
    return [i for i, h in enumerate(headers) if cm._ENTITY.search(norm(h)) and "linkedin" not in norm(h)]


def _row_keys(cells: list[str], entities: list[int]) -> tuple[set[str], set[str]]:
    """Who a row is about: its LinkedIn pages and its company names."""
    li = {m.group(1).rstrip("/").lower() for c in cells if (m := cm._LI.search(c))}
    names = {norm(cells[i]) for i in entities if i < len(cells) and len(norm(cells[i])) >= 3 and not norm(cells[i]).isdigit()}
    return li, names


def _link_activity(main: Sheet, tabs: list[Sheet]) -> tuple[list[dict], list[dict], dict]:
    """Turns each activity tab into columns of the main list: how many rows it has for the company, and, for its columns
    with a few set values or with dates, which values and dates those rows hold. The tab's rows are tied to the main
    list by LinkedIn page first, then by company name."""
    by_li: dict[str, list[int]] = {}
    by_name: dict[str, list[int]] = {}
    ents = _entity_columns(main.headers)
    for idx, (_, cells) in enumerate(main.rows):
        li, names = _row_keys(cells, ents)
        for k in li:
            by_li.setdefault(k, []).append(idx)
        for k in names:
            by_name.setdefault(k, []).append(idx)
    n, base = len(main.rows), len(main.headers)
    columns, report, virtual = [], [], {}
    for t in tabs:
        t_ents = _entity_columns(t.headers)
        li_cols = [i for i, h in enumerate(t.headers) if "linkedin" in norm(h)]
        if not t_ents and not li_cols:
            report.append({"tab": t.name, "rows": len(t.rows), "linked": 0, "note": "no company column was found, so it is not linked"})
            continue
        links: list[list[int]] = []
        for _, cells in t.rows:
            li, names = _row_keys(cells, t_ents)
            hit = sorted({x for k in li for x in by_li.get(k, [])}) or sorted({x for k in names for x in by_name.get(k, [])})
            links.append(hit)
        linked = sum(1 for h in links if h)
        report.append({"tab": t.name, "rows": len(t.rows), "linked": linked,
                       "note": "" if linked else "none of its companies are in the main list"})
        if not linked:
            continue
        counts = [0] * n
        for hit in links:
            for x in hit:
                counts[x] += 1
        k = base + len(columns)
        columns.append({"i": k, "name": f"{t.name}: number of rows", "group": t.name, "kind": "number", "activity": True,
                        "filled": round(sum(1 for c in counts if c) / max(n, 1), 2), "sensitive": False,
                        "min": 0, "max": max(counts)})
        virtual[k] = {"shown": [str(c) for c in counts], "nums": [float(c) for c in counts]}
        skip = set(t_ents) | set(li_cols)
        for j, h in enumerate(t.headers):
            if j in skip or _EMAIL_COL.search(norm(h)) or _PHONE_COL.search(norm(h)):
                continue
            vals = [c[j] for _, c in t.rows if c[j]]
            if len(vals) < 3:
                continue
            dates = [parse_date(v) for v in vals]
            if sum(d is not None for d in dates) >= 0.8 * len(vals):
                kind = "date"
            else:
                kind = _kind(vals, h)
                if kind != "choice":
                    continue  # long notes and free text are not filters
            k = base + len(columns)
            per: list[list[str]] = [[] for _ in range(n)]
            for (_, cells), hit in zip(t.rows, links):
                if cells[j]:
                    for x in hit:
                        per[x].append(cells[j])
            col = {"i": k, "name": f"{t.name}: {h}", "group": t.name, "kind": kind, "activity": True,
                   "filled": round(sum(1 for p in per if p) / max(n, 1), 2), "sensitive": False}
            if kind == "date":
                ds = [[d for v in p if (d := parse_date(v))] for p in per]
                every = [d for row in ds for d in row]
                if not every:
                    continue  # none of the rows tied to the main list has a date: nothing to filter on
                col["min"], col["max"] = min(every).isoformat(), max(every).isoformat()
                virtual[k] = {"shown": [max(r).isoformat() if r else "" for r in ds], "dates": ds}
            else:
                seen: dict[str, str] = {}
                for p in per:
                    for v in p:
                        seen.setdefault(norm(v), v)
                col["values"] = sorted(seen.values(), key=str.casefold)
                virtual[k] = {"shown": [", ".join(dict.fromkeys(p)) for p in per], "sets": [{norm(v) for v in p} for p in per]}
            columns.append(col)
    return columns, report, virtual


def load(file, data_reader) -> dict:
    """The parsed main list of a file, kept in memory until the file changes."""
    key = (file.id, file.storage_key, file.updated_at.isoformat(), file.size_bytes)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    sheets = parse_sheets(file.name, data_reader())
    if not sheets:
        entry = {"sheet": None, "tab": "", "others": [], "columns": [], "nums": {}, "activity": [], "virtual": {}}
    else:
        main, others, roles = _main_sheet(sheets)
        columns = _describe(main)
        entry = {"sheet": main, "tab": main.name, "others": others, "columns": columns, "activity": [], "virtual": {},
                 "nums": {c["i"]: [cm._number(cells[c["i"]]) if cells[c["i"]] else None for _, cells in main.rows]
                          for c in columns if c["kind"] == "number"}}
        try:
            extra, report, virtual = _link_activity(main, [x for x in sheets if roles.get(x.name) == "activity" and x is not main])
        except Exception:  # the main list can still be searched without the activity filters
            extra, report, virtual = [], [{"tab": "", "rows": 0, "linked": 0, "note": "the activity tabs could not be read, so they are not used as filters"}], {}
        entry["columns"] = columns + extra
        entry["activity"], entry["virtual"] = report, virtual
        for c in extra:
            if c["kind"] == "number":
                entry["nums"][c["i"]] = virtual[c["i"]]["nums"]
    with _lock:
        _cache[key] = entry
        while len(_cache) > 3:
            _cache.popitem(last=False)
    return entry


def _show(col: dict, value: str, reveal: bool) -> str:
    if reveal or not value or not col["sensitive"]:
        return value
    if _EMAIL.match(value):
        return mask_email(value)
    if "@" in value:  # several addresses, or an address and a number, in one cell
        return hide_contacts(value, digits=7)
    return mask_phone(value) if re.search(r"\d", value) else value


def visible(entry: dict, reveal: bool) -> dict:
    """The table as this person may see it. For someone who may not see full contact details, addresses and numbers
    written inside other text are hidden *before* anything searches, filters, sorts, counts or lists them."""
    if reveal or entry["sheet"] is None:
        return entry
    if "masked" not in entry:
        hidden = _masked(entry)
        hidden["masked"] = hidden     # asking again changes nothing
        entry["masked"] = hidden
    return entry["masked"]


def _masked(entry: dict) -> dict:
    sheet = entry["sheet"]
    plain = [c["i"] for c in entry["columns"] if not c["sensitive"] and c["i"] not in entry["virtual"]]
    changed: set[int] = set()
    rows = []
    for number, cells in sheet.rows:
        new = None
        for i in plain:
            hidden = hide_contacts(cells[i])
            if hidden != cells[i]:
                new = new or list(cells)
                new[i] = hidden
                changed.add(i)
        rows.append((number, new or cells))  # only rows with something to hide are copied
    virtual = {}
    for i, v in entry["virtual"].items():
        w = dict(v)
        if "shown" in w:
            w["shown"] = [hide_contacts(x) for x in w["shown"]]
        if "parts" in w:
            w["parts"] = [[hide_contacts(x) for x in p] for p in w["parts"]]
        if "sets" in w:
            w["sets"] = [{norm(hide_contacts(x)) for x in s} for s in w["sets"]]
        if w != v:
            changed.add(i)
        virtual[i] = w
    columns = []
    for c in entry["columns"]:
        col = dict(c)
        i = col["i"]
        if i in changed:
            col.pop("min", None)
            col.pop("max", None)
            if col["kind"] == "number":
                col["kind"] = "text"
        if "values" in col and not col["sensitive"]:
            col["values"] = sorted({hide_contacts(x) for x in col["values"]}, key=str.casefold)
        columns.append(col)
    return {**{k: v for k, v in entry.items() if k not in ("types", "dates", "masked", "talk", "talk_text")},
            "sheet": Sheet(sheet.name, sheet.headers, rows, sheet.groups), "columns": columns, "virtual": virtual,
            "nums": {i: n for i, n in entry["nums"].items() if i not in changed}}


def _text(entry: dict, idx: int, c: dict) -> str:
    v = entry["virtual"].get(c["i"])
    return v["shown"][idx] if v else entry["sheet"].rows[idx][1][c["i"]]


# ---------------- filtering like a spreadsheet: values lists, conditions, several sort columns ----------------

MAX_VALUES = 5000


def today() -> date:
    return (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).date()  # the team works on Indian time


def column_type(entry: dict, c: dict) -> str:
    """text, number or date: which conditions the column offers. Worked out from what is in it, once."""
    types = entry.setdefault("types", {})
    if c["i"] not in types:
        kind = c["kind"] if c["kind"] in ("number", "date") else "text"
        if kind == "text" and not c.get("activity") and not c["sensitive"] and not cm._ID.search(norm(c["name"])):
            values = [cells[c["i"]] for _, cells in entry["sheet"].rows if cells[c["i"]]]
            values = values[::max(1, len(values) // 500)]  # an even sample: reading 50,000 as dates takes many seconds
            if len(values) >= 3 and sum(parse_date(v) is not None for v in values) >= 0.8 * len(values):
                kind = "date"
        types[c["i"]] = kind
    return types[c["i"]]


def typed_columns(entry: dict) -> list[dict]:
    return [{**c, "type": column_type(entry, c)} for c in entry["columns"]] if entry["sheet"] is not None else []


def _numbers(entry: dict, c: dict) -> list:
    nums = entry["nums"].get(c["i"])
    if nums is None:
        nums = entry["nums"][c["i"]] = [cm._number(_text(entry, x, c)) if _text(entry, x, c) else None
                                        for x in range(len(entry["sheet"].rows))]
    return nums


def _dates(entry: dict, c: dict) -> list[list[date]]:
    v = entry["virtual"].get(c["i"])
    if v and "dates" in v:
        return v["dates"]
    cache = entry.setdefault("dates", {})
    if c["i"] not in cache:
        cache[c["i"]] = [[d] if (d := parse_date(_text(entry, x, c))) else [] for x in range(len(entry["sheet"].rows))]
    return cache[c["i"]]


def _cell_values(entry: dict, idx: int, c: dict) -> list[str]:
    """The entries of the values list that this row counts under. An empty string stands for (Blanks)."""
    v = entry["virtual"].get(c["i"])
    if v and "parts" in v:
        return v["parts"][idx] or [""]
    if v and "sets" in v:
        return [x for x in v["shown"][idx].split(", ") if x] or [""]
    if v and "dates" in v:
        return sorted({d.isoformat() for d in v["dates"][idx]}) or [""]
    return [_text(entry, idx, c)]


def _date_span(op: str, a: str, b: str):
    """The first and last day a date condition allows (None = open)."""
    t = today()
    monday = t - timedelta(days=t.weekday())
    month = t.replace(day=1)
    one = timedelta(days=1)
    first, second = parse_date(a), parse_date(b)
    if op == "on":
        return (first, first) if first else None
    if op == "before":
        return (None, first - one) if first else None
    if op == "after":
        return (first + one, None) if first else None
    if op == "between":
        return (first, second) if first or second else None
    if op == "last_days":
        n = cm._number(a)
        return (t - timedelta(days=min(int(n), 36500) - 1), t) if n and n >= 1 else None
    next_month = (month + timedelta(days=32)).replace(day=1)
    return {"today": (t, t), "yesterday": (t - one, t - one),
            "this_week": (monday, monday + 6 * one), "last_week": (monday - 7 * one, monday - one),
            "this_month": (month, next_month - one), "last_month": ((month - one).replace(day=1), month - one),
            "this_year": (date(t.year, 1, 1), date(t.year, 12, 31)),
            "last_year": (date(t.year - 1, 1, 1), date(t.year - 1, 12, 31))}.get(op)


def _condition(entry: dict, c: dict, cond: dict):
    """One condition as a test on a row number, or None when it is not filled in yet."""
    op, a, b = cond.get("op", ""), str(cond.get("a", "")).strip(), str(cond.get("b", "")).strip()
    if op in ("repeated", "unique"):   # the value is in other rows too, or in this one only
        texts = [norm(_text(entry, x, c)) for x in range(len(entry["sheet"].rows))]
        seen = Counter(t for t in texts if t)
        return lambda i: bool(texts[i]) and (seen[texts[i]] > 1) == (op == "repeated")
    if op == "empty":
        return lambda i: not _text(entry, i, c)
    if op == "filled":
        return lambda i: bool(_text(entry, i, c))
    kind = column_type(entry, c)
    if kind == "number":
        nums = _numbers(entry, c)
        x, y = cm._number(a) if a else None, cm._number(b) if b else None
        known = [n for n in nums if n is not None]
        if op in ("above_avg", "below_avg"):
            if not known:
                return lambda i: False
            mean = sum(known) / len(known)
            return lambda i: nums[i] is not None and (nums[i] > mean if op == "above_avg" else nums[i] < mean)
        if op in ("top", "bottom"):
            if x is None or x < 1:
                return None
            ordered = sorted(known, reverse=op == "top")[:int(x)]
            if not ordered:
                return lambda i: False
            edge = ordered[-1]
            return lambda i: nums[i] is not None and (nums[i] >= edge if op == "top" else nums[i] <= edge)
        if op == "between":
            if x is None and y is None:
                return None
            return lambda i: nums[i] is not None and (x is None or nums[i] >= x) and (y is None or nums[i] <= y)
        test = {"eq": lambda n: n == x, "neq": lambda n: n != x, "gt": lambda n: n > x, "gte": lambda n: n >= x,
                "lt": lambda n: n < x, "lte": lambda n: n <= x}.get(op)
        if test is not None:
            if x is None:
                return None
            return lambda i: (nums[i] is not None and test(nums[i])) or (op == "neq" and nums[i] is None)
    if kind == "date":
        span = _date_span(op, a, b)
        if span is None:
            return None
        ds, (lo, hi) = _dates(entry, c), span
        return lambda i: any((lo is None or d >= lo) and (hi is None or d <= hi) for d in ds[i])
    t = norm(a)
    test = {"contains": lambda s: t in s, "not_contains": lambda s: t not in s, "starts": lambda s: s.startswith(t),
            "ends": lambda s: s.endswith(t), "eq": lambda s: s == t, "neq": lambda s: s != t}.get(op)
    if test is None or not t:
        return None
    return lambda i: test(norm(_text(entry, i, c)))


def _filter(entry: dict, c: dict, f: dict):
    """One column's filter as a test on a row number (None = it lets everything through)."""
    op = f.get("op")
    if op in ("in", "not_in"):
        chosen = {norm(x) for x in f.get("values", [])}
        if not chosen:
            return None
        if op == "in":
            return lambda i: any(norm(v) in chosen for v in _cell_values(entry, i, c))
        return lambda i: any(norm(v) not in chosen for v in _cell_values(entry, i, c))
    if op == "cond":
        tests = [t for x in f.get("conds", []) if (t := _condition(entry, c, x)) is not None]
        if not tests:
            return None
        combine = any if f.get("join") == "or" else all
        return lambda i: combine(t(i) for t in tests)
    return lambda i: _matches(entry, i, c, f)


def _matches(entry: dict, idx: int, c: dict, f: dict) -> bool:
    op, cell = f.get("op"), _text(entry, idx, c)
    v = entry["virtual"].get(c["i"])
    if op == "in":
        vals = {norm(x) for x in f.get("values", [])}
        if not vals:
            return True
        return bool(v["sets"][idx] & vals) if v and "sets" in v else norm(cell) in vals
    if op == "range":
        n = entry["nums"].get(c["i"], [None] * len(entry["sheet"].rows))[idx] if c["kind"] == "number" else None
        lo, hi = f.get("min"), f.get("max")
        return n is not None and (lo is None or n >= lo) and (hi is None or n <= hi)
    if op == "dates":
        lo, hi = parse_date(f.get("after", "")), parse_date(f.get("before", ""))
        return bool(v) and "dates" in v and any((lo is None or d >= lo) and (hi is None or d <= hi) for d in v["dates"][idx])
    if op == "contains":
        t = norm(str(f.get("text", "")).strip())
        return not t or t in norm(cell)
    if op == "empty":
        return not cell
    if op == "filled":
        return bool(cell)
    return True


# ---------------- the search box: words, "phrases", -words to leave out, column:value ----------------

_TERM = re.compile(r'''(-)?(?:([A-Za-z_][\w-]*):)?(?:"([^"]*)"?|(\S+))''')
_ALIASES = {"city": "location", "title": "jobtitle", "designation": "jobtitle", "role": "jobtitle", "project": "fromproject",
            "status": "lateststatus"}


def _plain_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.casefold())


def _column_named(columns: list[dict], prefix: str) -> dict | None:
    want = _plain_name(prefix)
    for name in (want, _ALIASES.get(want)):
        if not name:
            continue
        for test in (str.__eq__, str.startswith):
            found = next((c for c in columns if test(_plain_name(c["name"]), name)), None)
            if found:
                return found
    return None


def _terms(q: str, exclude: str, match: str, columns: list[dict]) -> tuple[list, list]:
    """What is looked for and what must be absent: (column or None, text) pairs."""
    wanted: list[tuple[dict | None, str]] = []
    unwanted: list[tuple[dict | None, str]] = [(None, norm(w)) for w in exclude.split() if norm(w)]
    if match == "phrase":
        if norm(q):
            wanted.append((None, norm(q)))
        return wanted, unwanted
    for minus, prefix, quoted, word in _TERM.findall(q):
        value, column = quoted or word, None
        if prefix:
            column = None if value.startswith("//") else _column_named(columns, prefix)
            if column is None:          # not a column (a web address, say): the whole thing is the word
                value = f"{prefix}:{value}"
        if norm(value):
            (unwanted if minus else wanted).append((column, norm(value)))
    return wanted, unwanted


def _search_test(entry: dict, q: str, usable: list[dict], extra: dict):
    """The search box as a test on a row position, and what it looks for. None when nothing is searched."""
    own = [c for c in usable if not c.get("activity")]
    wanted, unwanted = _terms(q, extra.get("exclude") or "", extra.get("match") or "all", own)
    if not wanted and not unwanted:
        return None, []
    only = set(extra.get("in_cols") or [])
    looked_in = [c for c in own if c["i"] in only] if only else own
    talk = _talk_text(entry) if extra.get("messages") and not only else None
    rows = entry["sheet"].rows
    need = any if extra.get("match") == "any" else all

    def test(idx: int) -> bool:
        cells = rows[idx][1]
        text = None

        def found(term) -> bool:
            nonlocal text
            column, word = term
            if column is not None:
                return word in norm(cells[column["i"]])
            if text is None:
                text = norm(" \u00a6 ".join(cells[c["i"]] for c in looked_in))
            return word in text or (talk is not None and word in talk[idx])

        return (not wanted or need(found(t) for t in wanted)) and not any(found(t) for t in unwanted)

    return test, wanted


def _talk_text(entry: dict) -> list[str] | None:
    """Each row's messages and replies as one searchable text, when the table has them."""
    if entry.get("talk") is None:
        return None
    if "talk_text" not in entry:
        entry["talk_text"] = [norm(" \u00a6 ".join(said)) if said else "" for said in entry["talk"]]
    return entry["talk_text"]


PRESENCE = {"empty", "filled"}


def _presence_only(f: dict) -> bool:
    return f.get("op") == "cond" and bool(f.get("conds")) and all(x.get("op") in PRESENCE for x in f["conds"])


def _kept(entry: dict, q: str, filters: list[dict], usable: list[dict], extra: dict | None = None) -> tuple[list[int], list]:
    """The rows the search, the column filters and the groups of conditions leave, and what was searched for."""
    extra = extra or {}
    by_index = {c["i"]: c for c in usable}
    every = {c["i"]: c for c in entry["columns"]}
    # whether a hidden column (a phone number, say) has anything in it may be asked; what is in it may not
    column = lambda i, presence: by_index.get(i) or (every.get(i) if presence else None)
    tests = [t for f in filters if (c := column(f.get("col"), _presence_only(f))) is not None
             and (t := _filter(entry, c, f)) is not None]
    groups = []
    for g in extra.get("groups") or []:
        rules = [t for r in g.get("rules", []) if (c := column(r.get("col"), r.get("op") in PRESENCE)) is not None
                 and (t := _condition(entry, c, r)) is not None]
        if rules:
            groups.append((any if g.get("join") == "or" else all, rules))
    if groups:
        combine = any if extra.get("groups_join") == "or" else all
        tests.append(lambda i: combine(inner(t(i) for t in rules) for inner, rules in groups))
    search_test, wanted = _search_test(entry, q, usable, extra)
    if search_test is not None:
        tests.insert(0, search_test)
    return [idx for idx in range(len(entry["sheet"].rows)) if all(t(idx) for t in tests)], wanted


def _said(entry: dict, idx: int, words: list[str]) -> str:
    """A short piece of the first message of this row that has one of the words."""
    for text in entry["talk"][idx]:
        low = " ".join(text.split())
        for w in words:
            at = low.casefold().find(w)
            if at >= 0:
                start = max(0, at - 30)
                return ("…" if start else "") + low[start:at + len(w) + 50] + ("…" if at + len(w) + 50 < len(low) else "")
    return ""


# ---------------- grouping, highlighting, column summaries, chart data ----------------

MAX_GROUPS = 500


class TooMany(ValueError):
    pass


def _arranged(entry: dict, keep: list[int], usable: list[dict], sorts: list[dict], extra: dict | None) -> tuple[list[int], list | None]:
    """The rows in the order they are shown: sorted and, when grouped, group by group with closed groups left out."""
    keep = _sorted(entry, keep, usable, sorts)
    extra = extra or {}
    by = next((c for c in usable if c["i"] == extra.get("group_by")), None)
    if by is None:
        return keep, None
    groups: dict[str, list] = {}
    for idx in keep:
        value = _text(entry, idx, by)
        groups.setdefault(norm(value), [value, []])[1].append(idx)
    if len(groups) > MAX_GROUPS:
        raise TooMany(f"{by['name']} has more than {MAX_GROUPS} different values: too many to group by")
    order = list(groups)
    if not any(s.get("col") == by["i"] for s in sorts):  # the biggest groups first, unless sorted by this column
        order.sort(key=lambda k: (not k, -len(groups[k][1]), k))
    closed = {norm(x) for x in extra.get("collapsed") or []}
    out, heads = [], []
    for key in order:
        value, rows = groups[key]
        heads.append({"v": value, "n": len(rows), "start": len(out), "closed": key in closed})
        if key not in closed:
            out.extend(rows)
    return out, heads


def _painter(entry: dict, usable: list[dict], highlights: list[dict]):
    """The highlight rules as a function from a row to what is coloured in it. The first rule that fits wins."""
    by_index = {c["i"]: c for c in usable}
    every = {c["i"]: c for c in entry["columns"]}
    rules = []
    for h in highlights:
        c = by_index.get(h.get("col")) or (every.get(h.get("col")) if h.get("op") in PRESENCE else None)
        if c is not None and (test := _condition(entry, c, h)) is not None:
            rules.append((test, c["i"], h.get("target") == "row", h.get("colour")))

    def paint(idx: int) -> dict:
        out: dict = {}
        for test, col, whole, colour in rules:
            key = "row" if whole else str(col)
            if key not in out and test(idx):
                out[key] = colour
        return out

    return paint


def summary(entry: dict, q: str, filters: list[dict], col: int, reveal: bool, extra: dict | None = None) -> dict:
    """What is in one column, over the rows the search and filters leave. For a hidden column only how much is filled."""
    empty = {"filled": 0, "blank": 0}
    if entry["sheet"] is None:
        return empty
    entry = visible(entry, reveal)
    usable = [c for c in entry["columns"] if reveal or not c["sensitive"]]
    c = next((x for x in entry["columns"] if x["i"] == col), None)
    if c is None:
        return empty
    keep, _ = _kept(entry, q, filters, usable, extra)
    filled = [x for x in keep if _text(entry, x, c)]
    out = {"filled": len(filled), "blank": len(keep) - len(filled)}
    if c not in usable:
        return out
    counts: dict[str, list] = {}
    for idx in filled:
        for key, v in {norm(v): v for v in _cell_values(entry, idx, c) if v}.items():
            counts.setdefault(key, [v, 0])[1] += 1
    out["unique"] = len(counts)
    out["top"] = [{"v": v, "n": n} for v, n in sorted(counts.values(), key=lambda x: (-x[1], norm(x[0])))[:10]]
    kind = column_type(entry, c)
    if kind == "number":
        nums = [n for x in filled if (n := _numbers(entry, c)[x]) is not None]
        if nums:
            out["number"] = {"sum": sum(nums), "average": sum(nums) / len(nums), "min": min(nums), "max": max(nums)}
    if kind == "date":
        days = [d for x in filled for d in _dates(entry, c)[x]]
        if days:
            out["date"] = {"earliest": min(days).isoformat(), "latest": max(days).isoformat()}
    return out


def chart_rows(entry: dict, q: str, filters: list[dict], cols: list[int], reveal: bool, extra: dict | None = None) -> dict:
    """The cells a chart is drawn from: only the chosen columns, only what this person may see. Each row ends in "1",
    which is what a count counts."""
    if entry["sheet"] is None:
        return {"rows": []}
    entry = visible(entry, reveal)
    usable = [c for c in entry["columns"] if reveal or not c["sensitive"]]
    by_index = {c["i"]: c for c in usable}
    if any(i not in by_index for i in cols):
        return {"rows": []}
    keep, _ = _kept(entry, q, filters, usable, extra)
    return {"rows": [[_text(entry, x, by_index[i]) for i in cols] + ["1"] for x in keep]}


def locate(entry: dict, q: str, filters: list[dict], sorts: list[dict], reveal: bool, extra: dict | None, wanted) -> int:
    """The position, as shown, of the first row `wanted` says yes to. -1 when none is listed."""
    if entry["sheet"] is None:
        return -1
    entry = visible(entry, reveal)
    usable = [c for c in entry["columns"] if reveal or not c["sensitive"]]
    keep, _ = _kept(entry, q, filters, usable, extra)
    keep, _ = _arranged(entry, keep, usable, sorts, extra)
    return next((pos for pos, idx in enumerate(keep) if wanted(idx)), -1)


FIND_LIMIT = 5000


def find(entry: dict, q: str, filters: list[dict], sorts: list[dict], cols: list[int], text: str, reveal: bool,
         extra: dict | None = None) -> dict:
    """Where `text` appears in the shown columns: (row position in the list, column position on screen)."""
    word = norm(text)
    if entry["sheet"] is None or not word:
        return {"total": 0, "hits": []}
    entry = visible(entry, reveal)
    usable = [c for c in entry["columns"] if reveal or not c["sensitive"]]
    keep, _ = _kept(entry, q, filters, usable, extra)
    keep, _ = _arranged(entry, keep, usable, sorts, extra)
    by_index = {c["i"]: c for c in entry["columns"]}
    shown = [(n, by_index[i]) for n, i in enumerate(cols) if i in by_index]
    hits, total = [], 0
    for pos, idx in enumerate(keep):
        for n, c in shown:
            if word in norm(_show(c, _text(entry, idx, c), reveal)):
                total += 1
                if len(hits) < FIND_LIMIT:
                    hits.append([pos, n])
    return {"total": total, "hits": hits}


def _order(entry: dict, c: dict) -> list:
    kind = column_type(entry, c)
    if kind == "date":
        return [max(d).toordinal() if d else None for d in _dates(entry, c)]
    if kind == "number":
        return _numbers(entry, c)
    return [norm(_text(entry, x, c)) or None for x in range(len(entry["sheet"].rows))]


def _sorted(entry: dict, keep: list[int], usable: list[dict], sorts: list[dict]) -> list[int]:
    by_index = {c["i"]: c for c in usable}
    for s in reversed(sorts):  # stable sorts, the least important first
        c = by_index.get(s.get("col"))
        if c is None:
            continue
        order = _order(entry, c)
        blank = [x for x in keep if order[x] is None]
        rest = [x for x in keep if order[x] is not None]
        rest.sort(key=lambda x: order[x], reverse=s.get("dir") == "desc")
        keep = rest + blank  # empty cells last, whichever way it is sorted
    return keep


# ---------------- a selection of cells, rows and columns ----------------

FILTER_VALUES = 500  # most different values "show only these" can take from a selection


def _paste_safe(value: str) -> str:
    """One cell for the clipboard: no tabs or line breaks, and nothing a spreadsheet would run as a formula."""
    v = " ".join(value.split())
    if v[:1] in ("=", "@") or (v[:1] in ("+", "-") and cm._number(v) is None and not re.match(r"^\+?[\d\s().-]+$", v)):
        return "'" + v
    return v


def selection(entry: dict, q: str, filters: list[dict], sorts: list[dict], cols: list[int], blocks: list[dict],
              order: list[int], reveal: bool, copy: bool = False, extra: dict | None = None) -> dict:
    """What is selected: whole columns (`cols`, over every record the search and filters leave) together with blocks
    of cells (row numbers × columns). Returns the figures for the summary bar, or with `copy` the text to paste."""
    out = {"cells": 0, "rows": 0, "columns": 0, "records": 0, "filled": 0, "blank": 0, "unique": 0}
    if entry["sheet"] is None:
        return out
    entry = visible(entry, reveal)
    by_index = {c["i"]: c for c in entry["columns"]}
    usable = [c for c in entry["columns"] if reveal or not c["sensitive"]]
    keep, _ = _kept(entry, q, filters, usable, extra)
    keep, _ = _arranged(entry, keep, usable, sorts, extra)    # what is on screen, in the order it is shown
    kept = set(keep)
    at = {no: i for i, (no, _) in enumerate(entry["sheet"].rows)}
    picked: dict[int, set[int]] = {}  # column -> the row positions selected in it
    for c in cols:
        if c in by_index:
            picked.setdefault(c, set()).update(kept)
    for block in blocks:
        rows = {at[n] for n in block.get("rows", []) if n in at and at[n] in kept}
        if len(block.get("span") or []) == 2:
            first, last = block["span"]
            rows.update(keep[max(first, 0):max(last + 1, 0)])
        for c in block.get("cols", []):
            if c in by_index and rows:
                picked.setdefault(c, set()).update(rows)
    if not picked:
        return out
    chosen_rows = set().union(*picked.values())
    place = {c: n for n, c in enumerate(order)}
    columns = sorted(picked, key=lambda c: (place.get(c, len(place)), c))
    shown = lambda i, c: _show(by_index[c], _text(entry, i, by_index[c]), reveal)
    if copy:
        lines = ["\t".join(_paste_safe(by_index[c]["name"]) for c in columns)] if cols else []  # headings with whole columns
        for i in [x for x in keep if x in chosen_rows]:
            lines.append("\t".join(_paste_safe(shown(i, c)) if i in picked[c] else "" for c in columns))
        return {**out, "text": "\n".join(lines), "cells": sum(len(r) for r in picked.values()), "rows": len(chosen_rows)}
    texts = [shown(i, c) for c in columns for i in picked[c]]
    filled = [t for t in texts if t]
    out.update(cells=len(texts), rows=len(chosen_rows), columns=len(columns), records=len(chosen_rows), filled=len(filled),
               blank=len(texts) - len(filled), unique=len({norm(t) for t in filled}))
    kinds = {column_type(entry, by_index[c]) for c in columns}
    if kinds == {"number"}:
        nums = [n for c in columns for i in picked[c] if (n := _numbers(entry, by_index[c])[i]) is not None]
        if nums:
            out["number"] = {"sum": sum(nums), "average": sum(nums) / len(nums), "min": min(nums), "max": max(nums)}
    if kinds == {"date"}:
        days = [d for c in columns for i in picked[c] for d in _dates(entry, by_index[c])[i]]
        if days:
            out["date"] = {"earliest": min(days).isoformat(), "latest": max(days).isoformat()}
    if len(columns) == 1 and columns[0] in {c["i"] for c in usable}:  # for "show only these" and "leave these out"
        found = list({norm(v): v for i in picked[columns[0]] for v in _cell_values(entry, i, by_index[columns[0]])}.values())
        if len(found) <= FILTER_VALUES:
            out["values"] = found
    return out


def values(entry: dict, q: str, filters: list[dict], col: int, find: str, reveal: bool, extra: dict | None = None) -> dict:
    """The values list of one column: every value with how many rows have it, after the search and the *other*
    columns' filters (as a spreadsheet does it). `find` narrows the list."""
    empty = {"values": [], "distinct": 0}
    if entry["sheet"] is None:
        return empty
    entry = visible(entry, reveal)
    usable = [c for c in entry["columns"] if reveal or not c["sensitive"]]
    c = next((x for x in usable if x["i"] == col), None)
    if c is None:
        return empty
    keep, _ = _kept(entry, q, [f for f in filters if f.get("col") != col], usable, extra)
    counts: dict[str, list] = {}
    for idx in keep:
        for key, v in {norm(v): v for v in _cell_values(entry, idx, c)}.items():
            counts.setdefault(key, [v, 0])[1] += 1
    t = norm(find.strip())
    found = [(k, v, n) for k, (v, n) in counts.items() if not t or t in k]
    kind = column_type(entry, c)

    def order(item):
        k, v, _ = item
        if not v:
            return (2, 0, "")
        if kind == "number" and (num := cm._number(v)) is not None:
            return (0, num, "")
        if kind == "date" and (d := parse_date(v)):
            return (0, d.toordinal(), "")
        return (1, 0, k)

    found.sort(key=lambda item: (-item[2], order(item)))  # most frequent first; equal counts in natural order
    out = []
    for _, v, n in found[:MAX_VALUES]:
        d = parse_date(v) if kind == "date" else None
        out.append({"v": v, "n": n, **({"d": d.isoformat()} if d else {})})
    return {"values": out, "distinct": len(found)}


def search(entry: dict, q: str, filters: list[dict], sort: dict | None, offset: int, limit: int, reveal: bool,
           sorts: list[dict] | None = None, extra: dict | None = None,
           tag=None) -> dict:
    entry = visible(entry, reveal)
    sheet: Sheet = entry["sheet"]
    cols = entry["columns"]
    if sheet is None:
        return {"total": 0, "rows": []}
    usable = [c for c in cols if reveal or not c["sensitive"]]  # what cannot be shown cannot be searched either
    own = [c for c in usable if not c.get("activity")]
    keep, wanted = _kept(entry, q, filters, usable, extra)
    keep, heads = _arranged(entry, keep, usable, sorts or ([sort] if sort else []), extra)
    paint = _painter(entry, usable, (extra or {}).get("highlights") or [])
    page = keep[offset:offset + limit]
    words = [w for c, w in wanted if c is None]

    def hits(x: int) -> list[int]:  # the columns of this row where something searched for was found
        cells = sheet.rows[x][1]
        return [c["i"] for c in own if any(w in norm(cells[c["i"]]) for column, w in wanted if column in (None, c))]

    def row(x: int) -> dict:
        out = {"row": sheet.rows[x][0], "cells": [_show(c, _text(entry, x, c), reveal) for c in cols], "hits": hits(x)}
        if words and (extra or {}).get("messages") and entry.get("talk") is not None and (said := _said(entry, x, words)):
            out["said"] = said
        if painted := paint(x):
            out["paint"] = painted
        if tag is not None:
            out.update(tag(x))
        return out

    result = {"total": len(keep), "rows": [row(x) for x in page]}
    if heads is not None:
        result["groups"] = heads
    return result
