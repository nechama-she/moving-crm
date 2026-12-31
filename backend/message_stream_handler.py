"""Consume source-message DynamoDB streams into the CRM-owned message_states table."""

import json
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import boto3
from boto3.dynamodb.types import TypeDeserializer
from sqlalchemy import and_, case, delete, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import joinedload

from database import SessionLocal
from models import (AppSetting, Company, CustomerPageState, Lead, LeadContact, MessageState, MissedCallState, Task,
                    User, UserCompany)
import customer_page_states
from communication_associations import find_association
from meta_attachment_archiver import archive_meta_attachments
from realtime import publish_realtime_event


logger = logging.getLogger("moving-crm.message-stream")
logger.setLevel(logging.INFO)
_deserialize = TypeDeserializer().deserialize
IGNORED_CALL_NUMBERS_SETTING = "sales_work_queue.ignored_call_numbers"
# A rep's customer called the company's main line: the task's title, and the lead's priority (Settings > Priorities,
# "Call Request"), whose list in Follow-ups shows the task.
MAIN_LINE_TASK_TITLE = "Client called the company main line"
CALL_REQUEST_PRIORITY = 10
# BoxBot's chats, stored in conversations by the meta-webhook Lambda: the gorillahaulers.com website bot and the
# customer move page assistant.
BOT_PLATFORMS = {"website_gorillah_bot", "customer_page_bot"}


def _image(record: dict) -> dict:
    raw = ((record.get("dynamodb") or {}).get("NewImage") or {})
    return {key: _deserialize(value) for key, value in raw.items()}


def _digits(value) -> str:
    digits = "".join(character for character in str(value or "") if character.isdigit())
    return digits[-10:] if len(digits) >= 10 else digits


def _ignored_call_numbers(db) -> dict[str, set[str]]:
    row = db.query(AppSetting).filter(AppSetting.key == IGNORED_CALL_NUMBERS_SETTING).first()
    if not row or not row.value:
        return {}
    try:
        values = json.loads(row.value)
    except (TypeError, ValueError):
        logger.warning("Invalid ignored call numbers setting")
        return {}
    ignored: dict[str, set[str]] = {}
    for value in values:
        if isinstance(value, dict):
            number = _digits(value.get("number"))
            direction = str(value.get("direction") or "both").strip().lower()
        else:
            number = _digits(value)
            direction = "both"
        if number and direction in {"from", "to", "both"}:
            ignored.setdefault(number, set()).add(direction)
    return ignored


def _is_ignored(db, client_identifier: str, company_identifier: str) -> bool:
    ignored = _ignored_call_numbers(db)
    return (
        bool(ignored.get(client_identifier, set()) & {"from", "both"})
        or bool(ignored.get(company_identifier, set()) & {"to", "both"})
    )


def _occurred_at(value) -> datetime:
    numeric = float(value)
    if numeric > 10_000_000_000:
        numeric /= 1000
    return datetime.fromtimestamp(numeric, tz=timezone.utc)


def _channel(record: dict, item: dict) -> str:
    arn = str(record.get("eventSourceARN") or "")
    if ":table/sms_messages/stream/" in arn:
        return "sms"
    if ":table/conversations/stream/" not in arn:
        raise ValueError(f"Unsupported DynamoDB stream ARN: {arn}")
    platform = str(item.get("platform") or "messenger").strip().lower()
    return platform if platform in {"messenger", "instagram"} else "messenger"


def _direction(channel: str, item: dict) -> str:
    if channel == "sms":
        value = str(item.get("direction") or "").strip().lower()
        sender = str(item.get("sales_name") or "").strip().lower()
        if value == "draft" or sender in {"ai", "assistant", "bot"}:
            return "ignored"
        if value in {"received", "inbound"}:
            return "inbound"
        if value in {"sent", "outbound"}:
            return "outbound"
    role = str(item.get("role") or "").strip().lower()
    if role in {"ai", "assistant", "bot"}:
        return "ignored"
    return "inbound" if role in {"user", "client", "customer"} else "outbound"


