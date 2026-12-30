"""The Ask box on the Master sheets screen. See app/ask.py for what the AI is and is not told."""
import logging
import uuid
from datetime import datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import ask, audit, records
from .. import master as lib
from .. import permissions as perm
from ..config import get_settings
from ..db import get_db
from ..models import AuditLog, User
from ..security import current_user
from .master import _combined, _light, _table
from .records import SearchIn

log = logging.getLogger("datahub")
router = APIRouter(prefix="/api", tags=["ask"])
ACTION = "Question asked"


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=300)
    projects: list[uuid.UUID] = Field(min_length=1, max_length=50)


def _asked_today(db: Session, user: User) -> int:
    india = timezone(timedelta(hours=5, minutes=30))
    midnight = datetime.combine(datetime.now(india).date(), time(), tzinfo=india)
    return db.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.user_id == user.id, AuditLog.action == ACTION, AuditLog.at >= midnight)) or 0


@router.post("/master/ask")
def ask_question(body: AskIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not ask.enabled():
        raise HTTPException(404, "Not found")
    ids = list(dict.fromkeys(body.projects))
    if len(ids) == 1:
        ps = [perm.get_project(db, user, ids[0])]
        m, reveal = _light(db, ps[0].id), perm.can_upload(db, user, ps[0])
    else:
        ps, m, _, _, reveal = _combined(db, user, ",".join(str(i) for i in ids))
    if m is None:
        raise HTTPException(409, "The master sheet is still being built. Ask again in a moment.")
    limit, used = get_settings().ask_daily_limit, _asked_today(db, user)
    if used >= limit:
        raise HTTPException(429, f"You have asked {limit} questions today, which is the limit. Try again tomorrow.")
    # recorded before the AI is called, so a failed call still counts towards the limit
    audit.log(db, user, ACTION, project_id=ps[0].id if len(ps) == 1 else None,
              detail=f"{body.question.strip()} · {', '.join(sorted(p.name for p in ps))}")
    db.commit()

    def table_for(view: str, search: SearchIn) -> tuple[dict, list[dict]]:
        table = _table(m, view, reveal, search)
        return table, records.typed_columns(table)

    stats = m.report.get("stats", {})
    views = ["people"] + [v for v in ("companies", "messages") if stats.get(v, 0)]
    by_company = m.grain == "company"   # a sheet of companies only: the main view is one row per company
    if by_company:
        views = [v for v in views if v != "companies"]
    described, columns = {}, {}
    for view in views:
        table, typed = table_for(view, SearchIn())
        columns[view] = typed
        described[view] = ask.describe_table(table, [c for c in typed if reveal or not c["sensitive"]])

    try:
        plan = ask.call_model(body.question.strip(), described, records.today().isoformat(),
                              "companies" if by_company else "people")
    except ask.Unclear as exc:
        raise HTTPException(422, str(exc))
    except Exception:
        log.exception("the AI request failed")
        raise HTTPException(502, "The AI service could not be reached. Try again, or use the filters.")

    left = max(0, limit - used - 1)
    if not isinstance(plan, dict) or plan.get("view") not in views:
        raise HTTPException(422, "The AI's answer could not be read. Try wording the question differently.")
    if str(plan.get("cannot_answer") or "").strip():
        return {"answered": False, "message": str(plan["cannot_answer"]).strip()[:300], "left": left}
    view = plan["view"]
    try:
        filters, groups = ask.to_search(plan, columns[view])
        words = str(plan.get("search") or "").strip()[:200]
        search = SearchIn(q=words, filters=filters, groups=groups, messages=bool(words) and view != "messages", limit=1)
        by = None
        if plan.get("action") == "breakdown":
            name = str(plan.get("group_by") or "")
            by = next((c for c in columns[view] if c["name"].casefold() == name.casefold() and not c.get("activity")
                       and (reveal or not c["sensitive"])), None)
            if by is None:
                raise ask.Unclear(f"There is no column called “{name[:60]}” to break this down by.")
    except ask.Unclear as exc:
        raise HTTPException(422, str(exc))

    table, _ = table_for(view, search)
    kept = [x.model_dump() for x in search.filters]
    total = records.search(table, search.q, kept, None, 0, 1, reveal, extra=search.extra())["total"]
    noun = {"people": ("person", "people"), "companies": ("company", "companies"), "messages": ("message", "messages")}["companies" if by_company and view == "people" else view]
    message = f"{total:,} {noun[0] if total == 1 else noun[1]} match."
    if total == 1:
        message = f"1 {noun[0]} matches."
    out = {"answered": True, "message": message, "total": total, "view": view, "left": left,
           # what the table is then filtered by, by column name, so the person can see and change it
           "state": {"q": search.q, "filters": [{**f.model_dump(exclude_unset=True), "col": _name(columns[view], f.col)} for f in search.filters],
                     "groups": [{"join": g.join, "rules": [{**r.model_dump(), "col": _name(columns[view], r.col)} for r in g.rules]}
                                for g in search.groups]}}
    if by is not None:
        summary = records.summary(table, search.q, kept, by["i"], reveal, search.extra())
        out["breakdown"] = {"column": by["name"], "top": summary.get("top", []), "values": summary.get("unique", 0),
                            "blank": summary.get("blank", 0)}
    return out


def _name(columns: list[dict], i: int) -> str:
    return next(c["name"] for c in columns if c["i"] == i)
