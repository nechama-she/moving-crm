import json
import logging
import os
import urllib.request
import urllib.error
import uuid
from datetime import datetime, timezone
from typing import Literal

import boto3
from boto3.dynamodb.conditions import Key, Attr
from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import or_
from sqlalchemy.orm import Session

from auth import get_current_user, require_admin
from database import get_db
from db import conversations_table
from models import AppSetting, Company, Lead, User
from libs.common.ssm import get_ssm_cached

logger = logging.getLogger("moving-crm")

router = APIRouter(prefix="/api/meta/messenger", tags=["Messenger"])

GRAPH_API_VERSION = "v18.0"
ACCOUNTS_API_VERSION = "v24.0"
GRAPH_API_URL = f"https://graph.facebook.com/{GRAPH_API_VERSION}"

# ---------------------------------------------------------------------------
# Page-token helpers
# ---------------------------------------------------------------------------


_page_token_cache: dict[str, str] = {}
_dynamo = boto3.resource("dynamodb", region_name="us-east-1")
_cache_table = _dynamo.Table("cache")


def _get_page_token(page_id: str) -> str:
    """Get page token from memory, DynamoDB cache (shared with meta-webhook), or /me/accounts."""
    if page_id in _page_token_cache:
        return _page_token_cache[page_id]

    # Try DynamoDB cache first (meta-webhook stores tokens here)
    try:
        resp = _cache_table.get_item(Key={"cache_key": f"page_token:{page_id}"})
        item = resp.get("Item")
        if item and item.get("value"):
            _page_token_cache[page_id] = item["value"]
            print(f"Page token for {page_id} found in DynamoDB cache")
            return item["value"]
    except Exception as exc:
        print(f"DynamoDB cache lookup failed: {exc}")

    # Fallback to /me/accounts
    user_token = (os.environ.get("COMMENTS_DETECTION_USER_TOKEN") or get_ssm_cached("/meta-webhook/COMMENTS_DETECTION_USER_TOKEN")).strip()
    if not user_token:
        raise HTTPException(status_code=500, detail="Missing Meta user token")
    url = f"https://graph.facebook.com/{ACCOUNTS_API_VERSION}/me/accounts?access_token={user_token}"
    print(f"Fetching page token from /me/accounts for page_id={page_id}")
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(f"Failed to fetch page tokens from Meta: {exc}")
        raise HTTPException(status_code=502, detail="Failed to fetch page token") from exc
    for page in data.get("data", []):
        if page.get("id") == page_id:
            token = page["access_token"]
            _page_token_cache[page_id] = token
            return token
    raise HTTPException(status_code=400, detail=f"Page {page_id} not found for this Meta user")


# ---------------------------------------------------------------------------
# GET  /{user_id}  — fetch Messenger messages
# ---------------------------------------------------------------------------

def check_rep_chat(db: Session, user: User, user_id: str) -> None:
    """A rep reads only the chats of their own leads. For Messenger and Instagram alike, a lead's chat is the one with
    either of its ids: the lead page asks for both kinds of messages with each id, and most leads have only the first."""
    if user.role == "sales_rep" and not db.query(Lead.id).filter(
            Lead.assigned_to == user.id, or_(Lead.facebook_user_id == user_id, Lead.instagram_user_id == user_id)).first():
        raise HTTPException(status_code=403, detail="This conversation is not on one of your leads")