def _conversation_identifiers(channel: str, item: dict) -> tuple[str, str]:
    if channel == "sms":
        return _digits(item.get("phone_number")), _digits(item.get("company_number"))
    return str(item.get("user_id") or "").strip(), str(item.get("page_id") or "").strip()


def _log_sql(db, operation: str, statement) -> None:
    compiled = statement.compile(dialect=db.bind.dialect, compile_kwargs={"literal_binds": False})
    logger.info("message_states SQL operation=%s statement=%s params=%s", operation, compiled, compiled.params)


def _valid_explicit_lead_id(db, value) -> str | None:
    lead_id = str(value or "").strip()
    if not lead_id:
        return None
    return lead_id if db.query(Lead.id).filter(Lead.id == lead_id).first() else None


def _lead_has_phone(phone: str):
    """The condition for a lead with this phone (10 digits), its main one or an extra one."""
    normalized_lead_phone = func.right(func.regexp_replace(Lead.phone, r"\D", "", "g"), 10)
    return or_(normalized_lead_phone == phone,
               Lead.id.in_(select(LeadContact.lead_id).where(LeadContact.kind == "phone", LeadContact.normalized == phone)))


def _call_lead_id(db, item: dict, client_identifier: str, company_identifier: str) -> str | None:
    """The one lead a call belongs to: named on it, linked to its numbers, or the only lead they match; else None."""
    lead_id = _valid_explicit_lead_id(db, item.get("lead_id"))
    if not lead_id:
        association = find_association(db, "phone", client_identifier, company_identifier)
        lead_id = association.lead_id if association else None
    return lead_id or _resolve_sms_lead_id(db, item)


def _clear_customer_page(db, lead_id: str | None) -> None:
    """The rep's text or call clears the Customer page and Customer chat row of the one lead it belongs to; with no
    single lead, none: other leads with the same phone keep theirs."""
    if lead_id:
        customer_page_states.clear(db, CustomerPageState.lead_id == lead_id)


def _resolve_sms_lead_id(db, item: dict) -> str | None:
    client_phone = _digits(item.get("phone_number"))
    destination_phone = _digits(item.get("company_number"))
    if not client_phone or not destination_phone:
        return None

    normalized_company_phone = func.right(func.regexp_replace(Company.phone, r"\D", "", "g"), 10)
    normalized_rep_phone = func.right(func.regexp_replace(User.phone, r"\D", "", "g"), 10)
    rows = (
        db.query(Lead.id)
        .join(Company, Company.id == Lead.company_id)
        .outerjoin(User, User.id == Lead.assigned_to)
        .filter(
            _lead_has_phone(client_phone),
            or_(normalized_company_phone == destination_phone, normalized_rep_phone == destination_phone),
        )
        .limit(2)
        .all()
    )
    return rows[0][0] if len(rows) == 1 else None


def _resolve_meta_lead_id(db, item: dict) -> str | None:
    user_id = str(item.get("user_id") or "").strip()
    page_id = str(item.get("page_id") or "").strip()
    if not user_id or not page_id:
        return None
    rows = (
        db.query(Lead.id)
        .join(Company, Company.id == Lead.company_id)
        .filter(or_(Lead.facebook_user_id == user_id, Lead.instagram_user_id == user_id), Company.facebook_page_id == page_id)
        .limit(2)
        .all()
    )
    return rows[0][0] if len(rows) == 1 else None


