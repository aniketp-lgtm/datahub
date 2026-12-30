"""What the assistant uses to search a master sheet: describing its columns, and turning filters named by
column into DataHub's own filters."""
import re

from .config import get_settings
from .contacts import hide_contacts
from .rows import norm

# Only these columns' values are ever sent: categories, never who a record is about.
_CATEGORY = re.compile(r"\b(job ?title|designation|role|seniority|function|department|industry|sector|city|location|country|"
                       r"state|region|status|stage|engagement|employees?|company size|revenue|category|type|from project)\b", re.I)
_NEVER = re.compile(r"e-?mail|phone|mobile|linkedin|website|url|address|message|reply|note|about|description|\bname\b|\bid\b", re.I)
MAX_SENT_VALUES, MAX_COLUMNS = 60, 120

TEXT_OPS = ("is_one_of", "is_not_one_of", "contains", "not_contains", "empty", "filled")
NUMBER_OPS = ("eq", "neq", "gt", "gte", "lt", "lte", "between")
DATE_OPS = ("on", "before", "after", "between", "today", "yesterday", "this_week", "last_week", "this_month",
            "last_month", "this_year", "last_year", "last_days")

class Unclear(ValueError):
    """The question could not be turned into filters that mean what was asked."""


def enabled() -> bool:
    s = get_settings()
    return s.ask_enabled and bool(s.ask_model_id)


def describe_table(entry: dict, usable: list[dict]) -> list[dict]:
    """What the AI is told about one view. `entry` must already be the table as this person may see it."""
    out = []
    for c in usable[:MAX_COLUMNS]:
        if c.get("activity"):
            continue
        name = hide_contacts(c["name"])[:80]
        info = {"name": name, "type": c.get("type") or "text"}
        if _CATEGORY.search(c["name"]) and not _NEVER.search(c["name"]) and not c["sensitive"]:
            seen: dict[str, list] = {}
            for _, cells in entry["sheet"].rows:
                v = cells[c["i"]]
                if v and len(v) <= 60:
                    seen.setdefault(norm(v), [v, 0])[1] += 1
            common = sorted(seen.values(), key=lambda x: -x[1])[:MAX_SENT_VALUES]
            info["values"] = [hide_contacts(v) for v, _ in common]
            if len(seen) > MAX_SENT_VALUES:
                info["more_values"] = len(seen) - MAX_SENT_VALUES
        out.append(info)
    return out


def to_search(plan: dict, columns: list[dict], reveal: bool = False) -> tuple[list[dict], list[dict]]:
    """The AI's filters as DataHub's own column filters and condition groups. Anything that does not fit is an error:
    leaving a filter out would give a confident, wrong number."""
    by_name = {norm(c["name"]): c for c in columns if not c.get("activity")}
    filters: list[dict] = []
    groups: list[dict] = []
    wanted = plan.get("filters") or []
    if not isinstance(wanted, list) or len(wanted) > 8:
        raise Unclear("That question needs too many filters. Try a simpler one.")
    for f in wanted:
        if not isinstance(f, dict):
            raise Unclear("The filters could not be read.")
        c = by_name.get(norm(str(f.get("column", ""))))
        op = str(f.get("op", ""))
        values = [str(v)[:200] for v in (f.get("values") or [])][:50]
        if c is None:
            raise Unclear(f"There is no column called “{str(f.get('column', ''))[:60]}” that you can filter on.")
        kind = c.get("type") or "text"
        if c["sensitive"] and not reveal and op not in ("empty", "filled"):
            raise Unclear(f"You cannot search inside “{c['name']}”: it is hidden for view-only access.")
        cond = lambda o, a="", b="": {"op": o, "a": a, "b": b}
        single = lambda x: {"col": c["i"], "op": "cond", "join": "and", "conds": [x]}
        if op in ("empty", "filled"):
            filters.append(single(cond(op)))
        elif op in ("is_one_of", "is_not_one_of") and values:
            filters.append({"col": c["i"], "op": "in" if op == "is_one_of" else "not_in", "values": values})
        elif op in ("contains", "not_contains") and values and all(v.strip() for v in values):
            if op == "contains" and len(values) > 1:
                groups.append({"join": "or", "rules": [{"col": c["i"], **cond(op, v)} for v in values[:10]]})
            else:
                filters += [single(cond(op, v)) for v in values]
        elif (kind == "number" and op in NUMBER_OPS) or (kind == "date" and op in DATE_OPS):
            boxes = 2 if op == "between" else 0 if op.startswith(("this_", "last_w", "last_m", "last_y")) or op in ("today", "yesterday") else 1
            if len(values) < boxes or not all(v.strip() for v in values[:boxes]):
                raise Unclear(f"The value to compare “{c['name']}” with is missing.")
            for v in values[:boxes]:
                ok = re.fullmatch(r"\d{4}-\d{2}-\d{2}" if kind == "date" and op != "last_days" else r"-?\d+(\.\d+)?", v.strip())
                if not ok:
                    raise Unclear(f"“{v[:40]}” is not a value “{c['name']}” can be compared with.")
            filters.append(single(cond(op, *[v.strip() for v in values[:boxes]])))
        else:
            raise Unclear(f"“{c['name']}” cannot be filtered that way.")
    return filters, groups
