"""The phones that get the CRM's notices as phone notifications (phone_push)."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

import phone_push
from auth import get_current_user
from models import User

router = APIRouter(prefix="/api/phone-notifications", tags=["Phone notifications"])


class PhoneKeys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class Phone(BaseModel):
    """A browser's push subscription, as it gives it."""
    endpoint: str = Field(max_length=2000)
    keys: PhoneKeys


def notice_user(user: User = Depends(get_current_user)) -> User:
    if user.role not in ("admin", "sales_rep"):
        raise HTTPException(status_code=403, detail="Only admins and sales reps get notifications")
    return user


@router.get("/key")
def get_key(user: User = Depends(notice_user)):
    return {"key": phone_push.public_key()}


@router.post("")
def save_phone(body: Phone, user: User = Depends(notice_user)):
    try:
        phone_push.save_phone(user, body.endpoint, body.keys.p256dh, body.keys.auth)
    except ValueError:
        raise HTTPException(status_code=400, detail="This phone's notification address is not valid")
    return {"ok": True}