def _display_row(db, inserted: dict, item: dict) -> dict:
    lead = None
    if inserted.get("lead_id"):
        lead = (
            db.query(Lead)
            .options(joinedload(Lead.company), joinedload(Lead.assignee))
            .filter(Lead.id == inserted["lead_id"])
            .first()
        )
    company = lead.company.name if lead and lead.company else ""
    destination_number = _digits(inserted["company_identifier"]) if inserted["channel"] == "sms" else ""
    destination_name = ""
    if destination_number:
        rep = next((name for name, phone in db.query(User.name, User.phone).all() if _digits(phone) == destination_number), "")
        destination_company = next((name for name, phone in db.query(Company.name, Company.phone).all() if _digits(phone) == destination_number), "")
        destination_name = rep or destination_company or "Unknown number"
    return {
        "channel": inserted["channel"],
        "message_id": inserted["message_id"],
        "lead_id": inserted.get("lead_id") or "",
        "client_identifier": inserted["client_identifier"],
        "client": lead.full_name if lead else inserted["client_identifier"],
        "client_number": _digits(inserted["client_identifier"]) if inserted["channel"] == "sms" else "",
        "message": str(item.get("text") or ""),
        "attachments": item.get("attachments") or [],
        "rep": lead.assignee.name if lead and lead.assignee else "Unassigned",
        "company": company,
        "destination_number": destination_number,
        "destination_name": destination_name,
        "occurred_at": inserted["occurred_at"].isoformat(),
    }


def _call_display_row(db, inserted: dict) -> dict:
    lead = None
    if inserted.get("lead_id"):
        lead = (
            db.query(Lead)
            .options(joinedload(Lead.company), joinedload(Lead.assignee))
            .filter(Lead.id == inserted["lead_id"])
            .first()
        )
    ring_number = _digits(inserted["company_identifier"])
    rep = next(
        (name for name, phone in db.query(User.name, User.phone).all() if _digits(phone) == ring_number),
        "",
    )
    company = next(
        (name for name, phone in db.query(Company.name, Company.phone).all() if _digits(phone) == ring_number),
        "",
    )
    ring_target = rep or company or "Unknown number"
    return {
        "call_id": inserted["call_id"],
        "lead_id": inserted.get("lead_id") or "",
        "client_identifier": inserted["client_identifier"],
        "company_identifier": inserted["company_identifier"],
        "client": lead.full_name if lead else inserted["client_identifier"],
        "rep": lead.assignee.name if lead and lead.assignee else "Unassigned",
        "company": lead.company.name if lead and lead.company else "",
        "ring_number": ring_number,
        "ring_target": ring_target,
        "missed_count": inserted["missed_count"],
        "first_missed_at": inserted["first_missed_at"].isoformat(),
        "latest_missed_at": inserted["latest_missed_at"].isoformat(),
    }


def _add_main_line_task(db, lead_id: str | None, company_identifier: str, item: dict) -> None:
    """The customer called the company's main line, not their rep's: a call task for the rep, on Call Request. Calls
    while it is open are added to its notes, so the lead has one task, due since the first call."""
    lead = db.query(Lead).filter(Lead.id == lead_id).with_for_update().first() if lead_id else None
    if (not lead or not lead.assignee or not lead.company or _digits(lead.company.phone) != company_identifier
            or _digits(lead.assignee.phone) == company_identifier):
        return
    called_at = _occurred_at(item["timestamp"])
    try:
        zone = ZoneInfo(lead.company.timezone or "America/New_York")
    except (ValueError, ZoneInfoNotFoundError):
        zone = ZoneInfo("America/New_York")
    local = called_at.astimezone(zone)
    call = (f"Called {lead.company.name} on {local:%b} {local.day}, {local.hour % 12 or 12}:{local:%M %p %Z}. "
            f"{'Answered' if item.get('answered') else 'Not answered'}.")
    tasks = db.query(Task).filter(Task.lead_id == lead.id, Task.title == MAIN_LINE_TASK_TITLE).all()
    if any(call in task.notes for task in tasks):
        return  # The stream can send a call again.
    open_task = next((task for task in tasks if task.status != "done"), None)
    if open_task:
        open_task.notes = f"{open_task.notes}\n{call}".strip()
    else:
        db.add(Task(lead_id=lead.id, title=MAIN_LINE_TASK_TITLE, task_type="call", notes=call,
                    due_at=called_at, due_date=local.date().isoformat()))
    if lead.priority != CALL_REQUEST_PRIORITY:
        from followup_tasks import sync
        lead.priority = CALL_REQUEST_PRIORITY
        sync(db, lead)
    db.info["followup_tasks_changed"] = True


