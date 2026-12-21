"""Privacy: the notice, and my data."""
import json

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, privacy
from ..db import get_db
from ..models import ConsentRecord, User
from ..security import current_user

router = APIRouter(prefix="/api/privacy", tags=["privacy"])


@router.get("/notice")
def notice(user: User = Depends(current_user), db: Session = Depends(get_db)):
    admins = [{"name": n, "email": e} for n, e in db.execute(
        select(User.name, User.email).where(User.system_role == "admin", User.is_active).order_by(User.name))]
    history = db.scalars(select(ConsentRecord).where(ConsentRecord.user_id == user.id).order_by(ConsentRecord.at.desc()))
    return {"version": privacy.NOTICE_VERSION, "sections": [{"title": t, "text": x} for t, x in privacy.NOTICE],
            "grievance_email": privacy.contact_email(), "admins": admins,
            "accepted_version": user.notice_version, "accepted_at": user.notice_at,
            "history": [{"action": c.action, "version": c.version, "at": c.at} for c in history]}


@router.post("/notice/accept")
def accept(user: User = Depends(current_user), db: Session = Depends(get_db)):
    privacy.accept_notice(db, user)
    db.commit()
    return {"ok": True}


@router.get("/my-data")
def my_data(user: User = Depends(current_user), db: Session = Depends(get_db)):
    data = privacy.export(db, user)
    audit.log(db, user, "Personal data downloaded")
    db.commit()
    return Response(json.dumps(data, indent=2, ensure_ascii=False), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="my-datahub-data.json"'})
