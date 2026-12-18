import logging

from boto3.dynamodb.conditions import Key, Attr
from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException

from sqlalchemy.orm import Session

from auth import get_current_user
from database import get_db
from db import conversations_table
from models import Lead, User

logger = logging.getLogger("moving-crm")

router = APIRouter(prefix="/api/meta/instagram", tags=["Instagram"])


# ---------------------------------------------------------------------------
# GET  /{user_id}  — fetch Instagram messages
# ---------------------------------------------------------------------------

@router.get("/{user_id}")
def get_instagram_messages(user_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Fetch Instagram messages for a user from the conversations table."""
    if user.role == "sales_rep" and not db.query(Lead.id).filter(Lead.assigned_to == user.id, Lead.instagram_user_id == user_id).first():
        raise HTTPException(status_code=403, detail="This conversation is not on one of your leads")
    try:
        items = []
        response = conversations_table.query(
            KeyConditionExpression=Key("user_id").eq(user_id),
            FilterExpression=Attr("platform").eq("instagram"),
            ScanIndexForward=True,
        )
        items.extend(response.get("Items", []))
        while "LastEvaluatedKey" in response:
            response = conversations_table.query(
                KeyConditionExpression=Key("user_id").eq(user_id),
                FilterExpression=Attr("platform").eq("instagram"),
                ScanIndexForward=True,
                ExclusiveStartKey=response["LastEvaluatedKey"],
            )
            items.extend(response.get("Items", []))
        return {"messages": items}
    except ClientError as e:
        logger.error("DynamoDB conversations error: %s", e)
        raise HTTPException(status_code=502, detail="Could not fetch Instagram messages")