def _process_call_record(db, record: dict, item: dict, event_id: str) -> tuple[bool, dict | None]:
    call_id = str(item.get("message_id") or "").strip()
    timestamp = item.get("timestamp")
    client_identifier = _digits(item.get("phone_number"))
    company_identifier = _digits(item.get("company_number"))
    if not call_id or timestamp is None or not client_identifier or not company_identifier:
        logger.warning("Skipping call without complete identifiers")
        return False, None

    if _is_ignored(db, client_identifier, company_identifier):
        logger.info("Ignoring call with configured number client=%s destination=%s", client_identifier, company_identifier)
        return True, None

    is_inbound = str(item.get("direction") or "").strip().lower() == "inbound"
    is_missed_inbound = is_inbound and item.get("answered") is False
    lead_id = _call_lead_id(db, item, client_identifier, company_identifier)
    if is_inbound:
        _add_main_line_task(db, lead_id, company_identifier, item)
    state_filter = (
        MissedCallState.client_identifier == client_identifier,
        MissedCallState.company_identifier == company_identifier,
    )
    if not is_missed_inbound:
        _clear_customer_page(db, lead_id)
        clear_statement = delete(MissedCallState).where(*state_filter).returning(MissedCallState.call_id)
        _log_sql(db, "clear_missed_calls", clear_statement)
        removed_ids = [row[0] for row in db.execute(clear_statement).all()]
        if not removed_ids:
            return True, {
                "type": "call_activity_changed",
                "event_id": f"stream:{event_id}",
                "action": "recorded",
            }
        return True, {
            "type": "missed_call_state_changed",
            "event_id": f"stream:{event_id}",
            "action": "remove",
            "call_ids": removed_ids,
            "count_delta": -1,
        }

    occurred_at = _occurred_at(timestamp)
    state_already_exists = db.query(MissedCallState.call_id).filter(*state_filter).first() is not None
    statement = insert(MissedCallState).values(
        client_identifier=client_identifier,
        company_identifier=company_identifier,
        call_id=call_id,
        lead_id=lead_id,
        missed_count=1,
        first_missed_at=occurred_at,
        latest_missed_at=occurred_at,
    )
    statement = statement.on_conflict_do_update(
        index_elements=[MissedCallState.client_identifier, MissedCallState.company_identifier],
        set_={
            "call_id": statement.excluded.call_id,
            "lead_id": func.coalesce(statement.excluded.lead_id, MissedCallState.lead_id),
            # A source item can arrive first as INSERT and again as MODIFY.
            # Count a call only when its call id differs from the latest one.
            "missed_count": case(
                (MissedCallState.call_id != statement.excluded.call_id, MissedCallState.missed_count + 1),
                else_=MissedCallState.missed_count,
            ),
            "latest_missed_at": statement.excluded.latest_missed_at,
        },
    ).returning(
        MissedCallState.client_identifier,
        MissedCallState.company_identifier,
        MissedCallState.call_id,
        MissedCallState.lead_id,
        MissedCallState.missed_count,
        MissedCallState.first_missed_at,
        MissedCallState.latest_missed_at,
    )
    _log_sql(db, "upsert_missed_call", statement)
    inserted = dict(db.execute(statement).mappings().one())
    return True, {
        "type": "missed_call_state_changed",
        "event_id": f"stream:{event_id}",
        "action": "upsert",
        "row": _call_display_row(db, inserted),
        "count_delta": 0 if state_already_exists else 1,
    }


def _customer_page_chat(db, record: dict):
    """The customer's message in the customer page chat: their Customer page row moves on to Chat. Returns the
    realtime event to send after the commit (None when nothing changed), or False when the record is not one."""
    if record.get("eventName") not in {"INSERT", "MODIFY"} or ":table/conversations/stream/" not in str(record.get("eventSourceARN") or ""):
        return False
    item = _image(record)
    access_id = customer_page_states.chat_access_id(item)
    if access_id is None or item.get("timestamp") is None:
        return False
    lead_id = customer_page_states.advance_to_chat(db, access_id, _occurred_at(item["timestamp"]))
    return customer_page_states.row_event(db, lead_id) if lead_id else None