@router.get("/{user_id}")
def get_messenger_messages(user_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Fetch Messenger messages for a user from the conversations table."""
    check_rep_chat(db, user, user_id)
    try:
        items = []
        response = conversations_table.query(
            KeyConditionExpression=Key("user_id").eq(user_id),
            FilterExpression=Attr("platform").eq("messenger"),
            ScanIndexForward=True,
        )
        items.extend(response.get("Items", []))
        while "LastEvaluatedKey" in response:
            response = conversations_table.query(
                KeyConditionExpression=Key("user_id").eq(user_id),
                FilterExpression=Attr("platform").eq("messenger"),
                ScanIndexForward=True,
                ExclusiveStartKey=response["LastEvaluatedKey"],
            )
            items.extend(response.get("Items", []))
        return {"messages": items}
    except ClientError as e:
        logger.error("DynamoDB conversations error: %s", e)
        raise HTTPException(status_code=502, detail="Could not fetch conversations")


# ---------------------------------------------------------------------------
# POST /chat-reply  — the chat's (AI) reply to a Messenger or Instagram message
# ---------------------------------------------------------------------------

# The chat answers leads made from then on (10:30 New York time).
CHAT_START = datetime(2026, 12, 11, 15, 30, tzinfo=timezone.utc)


class ChatReply(BaseModel):
    # None: no lead was found for the chat, so the AI was not asked; saved not sent, with that as the reason.
    lead_id: str | None = Field(default=None, max_length=36)
    platform: Literal["messenger", "instagram"]
    user_id: str = Field(min_length=1, max_length=100)  # the customer's Messenger or Instagram id
    page_id: str = Field(min_length=1, max_length=100)
    text: str = ""  # Never refused for its length: Facebook's own refusal, when over its limit, is the reason shown.
    # The AI's failure instead of a reply (meta-webhook's "error: ..."), or meta-webhook's own before asking it: saved
    # not sent, with it as the reason.
    ai_error: str = ""
    # The customer's message answered: its id (a reply is sent once per message) and time (ms; the reply just after).
    reply_to: str = Field(min_length=1, max_length=255)
    timestamp: int

    @model_validator(mode="after")
    def reply_or_error(self):
        if self.lead_id and not self.text.strip() and not self.ai_error.strip():
            raise ValueError("a reply or the AI's error is needed")
        return self


def _chat_off(db: Session, lead: Lead, company: Company | None) -> str | None:
    """Why the chat may not send to this lead (the first switch that is off), or None when every switch is on."""
    settings = {row.key: row.value for row in db.query(AppSetting).filter(
        AppSetting.key.in_(("messenger_chat.system", "messenger_chat.unassigned")))}
    if settings.get("messenger_chat.system") == "false":
        return "The chat is off for all messages (Settings > Messenger & Instagram chat)"
    if company and company.messenger_chat_enabled is False:
        return f"The chat is off for {company.name} (Companies page)"
    if lead.assigned_to:
        rep = db.get(User, lead.assigned_to)
        if rep and rep.messenger_chat_enabled is False:
            return f"The chat is off for {rep.name}'s leads (their own switch)"
    elif settings.get("messenger_chat.unassigned") == "false":
        return "The chat is off for leads with no rep"
    if lead.messenger_chat_enabled is False:
        return "The chat is off for this lead"
    created = lead.created_at if not lead.created_at or lead.created_at.tzinfo else lead.created_at.replace(tzinfo=timezone.utc)
    if not created or created < CHAT_START:
        return "The lead is from before the chat started (Dec 11, 2026)"
    return None


def _send_error(exc: Exception) -> str:
    """Facebook's or the CRM's words for why a message was not sent."""
    if isinstance(exc, HTTPException):
        return str(exc.detail)
    if isinstance(exc, urllib.error.HTTPError):
        try:
            return "Facebook: " + json.loads(exc.read().decode("utf-8", "replace"))["error"]["message"]
        except (ValueError, KeyError, TypeError):
            return f"Facebook refused it (error {exc.code})"
    return f"Could not reach Facebook ({type(exc).__name__})"


@router.post("/chat-reply")
def send_chat_reply(body: ChatReply, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    """meta-webhook's chat reply to a customer's message: sent from the page when every chat switch is on, and saved
    in the conversation either way, with whether it was sent and, if not, why (send_status, send_error)."""
    # Never refused: whatever happened, the reply is saved, so the chat shows it or why there is none.
    lead = db.get(Lead, body.lead_id) if body.lead_id else None
    # The page's company decides the company switch; a chat may be connected to a lead of another company.
    company = (db.query(Company).filter(Company.facebook_page_id == body.page_id).first()
               or (db.get(Company, lead.company_id) if lead and lead.company_id else None))
    # Once per customer message, also when the call comes again.
    try:
        _cache_table.put_item(Item={"cache_key": f"chat-reply:{body.reply_to}", "value": "1"},
                              ConditionExpression="attribute_not_exists(cache_key)")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return {"status": "duplicate", "message_id": None, "reason": "Already answered"}
        raise
    if body.ai_error.strip():
        # The AI failed, or meta-webhook did before asking it (an attachment only, the lead lookup failing).
        reason = f"The AI did not answer: {body.ai_error.strip()[:1000]}"
    elif not body.lead_id:
        reason = "No lead was found for this chat, so the AI did not answer"
    elif lead is None:
        reason = f"The chat's lead ({body.lead_id}) is not in the CRM"
    else:
        reason = _chat_off(db, lead, company)
    if reason is None and os.getenv("CHAT_REPLY_DRY_RUN", "true").strip().lower() != "false":
        reason = "Dev does not send messages to customers"  # Also when the setting is missing: never sent by mistake.
    message_id = None
    if reason is None:
        try:
            message_id = send_meta_message(body.user_id, body.text, body.page_id)
        except Exception as exc:  # noqa: BLE001 - every failure is shown on the reply
            reason = _send_error(exc)
            logger.warning("Chat reply to %s not sent: %s", body.user_id, reason)
    item = {"user_id": body.user_id, "timestamp": body.timestamp + 1, "message_id": message_id or f"ai-{uuid.uuid4()}",
            "text": body.text, "platform": body.platform, "page_id": body.page_id, "role": "assistant",
            "record_type": "message", "send_status": "not_sent" if reason else "sent"}
    if lead:
        item["lead_id"] = lead.id
    if reason:
        item["send_error"] = reason
    conversations_table.put_item(Item=item)
    return {"status": item["send_status"], "message_id": message_id, "reason": reason}


# ---------------------------------------------------------------------------
# POST /{user_id}  — send Messenger message
# ---------------------------------------------------------------------------

class MessengerSendRequest(BaseModel):
    message: str
    page_id: str


@router.post("/{user_id}")
def send_messenger_message(user_id: str, req: MessengerSendRequest):
    """Send a Messenger message to a user."""
    if not req.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty")
    send_meta_message(user_id, req.message.strip(), req.page_id)
    return {"ok": True}


SEND_TOKEN_SSM_PREFIX = "/meta-webhook/messenger-send-token/"


def _get_send_page_token(page_id: str) -> str:
    """The page's token for sending messages to clients: saved by hand in Parameter Store, one entry per page
    (SEND_TOKEN_SSM_PREFIX + page id). Read on every send and never written or deleted here; nothing else uses it."""
    name = f"{SEND_TOKEN_SSM_PREFIX}{page_id}"
    try:
        token = boto3.client("ssm", region_name=os.getenv("AWS_REGION", "us-east-1")).get_parameter(
            Name=name, WithDecryption=True)["Parameter"]["Value"].strip()
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ParameterNotFound":
            logger.error("Could not read %s: %s", name, exc)
            raise HTTPException(status_code=502, detail="Could not read the page's sending token") from exc
        token = ""
    if not token:
        raise HTTPException(status_code=500, detail=f"No sending token is saved for page {page_id} ({name})")
    return token


def send_meta_message(user_id: str, message: str, page_id: str) -> str | None:
    """Send a message from the page to a Messenger or Instagram user, with the page's sending token. Returns
    Facebook's id for it."""
    token = _get_send_page_token(page_id)
    url = f"{GRAPH_API_URL}/me/messages?access_token={token}"
    payload = {
        "recipient": {"id": user_id},
        "messaging_type": "RESPONSE",
        "message": {"text": message},
    }
    data = json.dumps(payload).encode("utf-8")
    http_req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(http_req, timeout=10) as resp:
            logger.info("Messenger sent to %s", user_id)
            return _sent_id(resp)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        logger.error("Messenger send error %s: %s", exc.code, body)
        # Retry once, with the sending token read again
        token = _get_send_page_token(page_id)
        url = f"{GRAPH_API_URL}/me/messages?access_token={token}"
        http_req2 = urllib.request.Request(
            url, data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(http_req2, timeout=10) as resp2:
            logger.info("Messenger sent (retry) to %s", user_id)
            return _sent_id(resp2)


def _sent_id(resp) -> str | None:
    """Facebook's id for the message it sent (message_id of its answer)."""
    try:
        return json.loads(resp.read().decode("utf-8") or "{}").get("message_id") or None
    except (ValueError, AttributeError):
        return None
