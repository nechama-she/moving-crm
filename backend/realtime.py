"""Publish compact CRM activity events to connected admin browsers."""

import logging
import os
from decimal import Decimal

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from notice_store import save_notices

logger = logging.getLogger("moving-crm")


def publish_customer_update(lead_id: str) -> None:
    # Invalidation only. Customer details still require a valid portal session.
    publish_realtime_event({'type': 'customer_move_updated', 'customer_lead_id': lead_id})
    publish_report_update(lead_id)


def publish_move_change(lead_id: str, origin: str = '', change: str = '', by: str = '', name: str = '') -> None:
    # Every open customer page of the move (customer or rep) loads its details again, except the page whose save it was,
    # and shows what changed and who changed it (the customer or the moving team, by name). Only the move's own pages
    # receive it.
    publish_realtime_event({'type': 'customer_move_updated', 'customer_lead_id': lead_id, 'origin': origin,
                            'change': change, 'by': by, 'name': name})


def publish_report_update(lead_id: str) -> None:
    publish_realtime_event({'type': 'report_updated', 'report_lead_id': lead_id})


def _json_default(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def publish_lead_assigned(lead, by_user_id: str | None = None) -> None:
    """After the assignment is committed: the notice for whoever the lead was just assigned to (none when they took it
    themselves)."""
    if lead.assigned_to and lead.assigned_to != by_user_id:
        publish_realtime_event({"type": "lead_assigned", "lead_id": lead.id, "full_name": lead.full_name or "",
                                "company_name": lead.company.name if lead.company else "", "user_ids": [lead.assigned_to]})


def publish_realtime_event(payload: dict) -> None:
    function_name = os.getenv("REALTIME_FUNCTION_NAME", "")
    if not function_name:
        return
    save_notices(payload)
    try:
        boto3.client("lambda").invoke(
            FunctionName=function_name,
            InvocationType="Event",
            Payload=__import__("json").dumps(
                {"action": "broadcast", "payload": payload},
                default=_json_default,
            ).encode(),
        )
    except (BotoCoreError, ClientError, TypeError, ValueError) as exc:
        logger.warning("Realtime publish failed without failing the primary request: %s", exc)
