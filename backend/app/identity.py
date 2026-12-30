"""Who a row of a master sheet is about, independently of where it is in the table. IDs and row numbers are given
out again at every rebuild, so comments and "keep my place" go by what the person or company is known by.

A record has strong keys (LinkedIn, email, phone) and weak ones (name and company). Two records are the same when
they share a strong key (an address or number counts even if one of them has no name yet), or share a weak one and at
least one of them has no strong key. Keys are only ever kept or
sent as digests: they are made from contact details that not everyone may see."""
import hashlib
import hmac
import re

from .config import get_settings
from .rows import norm

_EMAIL = re.compile(r"[^\s;,<>()]+@[^\s;,<>()]+\.[A-Za-z]{2,}")


def _digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:32]


def _link(url: str) -> str:
    return re.sub(r"^(https?://)?([a-z]{2,3}\.)?(www\.)?", "", url.strip().lower()).split("?")[0].rstrip("/")


def reader(entry: dict, view: str):
    """A function from a row's position to what it is known by. `entry` is the table as built, before any masking."""
    cells = entry["sheet"].rows
    at = {c["name"]: c["i"] for c in entry["columns"]}
    company_view = view in ("companies", "firmographics")

    def read(idx: int) -> dict:
        row = cells[idx][1]
        get = lambda name: str(row[at[name]]).strip() if name in at else ""
        strong, weak = [], []
        if company_view:
            strong += ["cl:" + _link(get("LinkedIn (company)"))] if get("LinkedIn (company)") else []
            weak += ["co:" + norm(get("Company"))] if norm(get("Company")) else []
            weak += ["web:" + _link(get("Website"))] if get("Website") else []
        else:
            name = norm(get("Name") or get("Person"))
            first = (name.split() or [""])[0]
            if get("LinkedIn (person)"):
                strong.append("li:" + _link(get("LinkedIn (person)")))
            reached = [f"em:{e.lower()}" for e in _EMAIL.findall(get("Email"))]
            reached += [f"ph:{d[-10:]}" for part in re.split(r"[;,]", get("Phone")) if len(d := re.sub(r"\D", "", part)) >= 7]
            strong += [f"{k}|{first}" for k in reached]
            if first:   # so that a record that had no name yet is still the same one once it has
                weak += [f"{k}|" for k in reached]
            if name:
                weak.append(f"nc:{name}|{norm(get('Company'))}")
        return {"s": [_digest(k) for k in strong], "w": [_digest(k) for k in weak]}

    return read


def same(a: dict, b: dict) -> bool:
    if set(a["s"]) & (set(b["s"]) | set(b["w"])) or set(b["s"]) & set(a["w"]):
        return True
    return (not a["s"] or not b["s"]) and bool(set(a["w"]) & set(b["w"]))


def people_reader(entry: dict, people: dict, view: str):
    """As `reader`, but the rows of the messages view are about the person they were sent to."""
    if view != "messages":
        return reader(entry, view)
    read = reader(people, "people")
    at = next(c["i"] for c in entry["columns"] if c["name"] == "ID")
    mine = next(c["i"] for c in people["columns"] if c["name"] == "ID")
    where = {row[mine]: i for i, (_, row) in enumerate(people["sheet"].rows)}
    empty = {"s": [], "w": []}
    return lambda idx: read(where[entry["sheet"].rows[idx][1][at]]) if entry["sheet"].rows[idx][1][at] in where else empty


def seal(keys: dict) -> dict:
    """The keys as the browser may hold them, to find the same record again: useless for guessing what they were made from."""
    secret = get_settings().secret_key.encode()
    mark = lambda k: hmac.new(secret, k.encode(), hashlib.sha256).hexdigest()[:24]
    return {kind: [mark(k) for k in keys[kind]] for kind in ("s", "w")}