def _process_record(db, record: dict, event_id: str) -> tuple[bool, dict | None]:
    if record.get("eventName") not in {"INSERT", "MODIFY"}:
        return False, None
    item = _image(record)
    arn = str(record.get("eventSourceARN") or "")
    if ":table/calls/stream/" in arn:
        if str(item.get("record_type") or "call").lower() != "call":
            return False, None
        return _process_call_record(db, record, item, event_id)
    if str(item.get("record_type") or "message").lower() != "message":
        return False, None
    # BoxBot's chats (the website bot and the customer page assistant) answer on their own:
    # their conversations show in the inbox but never become unanswered messages or first-contact work.
    if str(item.get("platform") or "").strip().lower() in BOT_PLATFORMS:
        return False, None

    message_id = str(item.get("message_id") or "").strip()
    timestamp = item.get("timestamp")
    if not message_id or timestamp is None:
        logger.warning("Skipping source record without message_id/timestamp")
        return False, None

    channel = _channel(record, item)
    direction = _direction(channel, item)
    client_identifier, company_identifier = _conversation_identifiers(channel, item)
    lead_id = _valid_explicit_lead_id(db, item.get("lead_id"))
    if not lead_id and channel == "sms":
        association = find_association(db, channel, client_identifier, company_identifier)
        lead_id = association.lead_id if association else None
    if not lead_id:
        # A Messenger or Instagram chat's lead: the one with its id (facebook_user_id or instagram_user_id).
        lead_id = _resolve_sms_lead_id(db, item) if channel == "sms" else _resolve_meta_lead_id(db, item)
    # Every message (the customer's, a rep's or the chat's) goes live to the chat boxes that show it (handler).
    live_leads = _text_chat_leads(db, item) if channel == "sms" else [lead_id] if lead_id else []
    if live_leads:
        db.info["lead_message"] = (live_leads, channel, direction == "inbound" and record.get("eventName") == "INSERT", item)

    if direction == "ignored":
        logger.info("Ignoring automated %s message role=%s", channel, item.get("role"))
        return True, None
    if not client_identifier or not company_identifier:
        logger.warning("Skipping %s message without complete conversation identifiers", channel)
        return False, None

    if channel == "sms" and _is_ignored(db, client_identifier, company_identifier):
        logger.info("Ignoring SMS with configured number client=%s destination=%s", client_identifier, company_identifier)
        return True, None

    if channel in {"messenger", "instagram"} and item.get("attachments"):
        archived = archive_meta_attachments(
            db,
            lead_id=lead_id,
            channel=channel,
            message_id=message_id,
            attachments=item.get("attachments"),
            occurred_at=_occurred_at(timestamp),
        )
        if archived:
            logger.info("Archived %d %s attachments for lead %s message %s", archived, channel, lead_id, message_id)

    conversation_filter = (
        MessageState.channel == channel,
        MessageState.client_identifier == client_identifier,
        MessageState.company_identifier == company_identifier,
    )

    # An outbound reply resolves the current unanswered inbound message. Outbound
    # messages are events, not durable state rows. Manually ended rows remain.
    if direction == "outbound":
        # The customer page's own verification code text is not the rep contacting the customer.
        if not (channel == "sms" and customer_page_states.is_verification_code_text(item.get("text"))):
            _clear_customer_page(db, lead_id)
        clear_statement = delete(MessageState).where(
            *conversation_filter,
            MessageState.conversation_ended.is_(False),
        ).returning(MessageState.message_id)
        _log_sql(db, "clear_answered", clear_statement)
        clear_result = db.execute(clear_statement)
        removed_ids = [row[0] for row in clear_result.all()]
        logger.info(
            "message_states SQL response operation=clear_answered rowcount=%s channel=%s client_identifier=%s company_identifier=%s",
            len(removed_ids),
            channel,
            client_identifier,
            company_identifier,
        )
        event = None
        if removed_ids:
            event = {
                "type": "message_state_changed",
                "event_id": f"stream:{event_id}",
                "action": "remove",
                "channel": channel,
                "message_ids": removed_ids,
                "count_delta": {"unanswered": -len(removed_ids), "ended": 0},
            }
        else:
            event = {
                "type": "message_activity_changed",
                "event_id": f"stream:{event_id}",
                "action": "recorded",
                "channel": channel,
            }
        return True, event

    # A new inbound message reopens an ended conversation and replaces any older
    # unanswered inbound, keeping exactly one current row per conversation.
    replace_statement = delete(MessageState).where(*conversation_filter).returning(
        MessageState.message_id, MessageState.conversation_ended
    )
    _log_sql(db, "remove_previous_state", replace_statement)
    replace_result = db.execute(replace_statement)
    replaced = [dict(row._mapping) for row in replace_result.all()]
    logger.info(
        "message_states SQL response operation=remove_previous_state rowcount=%s channel=%s client_identifier=%s company_identifier=%s",
        len(replaced),
        channel,
        client_identifier,
        company_identifier,
    )
    statement = insert(MessageState).values(
        channel=channel,
        message_id=message_id,
        lead_id=lead_id,
        client_identifier=client_identifier,
        company_identifier=company_identifier,
        direction=direction,
        conversation_ended=False,
        occurred_at=_occurred_at(timestamp),
    )
    statement = statement.on_conflict_do_update(
        index_elements=[MessageState.channel, MessageState.message_id],
        set_={
            "lead_id": func.coalesce(statement.excluded.lead_id, MessageState.lead_id),
            "direction": statement.excluded.direction,
            "occurred_at": statement.excluded.occurred_at,
        },
    ).returning(
        MessageState.channel,
        MessageState.message_id,
        MessageState.lead_id,
        MessageState.client_identifier,
        MessageState.company_identifier,
        MessageState.direction,
        MessageState.conversation_ended,
        MessageState.occurred_at,
    )
    _log_sql(db, "upsert_inbound", statement)
    inserted = dict(db.execute(statement).mappings().one())
    logger.info("message_states SQL response operation=upsert_inbound row=%s", inserted)
    prior_unanswered = sum(not row["conversation_ended"] for row in replaced)
    prior_ended = len(replaced) - prior_unanswered
    return True, {
        "type": "message_state_changed",
        "event_id": f"stream:{event_id}",
        "action": "upsert",
        "row": _display_row(db, inserted, item),
        "removed_message_ids": [row["message_id"] for row in replaced],
        "count_delta": {"unanswered": 1 - prior_unanswered, "ended": -prior_ended},
    }


