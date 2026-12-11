"""Settings > Messenger & Instagram chat: each user's own switch, for the leads assigned to them, and (admins only) the system's and
the switch for leads with no rep. meta-webhook calls the chat for a Messenger or Instagram message only when every level is on: the
system, the page's company (routes/companies.py), the lead's rep (or, with no rep, the unassigned leads' switch) and
the lead."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from auth import get_current_user
from database import get_db
from models import AppSetting, User

router = APIRouter(prefix="/api/messenger-chat", tags=["Messenger chat"])

# app_settings rows, "true" or "false"; a missing row is on.
ADMIN_SETTINGS = {"system": "messenger_chat.system", "unassigned": "messenger_chat.unassigned"}


class Switches(BaseModel):
    enabled: Optional[bool] = None
    system: Optional[bool] = None
    unassigned: Optional[bool] = None


def _admin_rows(db: Session) -> dict:
    """The admins' switches' rows, read in one query, by name."""
    rows = {row.key: row for row in db.query(AppSetting).filter(AppSetting.key.in_(ADMIN_SETTINGS.values()))}
    return {name: rows.get(key) for name, key in ADMIN_SETTINGS.items()}


def _switches(user: User, admin_rows: dict | None) -> dict:
    result = {"enabled": user.messenger_chat_enabled is not False}
    for name, row in (admin_rows or {}).items():
        result[name] = not row or row.value != "false"
    return result


@router.get("")
def get_switches(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _switches(user, _admin_rows(db) if user.role == "admin" else None)


# get_current_user loads the user in this request's session, so setting it and committing saves it.
@router.put("")
def set_switches(body: Switches, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    admin_rows = None
    if user.role == "admin":
        admin_rows = _admin_rows(db)
    elif body.system is not None or body.unassigned is not None:
        raise HTTPException(status_code=403, detail="Admin access required")
    if body.enabled is not None:
        user.messenger_chat_enabled = body.enabled
    for name, row in (admin_rows or {}).items():
        value = getattr(body, name)
        if value is not None:
            row = admin_rows[name] = row or AppSetting(key=ADMIN_SETTINGS[name])
            row.value = "true" if value else "false"
            db.add(row)
    result = _switches(user, admin_rows)  # before the commit, which expires what was loaded
    db.commit()
    return result
