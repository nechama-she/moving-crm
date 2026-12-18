import json
import logging
import os
import urllib.request
import urllib.error

import boto3
from boto3.dynamodb.conditions import Key, Attr
from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from auth import get_current_user
from database import get_db
from db import conversations_table
from models import Lead, User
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

@router.get("/{user_id}")
def get_messenger_messages(user_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Fetch Messenger messages for a user from the conversations table."""
    if user.role == "sales_rep" and not db.query(Lead.id).filter(Lead.assigned_to == user.id, Lead.facebook_user_id == user_id).first():
        raise HTTPException(status_code=403, detail="This conversation is not on one of your leads")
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


def send_meta_message(user_id: str, message: str, page_id: str) -> None:
    """Send a message from the page to a Messenger or Instagram user, with the page's sending token."""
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