def _text_chat_leads(db, item: dict) -> list[str]:
    """The leads whose chat box shows a text, as it reads them: its phone, on its company's or its rep's Aircall line.
    The newest lead first (the one its notice is for)."""
    phone, number_id = _digits(item.get("phone_number")), str(item.get("number_id") or "").strip()
    if not phone or not number_id:
        return []
    lead_phone = func.right(func.regexp_replace(Lead.phone, r"\D", "", "g"), 10)
    rows = (
        db.query(Lead.id)
        .outerjoin(Company, Company.id == Lead.company_id)
        .outerjoin(User, User.id == Lead.assigned_to)
        .filter(lead_phone == phone, or_(Company.aircall_number_id == number_id, User.aircall_number_id == number_id))
        .order_by(Lead.created_at.desc())
        .all()
    )
    return [row[0] for row in rows]


def _publish_lead_message(db, lead_ids: list[str], channel: str, notify: bool, item: dict) -> None:
    """A new message, for each lead whose chat box shows it, to the users who can open the lead's chat, as the lead page
    lets them (admins of its company or of every company, and the lead's own rep): their open chat box shows it,
    else, for the customer's new message (notify), it is a notice: for the first lead only (a text on several leads:
    the newest). One query: the leads' names and users."""
    in_company = exists().where(UserCompany.user_id == User.id, UserCompany.company_id == Lead.company_id)
    every_company = ~exists().where(UserCompany.user_id == User.id)
    rows = (
        db.query(Lead.id, Lead.full_name, Lead.assigned_to, User.id)
        .join(User, or_(
            and_(User.role == "admin", or_(Lead.company_id.is_(None), in_company, every_company)),
            and_(User.role == "sales_rep", User.id == Lead.assigned_to),
        ))
        .filter(Lead.id.in_(lead_ids))
        .all()
    )
    leads: dict[str, tuple[str, str | None, list[str]]] = {}
    for lead_id, name, rep_id, user_id in rows:
        leads.setdefault(lead_id, (name or "", rep_id, []))[2].append(user_id)
    # Whose leads it is on, for the admins' two bells (realtime_handler.for_user): none when one of them is unassigned.
    reps = [rep_id for _, rep_id, _ in leads.values()]
    rep_ids = list(dict.fromkeys(reps)) if all(reps) else []
    for lead_id, (name, _, user_ids) in leads.items():
        publish_realtime_event({"type": "lead_message", "user_ids": user_ids, "rep_ids": rep_ids, "lead_id": lead_id, "client": name,
                                "channel": channel, "notify": notify and lead_id == lead_ids[0], "message": item})


