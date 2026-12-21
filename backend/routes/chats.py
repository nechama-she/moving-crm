"""Unified latest-message inbox across SMS, Messenger, Instagram, and the website chat bot."""

import logging
import base64
import json
from datetime import datetime, timezone

from botocore.exceptions import ClientError
from boto3.dynamodb.conditions import Attr, Key
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, joinedload

from auth import get_current_user
from database import get_db
from db import calls_table, conversations_table, sms_messages_table
from libs.common.phone import normalize_digits
from libs.common.phone import phone_variants
from models import CommunicationAssociation, Company, Email, EmailLead, Lead, LeadContact, PublicMoveAccess, User, UserCompany

logger = logging.getLogger("moving-crm")
router = APIRouter(prefix="/api/chats", tags=["Chats"])
DONE_CURSOR = {"__done": True}
SMS_TIMESTAMP_INDEX = "record-type-timestamp-index"
META_TIMESTAMP_INDEX = "record-type-timestamp-index"
CALLS_TIMESTAMP_INDEX = "record-type-timestamp-index"
# BoxBot's gorillahaulers.com chat. The meta-webhook Lambda stores its messages in
# conversations with this platform and the CRM lead_id once the chat made a lead.
WEBSITE_PLATFORM = "website_gorillah_bot"
# BoxBot's assistant on the customer move page, stored the same way. page_id is the company name, user_id is
# cp-<access_id> for the customer and cp-rep-<access_id> for the rep: two conversations on the same lead.
CUSTOMER_PAGE_PLATFORM = "customer_page_bot"
BOT_PLATFORMS = {WEBSITE_PLATFORM, CUSTOMER_PAGE_PLATFORM}
META_PLATFORMS = {"messenger", "instagram", *BOT_PLATFORMS}


def _user_company_ids(user: User, db: Session) -> list[str]:
    if user.role == "sales_rep":
        # A rep's conversations match their leads as an admin's inbox does; only the rep's own leads are kept.
        return [row[0] for row in db.query(Company.id).all()]
    rows = db.query(UserCompany.company_id).filter(UserCompany.user_id == user.id).all()
    if rows:
        return [row[0] for row in rows]
    if user.role == "admin":
        return [row[0] for row in db.query(Company.id).all()]
    return []


# A rep's page keeps reading the shared message stream until it holds a page of the rep's own conversations, up to
# this many reads per request; the cursor goes on from where it stopped.
REP_PAGE_READS = 10


def _check_inbox_user(user: User) -> None:
    if user.role not in {"admin", "sales_rep"}:
        raise HTTPException(status_code=403, detail="Only admins and sales reps can view the inbox")


def _rep_lead(db: Session, user: User, lead_id: str | None) -> bool:
    return bool(lead_id) and db.query(Lead.id).filter(Lead.id == lead_id, Lead.assigned_to == user.id).first() is not None


def _rep_pages(read_page, cursor: str, limit: int, key) -> dict:
    """Pages read on from the cursor (each holding only the rep's conversations) until together they make a page."""
    kept: dict = {}
    page = {"next_cursor": cursor, "has_more": True}
    for _ in range(REP_PAGE_READS):
        page = read_page(page["next_cursor"])
        for item in page["items"]:
            if key(item) not in kept or kept[key(item)]["timestamp"] < item["timestamp"]:
                kept[key(item)] = item
        if len(kept) >= limit or not page["has_more"]:
            break
    return {"items": sorted(kept.values(), key=lambda item: item["timestamp"], reverse=True),
            "next_cursor": page["next_cursor"], "has_more": page["has_more"]}


def _query_meta_page(start_key: dict | None, limit: int) -> tuple[list[dict], dict | None]:
    kwargs: dict = {
        "IndexName": META_TIMESTAMP_INDEX,
        "KeyConditionExpression": Key("record_type").eq("message"),
        "ScanIndexForward": False,
        "Limit": limit,
    }
    if start_key:
        kwargs["ExclusiveStartKey"] = start_key
    response = conversations_table.query(**kwargs)
    return response.get("Items", []), response.get("LastEvaluatedKey")


def _query_sms_page(start_key: dict | None, limit: int) -> tuple[list[dict], dict | None]:
    kwargs: dict = {
        "IndexName": SMS_TIMESTAMP_INDEX,
        "KeyConditionExpression": Key("record_type").eq("message"),
        "ScanIndexForward": False,
        "Limit": limit,
    }
    if start_key:
        kwargs["ExclusiveStartKey"] = start_key
    response = sms_messages_table.query(**kwargs)
    return response.get("Items", []), response.get("LastEvaluatedKey")


