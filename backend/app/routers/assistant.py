"""The chat behind the assistant button. See app/assistant.py for what it can see."""
import logging
from datetime import datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import assistant, audit
from ..config import get_settings
from ..db import get_db
from ..models import AuditLog, User
from ..security import current_user

log = logging.getLogger("datahub")
router = APIRouter(prefix="/api", tags=["assistant"])
ACTION = "Question asked"


class Turn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    text: str = Field(max_length=8000)


class ChatIn(BaseModel):
    messages: list[Turn] = Field(min_length=1, max_length=40)


def _asked_today(db: Session, user: User) -> int:
    india = timezone(timedelta(hours=5, minutes=30))
    midnight = datetime.combine(datetime.now(india).date(), time(), tzinfo=india)
    return db.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.user_id == user.id, AuditLog.action == ACTION, AuditLog.at >= midnight)) or 0


@router.post("/assistant/chat")
def chat(body: ChatIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not assistant.enabled():
        raise HTTPException(404, "Not found")
    last = body.messages[-1]
    if last.role != "user" or not last.text.strip() or len(last.text) > 1000:
        raise HTTPException(422, "Ask a question of up to 1,000 characters.")
    limit, used = get_settings().ask_daily_limit, _asked_today(db, user)
    if used >= limit:
        raise HTTPException(429, f"You have asked {limit} questions today, which is the limit. Try again tomorrow.")
    # recorded before the AI is called, so a failed call still counts towards the limit
    audit.log(db, user, ACTION, detail=last.text.strip())
    db.commit()
    try:
        reply, looked = assistant.answer(db, user, [m.model_dump() for m in body.messages])
    except Exception:
        log.exception("the assistant request failed")
        raise HTTPException(502, "The AI service could not be reached. Try again in a moment.")
    return {"reply": reply, "looked_up": looked, "left": max(0, limit - used - 1)}