def handler(event, context):
    db = SessionLocal()
    processed = 0
    failures = []
    realtime_events = []
    try:
        for record in event.get("Records") or []:
            event_id = str(((record.get("dynamodb") or {}).get("SequenceNumber")) or "")
            try:
                chat_event = _customer_page_chat(db, record)
                if chat_event is not False:
                    db.commit()
                    processed += 1
                    if chat_event:
                        realtime_events.append(chat_event)
                    continue
                was_processed, realtime_event = _process_record(db, record, event_id)
                item = _image(record)
                # SMS task matching can use Aircall's number ID even when the
                # message-state table cannot build a phone-number pair.
                task_only_sms = (
                    not was_processed
                    and record.get("eventName") in {"INSERT", "MODIFY"}
                    and ":table/sms_messages/stream/" in str(record.get("eventSourceARN") or "")
                    and str(item.get("record_type") or "message").lower() == "message"
                    and bool(item.get("message_id"))
                    and item.get("timestamp") is not None
                    and bool(item.get("number_id"))
                    and bool(item.get("phone_number"))
                )
                if was_processed or task_only_sms:
                    from first_contact_state import record_contact
                    channel = "calls" if ":table/calls/stream/" in str(record.get("eventSourceARN")) else _channel(record, item)
                    contact_removed = record_contact(db, channel, item)
                    db.commit()
                    if db.info.pop('followup_tasks_changed', False):
                        realtime_events.append({"type": "followup_tasks_changed"})
                    if contact_removed:
                        realtime_events.append({"type": "first_contact_ignored"})
                    customer_page_cleared = customer_page_states.cleared_event(db)
                    if customer_page_cleared:
                        realtime_events.append(customer_page_cleared)
                    processed += 1
                    if realtime_event:
                        realtime_events.append(realtime_event)
                lead_message = db.info.pop("lead_message", None)
                if lead_message and was_processed:
                    _publish_lead_message(db, *lead_message)
            except Exception:
                db.rollback()
                db.info.pop('followup_tasks_changed', None)
                db.info.pop('customer_page_cleared', None)
                db.info.pop('lead_message', None)
                logger.exception("Failed message stream record %s", event_id)
                failures.append({"itemIdentifier": event_id})
        if realtime_events:
            # The batch is the admins'. A customer page step on an assigned lead goes by itself: once to each admin and
            # to the lead's rep.
            batch = [event for event in realtime_events if not event.get("rep_ids")]
            for event in realtime_events:
                if event.get("rep_ids"):
                    publish_realtime_event(event)
            if batch:
                publish_realtime_event({"type": "sales_work_queue_batch", "events": batch})
        logger.info("Processed %d message state records; failures=%d realtime_events=%d", processed, len(failures), len(realtime_events))
        return {"batchItemFailures": failures}
    finally:
        db.close()