def _encode_cursor(meta_key: dict | None, sms_key: dict | None) -> str:
    # DynamoDB pagination keys can contain Decimal values. Serializing through
    # DynamoDB's typed format preserves them for ExclusiveStartKey on the next page.
    typed = TypeSerializer().serialize({"meta": meta_key, "sms": sms_key})
    payload = json.dumps(typed, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[dict | None, dict | None]:
    if not cursor:
        return None, None
    try:
        padding = "=" * (-len(cursor) % 4)
        typed = json.loads(base64.urlsafe_b64decode(cursor + padding))
        payload = TypeDeserializer().deserialize(typed)
        return payload.get("meta"), payload.get("sms")
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid chats cursor") from exc


def _timestamp(value) -> float:
    try:
        timestamp = float(value or 0)
        # Meta records may use milliseconds while SMS records use seconds.
        # Normalize both to epoch seconds before comparing across platforms.
        return timestamp / 1000 if timestamp >= 1_000_000_000_000 else timestamp
    except (TypeError, ValueError):
        return 0


def _lead_time(lead: Lead) -> datetime:
    return lead.updated_at or lead.created_at or datetime.min


def _phone(value) -> str:
    digits = normalize_digits(str(value or ""))
    return digits[-10:] if len(digits) >= 10 else digits


def _automated_sender(message: dict) -> str:
    value = str(message.get("sales_name") or message.get("role") or "").strip().lower()
    return "AI" if value in {"ai", "assistant", "bot"} else ""


@router.get("/calls")
def get_latest_calls(
    cursor: str = Query(default=""),
    limit: int = Query(default=50, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _check_inbox_user(user)
    company_ids = _user_company_ids(user, db)
    if not company_ids:
        return {"items": [], "next_cursor": "", "has_more": False}
    if user.role == "sales_rep":
        return _rep_pages(lambda page: _calls_page(page, limit, company_ids, db, user.id), cursor, limit,
                          lambda item: item["call_id"])
    return _calls_page(cursor, limit, company_ids, db)


def _calls_page(cursor: str, limit: int, company_ids: list[str], db: Session, rep_id: str = "") -> dict:
    """A page of calls; with rep_id, only the calls on that rep's leads."""
    start_key, _ = _decode_cursor(cursor)
    kwargs: dict = {
        "IndexName": CALLS_TIMESTAMP_INDEX,
        "KeyConditionExpression": Key("record_type").eq("call"),
        "ScanIndexForward": False,
        "Limit": limit,
    }
    if start_key:
        kwargs["ExclusiveStartKey"] = start_key
    try:
        response = calls_table.query(**kwargs)
    except ClientError as exc:
        logger.error("Could not load calls: %s", exc)
        raise HTTPException(status_code=502, detail="Could not fetch calls") from exc
    records = response.get("Items", [])
    next_key = response.get("LastEvaluatedKey")

    client_phones = {_phone(item.get("phone_number")) for item in records if _phone(item.get("phone_number"))}
    destination_phones = {_phone(item.get("company_number")) for item in records if _phone(item.get("company_number"))}
    associations = (
        db.query(CommunicationAssociation).filter(
            CommunicationAssociation.channel == "phone",
            CommunicationAssociation.client_identifier.in_(client_phones),
            CommunicationAssociation.company_identifier.in_(destination_phones),
        ).all()
        if client_phones and destination_phones else []
    )
    association_by_key = {(row.client_identifier, row.company_identifier): row.lead_id for row in associations}
    association_lead_ids = {row.lead_id for row in associations}
    normalized_lead_phone = func.right(func.regexp_replace(Lead.phone, r"\D", "", "g"), 10)
    extra_phone_leads = select(LeadContact.lead_id).where(LeadContact.kind == "phone", LeadContact.normalized.in_(client_phones))
    leads = (
        db.query(Lead)
        .options(joinedload(Lead.company), joinedload(Lead.assignee), joinedload(Lead.contacts))
        .filter(Lead.company_id.in_(company_ids), or_(normalized_lead_phone.in_(client_phones), Lead.id.in_(extra_phone_leads),
                                                       Lead.id.in_(association_lead_ids)))
        .all()
        if client_phones or association_lead_ids else []
    )
    leads = list(dict.fromkeys(leads))  # Joined extras repeat a lead once per extra.
    leads_by_id = {lead.id: lead for lead in leads}
    leads_by_phone: dict[str, list[Lead]] = {}
    for lead in leads:
        for phone in {_phone(lead.phone), *(_phone(row.value) for row in lead.contacts if row.kind == "phone")}:
            leads_by_phone.setdefault(phone, []).append(lead)

    company_rows = db.query(Company).filter(Company.id.in_(company_ids)).all()
    company_names_by_phone = {
        _phone(company.phone): company.name
        for company in company_rows
        if _phone(company.phone)
    }
    company_number_ids_by_phone = {
        _phone(company.phone): str(company.aircall_number_id or "").strip()
        for company in company_rows
        if _phone(company.phone) and str(company.aircall_number_id or "").strip()
    }
    rep_rows = db.query(User).all()
    rep_names_by_phone = {
        _phone(rep.phone): rep.name
        for rep in rep_rows
        if _phone(rep.phone)
    }
    rep_number_ids_by_phone = {
        _phone(rep.phone): str(rep.aircall_number_id or "").strip()
        for rep in rep_rows
        if _phone(rep.phone) and str(rep.aircall_number_id or "").strip()
    }

    items = []
    for record in records:
        client_phone = _phone(record.get("phone_number"))
        company_phone = _phone(record.get("company_number"))
        matches = []
        for lead in leads_by_phone.get(client_phone, []):
            lead_company_phone = _phone(lead.company.phone) if lead.company else ""
            lead_rep_phone = _phone(lead.assignee.phone) if lead.assignee else ""
            if company_phone and company_phone in {lead_company_phone, lead_rep_phone}:
                matches.append(lead)
        associated_lead_id = association_by_key.get((client_phone, company_phone))
        lead = leads_by_id.get(associated_lead_id) if associated_lead_id else (matches[0] if len(matches) == 1 else None)
        if rep_id and (not lead or lead.assigned_to != rep_id):
            continue
        # A rep sees only the calls on their own number, never the company number's.
        if rep_id and (not company_phone or company_phone != _phone(lead.assignee.phone if lead.assignee else "")):
            continue
        direction = str(record.get("direction") or "").strip().lower()
        resolved_company = company_names_by_phone.get(company_phone, "")
        resolved_rep = rep_names_by_phone.get(company_phone, "")
        destination_name = resolved_company or resolved_rep
        destination_type = "company" if resolved_company else ("rep" if resolved_rep else "")
        items.append({
            "call_id": str(record.get("message_id") or ""),
            "conversation_id": f"{client_phone}:{company_phone}",
            "lead_id": lead.id if lead else "",
            "client": lead.full_name if lead else str(record.get("phone_number") or client_phone),
            "client_identifier": client_phone,
            "company_identifier": company_phone,
            "company": lead.company.name if lead and lead.company else "",
            "rep": lead.assignee.name if lead and lead.assignee else "",
            "destination_name": destination_name,
            "destination_type": destination_type,
            "destination_phone": str(record.get("company_number") or ""),
            "destination_aircall_number_id": company_number_ids_by_phone.get(company_phone) or rep_number_ids_by_phone.get(company_phone, ""),
            "direction": "inbound" if direction == "inbound" else "outbound",
            "answered": bool(record.get("answered")),
            "reason": str(record.get("reason") or ""),
            "timestamp": _timestamp(record.get("timestamp")),
        })
    return {
        "items": items,
        "next_cursor": _encode_cursor(next_key, None) if next_key else "",
        "has_more": bool(next_key),
    }


@router.get("/emails")
def get_latest_emails(
    cursor: str = Query(default=""),
    limit: int = Query(default=20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """One row per lead with emails, the lead with the newest email first, showing that email; a rep's own leads only.
    One query: each lead's emails ranked newest first in the database, its latest joined to the lead, company and rep.
    The cursor is the last row's email time and lead id."""
    _check_inbox_user(user)
    ranked = (
        select(
            EmailLead.lead_id.label("lead_id"),
            Email.sent_at.label("sent_at"),
            Email.subject.label("subject"),
            func.substr(Email.body_text, 1, 200).label("preview"),
            Email.direction.label("direction"),
            func.row_number().over(partition_by=EmailLead.lead_id, order_by=(Email.sent_at.desc(), Email.id.desc())).label("rank"),
        )
        .join(Email, Email.id == EmailLead.email_id)
    )
    if user.role == "sales_rep":
        ranked = ranked.where(EmailLead.lead_id.in_(select(Lead.id).where(Lead.assigned_to == user.id)))
    ranked = ranked.subquery()
    query = (
        db.query(Lead, ranked.c.sent_at, ranked.c.subject, ranked.c.preview, ranked.c.direction)
        .join(ranked, ranked.c.lead_id == Lead.id)
        .filter(ranked.c.rank == 1)
        .options(joinedload(Lead.company), joinedload(Lead.assignee))
    )
    if cursor:
        try:
            at, lead_id = cursor.split("|", 1)
            after = datetime.fromisoformat(at)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid cursor") from exc
        query = query.filter(or_(ranked.c.sent_at < after, and_(ranked.c.sent_at == after, Lead.id < lead_id)))
    rows = query.order_by(ranked.c.sent_at.desc(), Lead.id.desc()).limit(limit + 1).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    items = []
    for lead, sent_at, subject, preview, direction in rows:
        company = lead.company.name if lead.company else ""
        items.append({
            "conversation_id": f"email:{lead.id}",
            "lead_id": lead.id,
            "client": lead.full_name or lead.email or "Unknown client",
            "rep": lead.assignee.name if lead.assignee else "",
            "company": company,
            "destination_name": company,
            "destination_type": "company" if company else "",
            "platform": "email",
            "message": subject or preview,
            "timestamp": sent_at.replace(tzinfo=timezone.utc).timestamp(),
            "direction": "inbound" if direction == "in" else "outbound",
            "message_partition_key": lead.id,
        })
    last = rows[-1] if rows else None
    return {
        "items": items,
        "next_cursor": f"{last[1].isoformat()}|{last[0].id}" if has_more else "",
        "has_more": has_more,
    }


@router.get("/calls/history")
def get_call_history(
    phone: str = Query(...),
    company_number: str = Query(...),
    lead_id: str = Query(default=""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "admin":
        lead = (
            db.query(Lead)
            .options(joinedload(Lead.company), joinedload(Lead.assignee), joinedload(Lead.contacts))
            .filter(Lead.id == lead_id)
            .first()
        )
        if not lead or user.role != "sales_rep" or lead.assigned_to != user.id:
            raise HTTPException(status_code=403, detail="You cannot view this call history")
        # A rep sees only the calls on their own number, never the company number's.
        own_number = _phone(user.phone)
        lead_phones = {_phone(lead.phone), *(_phone(row.value) for row in lead.contacts if row.kind == "phone")}
        if _phone(phone) not in lead_phones or not own_number or _phone(company_number) != own_number:
            raise HTTPException(status_code=403, detail="Call history does not belong to this lead")
    expected_company = _phone(company_number)
    items: list[dict] = []
    seen: set[str] = set()
    try:
        for variant in phone_variants(phone):
            response = calls_table.query(KeyConditionExpression=Key("phone_number").eq(variant), ScanIndexForward=True)
            while True:
                for record in response.get("Items", []):
                    call_id = str(record.get("message_id") or "")
                    if call_id and call_id not in seen and _phone(record.get("company_number")) == expected_company:
                        seen.add(call_id)
                        items.append(record)
                if "LastEvaluatedKey" not in response:
                    break
                response = calls_table.query(KeyConditionExpression=Key("phone_number").eq(variant), ScanIndexForward=True, ExclusiveStartKey=response["LastEvaluatedKey"])
    except ClientError as exc:
        logger.error("Could not load call history: %s", exc)
        raise HTTPException(status_code=502, detail="Could not fetch call history") from exc
    items.sort(key=lambda item: _timestamp(item.get("timestamp")))
    return {"calls": items}


@router.get("")
def get_all_chats(
    cursor: str = Query(default=""),
    limit: int = Query(default=20, ge=2, le=100),
    source: str = Query(default="meta", pattern="^(meta|sms)$"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _check_inbox_user(user)
    company_ids = _user_company_ids(user, db)
    if not company_ids:
        return {"items": [], "next_cursor": "", "has_more": False}
    if user.role == "sales_rep":
        return _rep_pages(lambda page: _chats_page(page, limit, source, company_ids, db, user.id), cursor, limit,
                          lambda item: (item["conversation_id"], item["platform"]))
    return _chats_page(cursor, limit, source, company_ids, db)


def _chats_page(cursor: str, limit: int, source: str, company_ids: list[str], db: Session, rep_id: str = "") -> dict:
    """A page of conversations; with rep_id, only those on that rep's leads (none with no lead)."""
    try:
        meta_start, sms_start = _decode_cursor(cursor)
        if source == "meta":
            sms_start = DONE_CURSOR
        else:
            meta_start = DONE_CURSOR
        meta_done = meta_start == DONE_CURSOR
        sms_done = sms_start == DONE_CURSOR
        meta_next = None if meta_done else meta_start
        sms_next = None if sms_done else sms_start
        meta_messages: list[dict] = []
        sms_messages: list[dict] = []
        conversation_keys: set[tuple[str, str, str]] = set()

        # A page means unique conversations, not raw messages. Keep advancing
        # through full raw-message batches until the requested minimum is
        # collected. Return every conversation found in the final batch so a
        # scanned conversation is never discarded merely to enforce the limit.
        while len(conversation_keys) < limit and not (meta_done and sms_done):
            active_sources = int(not meta_done) + int(not sms_done)
            meta_limit = 0
            sms_limit = 0
            if not meta_done:
                meta_limit = limit if active_sources == 1 else (limit + 1) // 2
            if not sms_done:
                sms_limit = limit if active_sources == 1 else limit // 2

            if meta_limit:
                page, meta_next = _query_meta_page(meta_next, meta_limit)
                meta_messages.extend(page)
                for message in page:
                    platform = str(message.get("platform") or "").strip().lower()
                    user_id = str(message.get("user_id") or "")
                    if platform in META_PLATFORMS and user_id:
                        conversation_keys.add(("meta", user_id, platform))
                meta_done = meta_next is None

            if sms_limit:
                page, sms_next = _query_sms_page(sms_next, sms_limit)
                sms_messages.extend(page)
                for message in page:
                    phone = normalize_digits(str(message.get("phone_number") or ""))
                    if len(phone) == 11 and phone.startswith("1"):
                        phone = phone[1:]
                    if phone:
                        number_id = str(message.get("number_id") or "").strip()
                        conversation_keys.add(("sms", phone, number_id))
                sms_done = sms_next is None
    except ClientError as exc:
        logger.error("Could not load unified chats: %s", exc)
        raise HTTPException(status_code=502, detail="Could not fetch chats") from exc

    # Facebook ids and Meta page links are for Messenger and Instagram; BoxBot's chats
    # link to their lead by lead_id below.
    facebook_messages = [
        message for message in meta_messages
        if str(message.get("platform") or "").strip().lower() not in BOT_PLATFORMS
    ]
    meta_user_ids = {
        str(message.get("user_id") or "")
        for message in facebook_messages
        if message.get("user_id")
    }
    # A BoxBot chat carries the lead id on its messages from the moment it knows the lead,
    # so any of its messages in this batch links the whole conversation to that lead.
    website_leads: dict[str, str] = {}
    for message in sorted(meta_messages, key=lambda item: _timestamp(item.get("timestamp"))):
        if str(message.get("platform") or "").strip().lower() in BOT_PLATFORMS and message.get("lead_id"):
            website_leads[str(message.get("user_id") or "").strip()] = str(message["lead_id"])
    sms_phones: set[str] = set()
    sms_number_ids: set[str] = set()
    for message in sms_messages:
        phone = normalize_digits(str(message.get("phone_number") or ""))
        if len(phone) == 11 and phone.startswith("1"):
            phone = phone[1:]
        if phone:
            sms_phones.add(phone)
        number_id = str(message.get("number_id") or "").strip()
        if number_id:
            sms_number_ids.add(number_id)

    # Phone connections only: a Messenger or Instagram chat's lead is the one with its id (facebook_user_id or
    # instagram_user_id).
    association_clients = set(sms_phones)
    association_companies = {
        _phone(message.get("company_number")) for message in sms_messages if _phone(message.get("company_number"))
    }
    associations = (
        db.query(CommunicationAssociation).filter(
            CommunicationAssociation.channel == "phone",
            CommunicationAssociation.client_identifier.in_(association_clients),
            CommunicationAssociation.company_identifier.in_(association_companies),
        ).all()
        if association_clients and association_companies else []
    )
    association_by_key = {
        (row.channel, row.client_identifier, row.company_identifier): row.lead_id
        for row in associations
    }

    number_rep_names: dict[str, str] = {}
    number_company_names: dict[str, str] = {}
    page_company_names: dict[str, str] = {}
    company_rows = db.query(Company).filter(Company.id.in_(company_ids)).all()
    for company in company_rows:
        company_name = str(getattr(company, "name", "") or "").strip()
        number_id = str(getattr(company, "aircall_number_id", "") or "").strip()
        page_id = str(getattr(company, "facebook_page_id", "") or "").strip()
        if number_id:
            number_company_names[number_id] = company_name
        if page_id:
            page_company_names[page_id] = company_name
    if sms_number_ids:
        rep_rows = db.query(User).filter(User.aircall_number_id.in_(sms_number_ids)).all()
        number_rep_names = {
            str(getattr(rep, "aircall_number_id", "") or "").strip(): str(getattr(rep, "name", "") or "").strip()
            for rep in rep_rows
            if getattr(rep, "aircall_number_id", None)
        }

    match_conditions = []
    if meta_user_ids:
        match_conditions.append(Lead.facebook_user_id.in_(meta_user_ids))
        match_conditions.append(Lead.instagram_user_id.in_(meta_user_ids))
    if sms_phones:
        normalized_lead_phone = func.right(
            func.regexp_replace(Lead.phone, r"\D", "", "g"),
            10,
        )
        match_conditions.append(normalized_lead_phone.in_(sms_phones))
        match_conditions.append(Lead.id.in_(select(LeadContact.lead_id).where(LeadContact.kind == "phone", LeadContact.normalized.in_(sms_phones))))
    association_lead_ids = {row.lead_id for row in associations}
    if association_lead_ids:
        match_conditions.append(Lead.id.in_(association_lead_ids))
    if website_leads:
        match_conditions.append(Lead.id.in_(set(website_leads.values())))

    leads = []
    if match_conditions:
        leads = (
            db.query(Lead)
            .options(joinedload(Lead.company), joinedload(Lead.assignee), joinedload(Lead.contacts))
            .filter(Lead.company_id.in_(company_ids))
            .filter(or_(*match_conditions))
            .all()
        )
        leads = list(dict.fromkeys(leads))  # Joined extras repeat a lead once per extra.

    meta_leads: dict[str, Lead] = {}
    leads_by_id = {lead.id: lead for lead in leads}
    sms_phone_leads: dict[str, list[Lead]] = {}
    for lead in leads:
        for meta_id in {lead.facebook_user_id, lead.instagram_user_id} - {None, ""}:
            current = meta_leads.get(meta_id)
            if current is None or _lead_time(lead) > _lead_time(current):
                meta_leads[meta_id] = lead
        for number in [lead.phone, *(row.value for row in lead.contacts if row.kind == "phone")]:
            phone = normalize_digits(number or "")
            if len(phone) == 11 and phone.startswith("1"):
                phone = phone[1:]
            if phone and lead not in sms_phone_leads.get(phone, []):
                sms_phone_leads.setdefault(phone, []).append(lead)

    latest: dict[tuple[str, str], dict] = {}

    def add_message(lead: Lead, platform: str, message: dict, rep_name: str | None = None) -> None:
        if rep_id and lead.assigned_to != rep_id:
            return
        # A rep sees only the texts on their own number, never the company number's.
        if rep_id and platform == "sms" and str(message.get("number_id") or "").strip() != str(
                (lead.assignee.aircall_number_id if lead.assignee else "") or "").strip():
            return
        timestamp = _timestamp(message.get("timestamp"))
        conversation_id = f"lead:{lead.id}:{platform}"
        if platform == CUSTOMER_PAGE_PLATFORM:
            # The customer's and the rep's chats on one lead are separate conversations.
            conversation_id += f":{str(message.get('user_id') or '').strip()}"
        key = (conversation_id, platform)
        if key in latest and latest[key]["timestamp"] >= timestamp:
            return
        number_id = str(message.get("number_id") or "").strip()
        page_id = str(message.get("page_id") or "").strip()
        destination_company = number_company_names.get(number_id, "") if platform == "sms" else page_company_names.get(page_id, "")
        if platform in BOT_PLATFORMS:
            # page_id is the site the website chat runs on, or the company of the customer page.
            destination_company = page_id
        destination_rep = number_rep_names.get(number_id, "") if platform == "sms" else ""
        latest[key] = {
            "conversation_id": conversation_id,
            "lead_id": lead.id,
            "client": lead.full_name or lead.phone or "Unknown client",
            "rep": rep_name if rep_name is not None else (lead.assignee.name if lead.assignee else ""),
            "company": lead.company.name if lead.company else "",
            "destination_name": destination_company or destination_rep,
            "destination_type": "company" if destination_company else ("rep" if destination_rep else ""),
            "destination_phone": str(message.get("company_number") or ""),
            "platform": platform,
            "message": str(message.get("text") or ""),
            "attachments": message.get("attachments") or [],
            "sender_label": _automated_sender(message),
            "timestamp": timestamp,
            "direction": str(message.get("direction") or message.get("role") or ""),
            "message_partition_key": str(message.get("phone_number") or message.get("user_id") or ""),
            "company_identifier": str(message.get("number_id") or message.get("page_id") or ""),
            "company_phone_identifier": str(message.get("company_number") or ""),
            "message_timestamp": message.get("timestamp"),
            "conversation_ended": bool(message.get("conversation_ended", False)),
        }

    for message in meta_messages:
        platform = str(message.get("platform") or "").strip().lower()
        if platform not in META_PLATFORMS:
            continue
        # A reply that was not sent is not the conversation's last word: the customer is still waiting, and the list
        # shows their message. It shows, with why, in the conversation itself.
        if message.get("send_status") == "not_sent":
            continue
        user_id = str(message.get("user_id") or "").strip()
        page_id = str(message.get("page_id") or "").strip()
        if platform in BOT_PLATFORMS:
            lead = leads_by_id.get(website_leads.get(user_id, ""))
        else:
            lead = meta_leads.get(user_id)
        if lead:
            add_message(lead, platform, message)
        else:
            if rep_id or not user_id:
                continue
            timestamp = _timestamp(message.get("timestamp"))
            key = (f"unmatched:{platform}:{user_id}", platform)
            if key not in latest or latest[key]["timestamp"] < timestamp:
                bot = platform in BOT_PLATFORMS
                destination = page_id if bot else page_company_names.get(page_id, "")
                client = {WEBSITE_PLATFORM: "Website visitor", CUSTOMER_PAGE_PLATFORM: "Customer page visitor"}.get(platform, user_id)
                latest[key] = {
                    "conversation_id": f"unmatched:{platform}:{user_id}",
                    "lead_id": "",
                    "client": client,
                    "rep": "",
                    # The customer page chat's page_id is its company's name.
                    "company": page_id if platform == CUSTOMER_PAGE_PLATFORM else "",
                    "destination_name": destination,
                    "destination_type": "company" if destination else "",
                    "destination_phone": "",
                    "platform": platform,
                    "message": str(message.get("text") or ""),
                    "attachments": message.get("attachments") or [],
                    "sender_label": _automated_sender(message),
                    "timestamp": timestamp,
                    "direction": str(message.get("role") or ""),
                    "message_partition_key": user_id,
                    "company_identifier": str(message.get("page_id") or ""),
                    "company_phone_identifier": "",
                    "message_timestamp": message.get("timestamp"),
                    "conversation_ended": bool(message.get("conversation_ended", False)),
                }

    for message in sms_messages:
        phone = normalize_digits(str(message.get("phone_number") or ""))
        if len(phone) == 11 and phone.startswith("1"):
            phone = phone[1:]
        number_id = str(message.get("number_id") or "").strip()
        exact_matches: list[Lead] = []
        if number_id:
            for candidate in sms_phone_leads.get(phone, []):
                rep_number_id = (
                    str(getattr(candidate.assignee, "aircall_number_id", "") or "").strip()
                    if candidate.assignee else ""
                )
                company_number_id = (
                    str(getattr(candidate.company, "aircall_number_id", "") or "").strip()
                    if candidate.company else ""
                )
                if number_id in {rep_number_id, company_number_id}:
                    exact_matches.append(candidate)
        associated_lead_id = association_by_key.get(("phone", phone, _phone(message.get("company_number"))))
        lead = leads_by_id.get(associated_lead_id) if associated_lead_id else (max(exact_matches, key=_lead_time) if exact_matches else None)
        if lead:
            # The exact number_id match selected the lead. Rep identity comes
            # from that matched CRM relationship, never from DynamoDB name fields.
            add_message(lead, "sms", message)
        elif not rep_id:
            timestamp = _timestamp(message.get("timestamp"))
            key = (f"unmatched:{phone}:{number_id}", "sms")
            if key not in latest or latest[key]["timestamp"] < timestamp:
                latest[key] = {
                    "conversation_id": f"unmatched:{phone}:{number_id}",
                    "lead_id": "",
                    "client": str(message.get("phone_number") or phone or "Unknown client"),
                    "rep": "",
                    # number_id is authoritative. company_name on source SMS
                    # records may contain a salesperson name, so never use it
                    # as a company fallback.
                    "company": "",
                    "destination_name": number_company_names.get(number_id) or number_rep_names.get(number_id, ""),
                    "destination_type": "company" if number_company_names.get(number_id) else ("rep" if number_rep_names.get(number_id) else ""),
                    "destination_phone": str(message.get("company_number") or ""),
                    "platform": "sms",
                    "message": str(message.get("text") or ""),
                    "attachments": message.get("attachments") or [],
                    "sender_label": _automated_sender(message),
                    "timestamp": timestamp,
                    "direction": str(message.get("direction") or ""),
                    "message_partition_key": str(message.get("phone_number") or ""),
                    "company_identifier": number_id,
                    "company_phone_identifier": str(message.get("company_number") or ""),
                    "message_timestamp": message.get("timestamp"),
                    "conversation_ended": bool(message.get("conversation_ended", False)),
                }

    has_more = not meta_done or not sms_done
    return {
        "items": sorted(latest.values(), key=lambda item: item["timestamp"], reverse=True),
        "next_cursor": _encode_cursor(
            meta_next if not meta_done else DONE_CURSOR,
            sms_next if not sms_done else DONE_CURSOR,
        ) if has_more else "",
        "has_more": has_more,
    }


@router.get(f"/{WEBSITE_PLATFORM}/{{user_id}}")
def get_website_chat_messages(user_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """One website chat conversation, oldest first, in the Messenger route's shape. A rep reads it only once it made
    one of their leads."""
    _check_inbox_user(user)
    found = _bot_chat_messages(WEBSITE_PLATFORM, user_id)
    lead_ids = {str(item["lead_id"]) for item in found["messages"] if item.get("lead_id")}
    if user.role == "sales_rep" and not (lead_ids and db.query(Lead.id).filter(Lead.id.in_(lead_ids), Lead.assigned_to == user.id).first()):
        raise HTTPException(status_code=403, detail="This conversation is not on one of your leads")
    return found


@router.get(f"/{CUSTOMER_PAGE_PLATFORM}/{{user_id}}")
def get_customer_page_chat_messages(user_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """One customer page assistant conversation (cp-<access_id> or cp-rep-<access_id>), oldest first. A rep reads it
    only on their own lead."""
    _check_inbox_user(user)
    if user.role == "sales_rep":
        access_id = user_id.removeprefix("cp-").removeprefix("rep-")
        if not _rep_lead(db, user, db.query(PublicMoveAccess.lead_id).filter(PublicMoveAccess.id == access_id).scalar()):
            raise HTTPException(status_code=403, detail="This conversation is not on one of your leads")
    return _bot_chat_messages(CUSTOMER_PAGE_PLATFORM, user_id)


@router.get("/lead/{lead_id}/customer-page-bot")
def get_lead_customer_page_chats(lead_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The lead's two customer page assistant conversations, oldest first: the customer's (cp-<access_id>) and the
    rep's (cp-rep-<access_id>). Both empty while the lead has no customer page."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Only admins can view all chats")
    access_id = db.query(PublicMoveAccess.id).filter(PublicMoveAccess.lead_id == lead_id).scalar()
    if not access_id:
        return {"customer": [], "rep": []}
    return {
        "customer": _bot_chat_messages(CUSTOMER_PAGE_PLATFORM, f"cp-{access_id}")["messages"],
        "rep": _bot_chat_messages(CUSTOMER_PAGE_PLATFORM, f"cp-rep-{access_id}")["messages"],
    }


def _bot_chat_messages(platform: str, user_id: str) -> dict:
    """Callers check the user first: admins read every conversation, reps only their own leads'."""
    args = {
        "KeyConditionExpression": Key("user_id").eq(user_id),
        "FilterExpression": Attr("platform").eq(platform),
        "ScanIndexForward": True,
    }
    items: list[dict] = []
    try:
        while True:
            response = conversations_table.query(**args)
            items.extend(response.get("Items", []))
            if "LastEvaluatedKey" not in response:
                break
            args["ExclusiveStartKey"] = response["LastEvaluatedKey"]
    except ClientError as exc:
        logger.error("Could not load %s chat %s: %s", platform, user_id, exc)
        raise HTTPException(status_code=502, detail="Could not fetch conversations") from exc
    return {"messages": items}
