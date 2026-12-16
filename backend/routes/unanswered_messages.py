"""API for the Sales Work Queue page: admins see every item; a sales rep only the items of the leads assigned to them
(queue_user, _only_mine, _check_mine)."""

import base64
import json
import logging
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response, JSONResponse
from pydantic import BaseModel
from sqlalchemy import and_, func, or_, cast, select, String, true
from sqlalchemy.orm import Load, Session, joinedload

from auth import get_current_user, require_admin
from database import get_db
from db import calls_table, conversations_table, sms_messages_table
import customer_page_states
from models import AppSetting, Company, CustomerPageState, Email, EmailLead, EmailState, Lead, MessageState, MissedCallState, User, FirstContactState, WorkQueueCardOrder
from realtime import publish_realtime_event
from ended_chat_retention import visible_message_states
from work_queue_rules import _digits, _epoch, _smartmoving_created_at

router = APIRouter(prefix="/api/unanswered-messages", tags=["Unanswered Messages"])
logger = logging.getLogger("moving-crm")
IGNORED_CALL_NUMBERS_SETTING = "sales_work_queue.ignored_call_numbers"
# The Sales Work Queue's cards (UnansweredMessagesPage.tsx QUEUE_CARDS), which a user can put in their own order.
QUEUE_CARDS = {"messages", "emails", "calls", "customer-page", "customer-chat", "leads", "followups", "signatures",
               "message-state", "missed-call-state", "first-contact-state"}
COMMUNICATION_TIMESTAMP_INDEX = "record-type-timestamp-index"
OPEN_SALES_STATUSES = ("new", "contacted", "quoted")
MIRIT_COMPANY_NAME = "mirit great american"


def _with_smartmoving_links(payload, db):
    """Attach link metadata in batches, including raw queue state rows."""
    ids = list({row.get('lead_id') for row in payload['items'] if row.get('lead_id')})
    links = {}
    for start in range(0, len(ids), 500):
        for lead_id, smartmoving_id, quote_number in db.query(
            Lead.id, Lead.smartmoving_id, Lead.quote_number
        ).filter(Lead.id.in_(ids[start:start + 500])).all():
            links[lead_id] = {'smartmoving_id': str(smartmoving_id or '').strip(),
                              'quote_number': str(quote_number or '').strip()}
    payload['items'] = [{**row, **links.get(row.get('lead_id'), {})} for row in payload['items']]
    return payload


def _is_us_client_phone(value):
    from work_queue_rules import _is_us_client_phone as is_us_client_phone
    return is_us_client_phone(value)


def _open_sales_status_filter():
    normalized_status = func.lower(func.trim(func.coalesce(Lead.status, "")))
    return normalized_status.in_((*OPEN_SALES_STATUSES, ""))


def _exclude_mirit_company_filter():
    return ~Lead.company.has(func.lower(func.trim(Company.name)) == MIRIT_COMPANY_NAME)


def _queue_lead_options(relationship=None):
    # Company logos and lead notes can be large. None of the queue rows need
    # them; select only the fields used by labels and contact calculations.
    lead = Load(Lead) if relationship is None else joinedload(relationship)
    return (
        lead.load_only(Lead.id, Lead.full_name, Lead.phone, Lead.status,
                       Lead.priority, Lead.created_at, Lead.created_time,
                       Lead.facebook_user_id, Lead.instagram_user_id, Lead.company_id, Lead.assigned_to),
        lead.joinedload(Lead.company).load_only(
            Company.name, Company.phone, Company.timezone,
            Company.aircall_number_id, Company.facebook_page_id),
        lead.joinedload(Lead.assignee).load_only(
            User.name, User.phone, User.aircall_number_id),
    )


def queue_user(user: User = Depends(get_current_user)) -> User:
    """Who works the queue: admins (and approved system users) and sales reps."""
    if user.role not in ("admin", "system_user", "sales_rep"):
        raise HTTPException(status_code=403, detail="Admin or sales rep access required")
    return user


def _only_mine(lead_id_column, user: User):
    """The condition keeping a sales rep's own leads' items (a row with no lead is no rep's); for anyone else, all."""
    if user.role != "sales_rep":
        return true()
    return lead_id_column.in_(select(Lead.id).where(Lead.assigned_to == user.id))


def _check_mine(db: Session, user: User, lead_id) -> None:
    """A sales rep acts only on their own leads' items: any other is not found."""
    if user.role == "sales_rep" and not (lead_id and db.query(Lead.id).filter(Lead.id == lead_id, Lead.assigned_to == user.id).first()):
        raise HTTPException(status_code=404, detail="This item is not on one of your leads")


class EndStateRequest(BaseModel):
    channel: str
    message_id: str
    ended: bool


class IgnoreMissedCallRequest(BaseModel):
    client_identifier: str
    company_identifier: str


class IgnoredNumberRequest(BaseModel):
    number: str
    direction: str = "both"


class CardOrderRequest(BaseModel):
    cards: list[str]


@router.put("/card-order")
def save_card_order(body: CardOrderRequest, user: User = Depends(queue_user), db: Session = Depends(get_db)):
    """The user's order of the work queue cards, replacing their last one."""
    if len(set(body.cards)) != len(body.cards) or not set(body.cards) <= QUEUE_CARDS:
        raise HTTPException(status_code=400, detail="Unknown or repeated work queue card")
    db.query(WorkQueueCardOrder).filter(WorkQueueCardOrder.user_id == user.id).delete(synchronize_session=False)
    db.add_all(WorkQueueCardOrder(user_id=user.id, card=card, position=index) for index, card in enumerate(body.cards))
    db.commit()
    return {"cards": body.cards}


@router.get("/summary")
def queue_summary(user: User = Depends(queue_user), db: Session = Depends(get_db)):
    ignored = _ignored_call_numbers(db)
    ignored_from = [number for number, directions in ignored.items() if directions & {"from", "both"}]
    ignored_to = [number for number, directions in ignored.items() if directions & {"to", "both"}]
    messages = db.query(MessageState.conversation_ended, func.count()).filter(visible_message_states(), _only_mine(MessageState.lead_id, user), ~and_(
        MessageState.channel == "sms", or_(MessageState.client_identifier.in_(ignored_from), MessageState.company_identifier.in_(ignored_to)),
    )).group_by(MessageState.conversation_ended).all()
    message_counts = {bool(ended): count for ended, count in messages}
    calls = db.query(MissedCallState).filter(_only_mine(MissedCallState.lead_id, user), ~MissedCallState.client_identifier.in_(ignored_from),
                                             ~MissedCallState.company_identifier.in_(ignored_to)).count()
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=30)
    first_new, first_overdue = db.query(
        func.count().filter(FirstContactState.waiting_since > cutoff),
        func.count().filter(FirstContactState.waiting_since <= cutoff),
    ).filter(_only_mine(FirstContactState.lead_id, user)).one()
    emails_unanswered = db.query(func.count()).select_from(EmailState).filter(EmailState.conversation_ended.is_(False), _mine_email(user)).scalar()
    card_order = [card for (card,) in db.query(WorkQueueCardOrder.card).filter(WorkQueueCardOrder.user_id == user.id)
                  .order_by(WorkQueueCardOrder.position)]
    # The Follow-ups card reads its count from the follow-up list response.
    return {"enabled": False, "ready": False, "card_order": card_order,
            "messages": {"unanswered": message_counts.get(False, 0), "ended": message_counts.get(True, 0)},
            "emails": {"unanswered": emails_unanswered},
            "missed_calls": calls, "first_contact": {"new": first_new, "overdue": first_overdue}}


@router.get("/followup-calls")
def list_followup_calls(
    category: str = Query("overdue", pattern="^(all|due|overdue)$"),
    rep: str = Query(""), company: str = Query(""),
    refresh: bool = Query(False), limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    priority: str | None = None, date_from: str | None = None, date_to: str | None = None,
    sort: str | None = Query("asc", pattern="^(asc|desc)$"),
    user: User = Depends(queue_user), db: Session = Depends(get_db),
):
    from models import Task
    from followup_task_rows import calendar_lead_row
    now = datetime.now(timezone.utc)
    # Comma-separated priorities, e.g. "1,3,none"; empty or "all" means every priority.
    selected_priorities = {value.strip() for value in (priority or '').split(',') if value.strip()} - {'all'}
    if any(value != 'none' and (not value.isdigit() or int(value) > 99) for value in selected_priorities):
        raise HTTPException(400, 'Invalid priority')
    if date_from or date_to:
        try:
            start_date = datetime.strptime(date_from or date_to, '%Y-%m-%d').date()
            end_date = datetime.strptime(date_to or date_from, '%Y-%m-%d').date()
        except ValueError:
            raise HTTPException(400, 'Enter valid start and end dates')
        if end_date < start_date:
            raise HTTPException(400, 'End date must not precede start date')
    has_range = bool(date_from or date_to)
    task_day = func.coalesce(Task.due_date, func.substr(cast(Task.due_at, String), 1, 10))
    allowed_task = or_(
        and_(Lead.priority == 0, Task.automatic_key.isnot(None)),
        and_(Lead.priority.is_(None), Task.smartmoving_followup_id.is_(None)),
        Lead.priority != 0)
    open_tasks = db.query(Task.lead_id).filter(
        Task.lead_id == Lead.id, allowed_task, Task.status != 'done',
    )
    past_due = or_(Task.due_at < now, and_(or_(Lead.priority.is_(None), Lead.priority != 0), Task.due_at.is_(None), Task.due_date < now.date().isoformat()))
    if has_range:
        in_range = and_(task_day >= start_date.isoformat(), task_day <= end_date.isoformat())
        # Overdue is every open, late task up to the end date, not only the picked days.
        overdue_tasks = open_tasks.filter(past_due, task_day <= end_date.isoformat())
        pending = open_tasks.filter(or_(in_range, and_(past_due, task_day <= end_date.isoformat())))
    else:
        overdue_tasks = open_tasks.filter(past_due)
        pending = open_tasks
    overdue = overdue_tasks.exists()
    due_now = open_tasks.filter(or_(and_(Task.scheduled_start <= now, Task.due_at >= now),
        and_(or_(Lead.priority.is_(None), Lead.priority != 0), Task.due_at.is_(None), Task.due_date == now.date().isoformat()))).exists()
    # A picked date range asks for every open task on those days, matching the priority badges.
    due = open_tasks.filter(in_range).exists() if has_range else or_(due_now, overdue)
    query =db.query(Lead).filter(_only_mine(Lead.id, user), pending.exists(), or_(Lead.priority.is_(None), Lead.priority != 0, and_(_open_sales_status_filter(), _exclude_mirit_company_filter())))
    priority_query = query
    if rep:
        priority_query = priority_query.filter(Lead.assigned_to.is_(None)) if rep == 'Unassigned' else priority_query.filter(Lead.assignee.has(User.name == rep))
    if company:
        priority_query = priority_query.filter(Lead.company.has(Company.name == company))
    # One grouped query yields the priority badges (all pending leads in the
    # date range, independent of the subtab) and the selected priority's
    # Due/Overdue totals. Completed tasks never qualify a lead.
    grouped = priority_query.with_entities(Lead.priority, func.count(Lead.id), func.count(Lead.id).filter(overdue),
                                           func.count(Lead.id).filter(due)).group_by(Lead.priority).all()
    priority_counts = {str(value) if value is not None else 'none': total for value, total, _, _ in grouped}
    priority_counts['all'] = sum(priority_counts.values())
    if selected_priorities:
        numbers = [int(value) for value in selected_priorities if value != 'none']
        conditions = [Lead.priority.in_(numbers)] if numbers else []
        if 'none' in selected_priorities:
            conditions.append(Lead.priority.is_(None))
        query = query.filter(or_(*conditions))
    counts = {'all': 0, 'overdue': 0, 'due': 0}
    for value, total, overdue_total, due_total in grouped:
        if not selected_priorities or (str(value) if value is not None else 'none') in selected_priorities:
            counts = {'all': counts['all'] + total, 'overdue': counts['overdue'] + overdue_total, 'due': counts['due'] + due_total}
    reps = [name for name, in query.join(User, Lead.assigned_to == User.id).with_entities(User.name).distinct().order_by(User.name)]
    companies = [name for name, in query.join(Company, Lead.company_id == Company.id).with_entities(Company.name).distinct().order_by(Company.name)]
    if rep:
        query = query.filter(Lead.assigned_to.is_(None)) if rep == 'Unassigned' else query.filter(Lead.assignee.has(User.name == rep))
    if company:
        query = query.filter(Lead.company.has(Company.name == company))
    if category != 'all':
        query = query.filter(due if category == 'due' else overdue)
    count = counts[category]
    # Each lead's due time is its earliest open task in the date range; sort in
    # SQL before pagination. Date-only tasks sort as the start of their day.
    task_due = func.coalesce(func.substr(cast(Task.due_at, String), 1, 19), Task.due_date)
    next_due = pending.with_entities(func.min(task_due)).scalar_subquery()
    next_due_order = next_due.asc() if sort == 'asc' else next_due.desc()
    leads = query.options(*_queue_lead_options()).order_by(next_due_order.nulls_last(), Lead.id).offset(offset).limit(limit).all()
    leads_by_id = {lead.id: lead for lead in leads}
    tasks_by_lead = {lead.id: [] for lead in leads}
    next_due_by_lead = {}
    if leads:
        for task in db.query(Task).join(Lead, Lead.id == Task.lead_id).filter(Task.lead_id.in_(tasks_by_lead), allowed_task).all():
            day = task.due_date or (task.due_at.date().isoformat() if task.due_at else '')
            task_due_at = task.due_at.replace(tzinfo=timezone.utc) if task.due_at and not task.due_at.tzinfo else task.due_at
            late = task.status != 'done' and (
                (task_due_at is not None and task_due_at < now)
                or (task_due_at is None and leads_by_id[task.lead_id].priority != 0 and bool(task.due_date) and task.due_date < now.date().isoformat()))
            # Same rule as the SQL above: picked days, plus anything still late up to the end date.
            in_range = not has_range or start_date.isoformat() <= day <= end_date.isoformat() or (late and day <= end_date.isoformat())
            if task.status != 'done' and in_range and (task.due_at or task.due_date):
                due_value = (task.due_at if task.due_at.tzinfo else task.due_at.replace(tzinfo=timezone.utc)).isoformat() if task.due_at else task.due_date
                if task.lead_id not in next_due_by_lead or due_value < next_due_by_lead[task.lead_id]:
                    next_due_by_lead[task.lead_id] = due_value
            # Priority zero keeps its original complete schedule; only lead selection is date-filtered.
            if leads_by_id[task.lead_id].priority != 0 and not in_range:
                continue
            tasks_by_lead[task.lead_id].append(task)
    return _with_smartmoving_links({'items': [{**calendar_lead_row(lead, tasks_by_lead[lead.id], now), 'next_due': next_due_by_lead.get(lead.id, '')} for lead in leads],
            'counts': counts, 'priority_counts': priority_counts,
            'filter_options': {'reps': reps, 'companies': companies}, 'has_more': offset + len(leads) < count}, db)


@router.post("/followup-calls/{lead_id}/refresh")
def refresh_saved_followups(lead_id: str, user: User = Depends(queue_user), db: Session = Depends(get_db)):
    """Replay saved CRM communications without requesting SmartMoving data."""
    from followup_tasks import sync
    _check_mine(db, user, lead_id)
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(404, "Lead not found")
    if lead.priority == 0:
        sync(db, lead, reconcile=True)
        db.commit()
    return {"lead_id": lead_id}


@router.get("/followup-calls/export")
def export_followup_calls(
    category: str = Query("all", pattern="^(all|due|overdue)$"),
    rep: str = Query(""), company: str = Query(""),
    prepare: bool = Query(False),
    priority: str | None = None, date_from: str | None = None, date_to: str | None = None,
    sort: str = Query("asc", pattern="^(asc|desc)$"),
    user: User = Depends(queue_user), db: Session = Depends(get_db),
):
    from followup_export import workbook_bytes
    # Export the same filtered, saved tasks as the overdue view.
    result = list_followup_calls(category=category, rep=rep, company=company,
                                 refresh=False, limit=2**31-1, offset=0, priority=priority, date_from=date_from, date_to=date_to, sort=sort, user=user, db=db)
    leads = {lead.id: lead for lead in db.query(Lead).filter(
        Lead.id.in_([row["lead_id"] for row in result["items"]])).all()}
    if prepare:
        return JSONResponse({"missing_quote_lead_ids": [lead.id for lead in leads.values()
                if not str(lead.quote_number or "").strip()
                and str(lead.smartmoving_id or "").strip()]}, headers={"Cache-Control": "no-store"})
    rows = [{**row, "quote_number": str(leads[row["lead_id"]].quote_number or "").strip()}
            for row in result["items"] if row["lead_id"] in leads]
    filename = f"follow-ups-{category}-{datetime.now(timezone.utc):%Y-%m-%d}.xlsx"
    return Response(workbook_bytes(rows),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


@router.delete("/first-contact-leads/{lead_id}")
def ignore_first_contact_lead(lead_id: str, user: User = Depends(queue_user), db: Session = Depends(get_db)):
    _check_mine(db, user, lead_id)
    if not db.query(Lead.id).filter(Lead.id == lead_id).with_for_update().first():
        raise HTTPException(404, "Lead not found")
    from sqlalchemy.dialects.postgresql import insert
    statement = insert(AppSetting).values(key="first_contact.ignore:" + lead_id, value="true")
    db.execute(statement.on_conflict_do_nothing(index_elements=[AppSetting.key]))
    db.query(FirstContactState).filter_by(lead_id=lead_id).delete(synchronize_session=False)
    db.commit()
    publish_realtime_event({"type": "first_contact_ignored", "lead_id": lead_id})
    return {"ok": True}


def _has_human_messenger_contact(lead, created_at, return_contact=False):
    user_id = str(lead.facebook_user_id or "").strip()
    page_id = str(lead.company.facebook_page_id or "").strip() if lead.company else ""
    if not user_id or not page_id:
        return False
    args = {"KeyConditionExpression": Key("user_id").eq(user_id), "ConsistentRead": True}
    while True:
        response = conversations_table.query(**args)
        for item in response.get("Items", []):
            if str(item.get("page_id") or "").strip() != page_id:
                continue
            if str(item.get("platform") or "messenger").lower() != "messenger":
                continue
            if item.get("record_type", "message") != "message":
                continue
            role = str(item.get("role") or "").strip().lower()
            sender = str(item.get("sales_name") or "").strip().lower()
            direction = str(item.get("direction") or "").strip().lower()
            if role in {"ai", "assistant", "bot", "user", "client", "customer"} or sender in {"ai", "assistant", "bot"}:
                continue
            if direction in {"draft", "inbound", "received"}:
                continue
            if direction not in {"sent", "outbound"} and role not in {"agent", "human", "sales", "sales_rep", "admin", "business", "page"}:
                continue
            if _epoch(item.get("timestamp")) >= created_at.timestamp():
                if return_contact:
                    from first_contact_state import contact_evidence
                    return contact_evidence('messenger', item)
                return True
        cursor = response.get("LastEvaluatedKey")
        if not cursor:
            return False
        args["ExclusiveStartKey"] = cursor


def has_first_contact(lead, created, return_contact=False):
    """Shared by initial eligibility and Reload: this client's calls and messages."""
    from libs.common.phone import phone_variants
    phone = _digits(lead.phone)
    destinations = {_digits(lead.company.phone) if lead.company else '',
                    _digits(lead.assignee.phone) if lead.assignee else ''} - {''}
    deadline = time.monotonic() + 12
    if phone and destinations:
        for table in (calls_table, sms_messages_table):
            for variant in sorted(set(phone_variants(phone))):
                args = {'KeyConditionExpression': Key('phone_number').eq(variant), 'ConsistentRead': True}
                while True:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('First-contact history check timed out')
                    page = table.query(**args)
                    for item in page.get('Items', []):
                        if (_digits(item.get('company_number')) in destinations
                                and _epoch(item.get('timestamp')) >= created.timestamp()
                                and str(item.get('direction') or '').lower() in {'outbound', 'sent'}
                                and str(item.get('sales_name') or '').lower() not in {'ai', 'assistant', 'bot'}
                                and str(item.get('role') or '').lower() not in {'ai', 'assistant', 'bot'}):
                            if return_contact:
                                from first_contact_state import contact_evidence
                                return contact_evidence('calls' if table is calls_table else 'sms', item)
                            return True
                    if not page.get('LastEvaluatedKey'):
                        break
                    args['ExclusiveStartKey'] = page['LastEvaluatedKey']
    return _has_human_messenger_contact(lead, created, return_contact=return_contact)


@router.get("/first-contact-states/all")
def list_all_first_contact_states(user: User = Depends(queue_user), db: Session = Depends(get_db)):
    rows = db.query(FirstContactState, Lead.full_name, Lead.phone).outerjoin(
        Lead, Lead.id == FirstContactState.lead_id
    ).filter(_only_mine(FirstContactState.lead_id, user)).order_by(FirstContactState.waiting_since, FirstContactState.lead_id).all()
    return _with_smartmoving_links({"items": [{"lead_id": state.lead_id, "client": name or "", "phone": phone or "",
                       "waiting_since": state.waiting_since.isoformat()}
                      for state, name, phone in rows], "count": len(rows)}, db)


@router.get("/first-contact-history/all")
def list_first_contact_history(user: User = Depends(queue_user), db: Session = Depends(get_db)):
    from models import FirstContactResolution
    rows = db.query(FirstContactResolution, Lead.full_name, Lead.phone).outerjoin(
        Lead, Lead.id == FirstContactResolution.lead_id
    ).filter(_only_mine(FirstContactResolution.lead_id, user)).order_by(FirstContactResolution.contacted_at.desc(), FirstContactResolution.lead_id).all()
    items = []
    for resolution, name, phone in rows:
        evidence = json.loads(resolution.evidence) if resolution.evidence else {}
        outcome = ('Removed from stale table' if evidence.get('was_pending') else 'Contact found; not in stale table') if evidence else 'Historical record; details unavailable'
        items.append({'lead_id': resolution.lead_id, 'client': name or '', 'phone': phone or '',
                      'contacted_at': resolution.contacted_at.isoformat(),
                      'recorded_at': resolution.recorded_at.isoformat() if resolution.recorded_at else None,
                      'outcome': outcome, 'evidence': evidence})
    return _with_smartmoving_links({'items': items, 'count': len(items)}, db)


@router.get("/first-contact-reload")
def first_contact_reload_candidates(user: User = Depends(queue_user), db: Session = Depends(get_db)):
    return {"lead_ids": [row[0] for row in db.query(FirstContactState.lead_id).filter(_only_mine(FirstContactState.lead_id, user)).all()]}


@router.post("/first-contact-reload/{lead_id}")
def reload_first_contact_lead(lead_id: str, user: User = Depends(queue_user), db: Session = Depends(get_db)):
    from first_contact_state import resolve
    _check_mine(db, user, lead_id)
    state = db.get(FirstContactState, lead_id)
    if not state:
        return {"removed": False}
    lead = db.query(Lead).options(*_queue_lead_options()).filter(Lead.id == lead_id).first()
    if not lead:
        return {"removed": False}
    created = state.waiting_since if state.waiting_since.tzinfo else state.waiting_since.replace(tzinfo=timezone.utc)
    contact = has_first_contact(lead, created, return_contact=True)
    removed = resolve(db, lead_id, datetime.fromisoformat(contact['contacted_at']), contact, 'reload') if contact else 0
    db.commit()
    if removed:
        publish_realtime_event({"type": "first_contact_ignored", "lead_id": lead_id})
    return {"removed": bool(removed)}


@router.get("/first-contact-leads")
def list_first_contact_leads(
    category: str = Query("new", pattern="^(new|overdue)$"),
    rep: str = Query(""),
    company: str = Query(""),
    refresh: bool = Query(False),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user: User = Depends(queue_user),
    db: Session = Depends(get_db),
):
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=30)
    query = db.query(Lead).join(FirstContactState, FirstContactState.lead_id == Lead.id).filter(_only_mine(Lead.id, user))
    def counts_for(q):
        return {"new": q.filter(FirstContactState.waiting_since > cutoff).count(),
                "overdue": q.filter(FirstContactState.waiting_since <= cutoff).count()}
    global_counts = counts_for(query)
    if rep:
        query = query.filter(Lead.assignee.has(User.name == rep)) if rep != "Unassigned" else query.filter(Lead.assigned_to.is_(None))
    if company:
        query = query.filter(Lead.company.has(Company.name == company))
    counts = counts_for(query)
    query = query.filter(FirstContactState.waiting_since > cutoff if category == "new" else FirstContactState.waiting_since <= cutoff)
    rows = query.add_columns(FirstContactState.waiting_since).options(*_queue_lead_options()).order_by(FirstContactState.waiting_since, Lead.id).offset(offset).limit(limit).all()
    now = datetime.now(timezone.utc)
    items = []
    for lead, waiting_since in rows:
        created = waiting_since if waiting_since.tzinfo else waiting_since.replace(tzinfo=timezone.utc)
        items.append({"lead_id": lead.id, "client": lead.full_name or lead.phone or "Unknown client",
            "client_phone": lead.phone or "", "rep": lead.assignee.name if lead.assignee else "",
            "company": lead.company.name if lead.company else "", "status": lead.status or "new",
            "created_at": created.isoformat(), "age_minutes": max(0, int((now-created).total_seconds()//60))})
    return _with_smartmoving_links({"items": items, "counts": counts, "global_counts": global_counts,
            "total": counts[category], "has_more": offset + len(items) < counts[category], "tracking_start": ""}, db)


def _ignored_call_numbers(db: Session) -> dict[str, set[str]]:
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


def _save_ignored_call_numbers(db: Session, numbers: dict[str, set[str]]) -> None:
    row = db.query(AppSetting).filter(AppSetting.key == IGNORED_CALL_NUMBERS_SETTING).first()
    entries = [
        {"number": number, "direction": direction}
        for number in sorted(numbers)
        for direction in sorted(numbers[number])
    ]
    value = json.dumps(entries, separators=(",", ":"))
    if row:
        row.value = value
    else:
        db.add(AppSetting(key=IGNORED_CALL_NUMBERS_SETTING, value=value))


def _ring_target(
    number: str,
    companies_by_phone: dict[str, str],
    reps_by_phone: dict[str, str],
) -> str:
    if number in reps_by_phone:
        return reps_by_phone[number]
    if number in companies_by_phone:
        return companies_by_phone[number]
    return "Unknown number"


@router.get("/missed-calls")
def list_missed_calls(
    limit: int = Query(100, ge=1, le=100),
    rep: str = Query(""),
    company: str = Query(""),
    user: User = Depends(queue_user),
    db: Session = Depends(get_db),
):
    states = (
        db.query(MissedCallState)
        .options(*_queue_lead_options(MissedCallState.lead))
        .filter(_only_mine(MissedCallState.lead_id, user))
        .order_by(MissedCallState.latest_missed_at.desc())
        .all()
    )
    ignored_numbers = _ignored_call_numbers(db)
    ignored_from = {number for number, directions in ignored_numbers.items() if directions & {"from", "both"}}
    ignored_to = {number for number, directions in ignored_numbers.items() if directions & {"to", "both"}}
    global_states = [
        state for state in states
        if _digits(state.client_identifier) not in ignored_from
        and _digits(state.company_identifier) not in ignored_to
    ]
    states = [
        state for state in global_states
        if (not rep or (state.lead.assignee.name if state.lead and state.lead.assignee else "Unassigned") == rep)
        and (not company or (state.lead.company.name if state.lead and state.lead.company else "") == company)
    ]
    companies_by_phone = {
        _digits(phone): name
        for name, phone in db.query(Company.name, Company.phone).all()
        if _digits(phone)
    }
    reps_by_phone = {
        _digits(phone): name
        for name, phone in db.query(User.name, User.phone).all()
        if _digits(phone)
    }
    items = []
    for state in states[:limit]:
        lead = state.lead
        ring_number = _digits(state.company_identifier)
        items.append({
            "call_id": state.call_id,
            "lead_id": state.lead_id or "",
            "client_identifier": state.client_identifier,
            "company_identifier": state.company_identifier,
            "client": lead.full_name if lead else state.client_identifier,
            "rep": lead.assignee.name if lead and lead.assignee else "Unassigned",
            "company": lead.company.name if lead and lead.company else "",
            "ring_number": ring_number,
            "ring_target": _ring_target(ring_number, companies_by_phone, reps_by_phone),
            "missed_count": state.missed_count,
            "first_missed_at": state.first_missed_at.isoformat(),
            "latest_missed_at": state.latest_missed_at.isoformat(),
        })
    return _with_smartmoving_links({"items": items, "count": len(states), "global_count": len(global_states)}, db)


class MessageCleanupRequest(BaseModel):
    channel: str
    message_id: str


@router.post("/message-states/clean")
def clean_message_state(body: MessageCleanupRequest, user: User = Depends(queue_user), db: Session = Depends(get_db)):
    from message_state_cleanup import latest_message
    state = db.get(MessageState, (body.channel, body.message_id))
    if state is None:
        return {"removed": 0, "result": "already_removed"}
    _check_mine(db, user, state.lead_id)
    if state.conversation_ended:
        return {"removed": 0, "result": "manually_ended"}
    if state.channel not in {"sms", "messenger", "instagram"}:
        return {"removed": 0, "result": "unverified"}
    # Capture the exact state before network I/O; never delete a concurrently
    # replaced, reassigned or manually ended row based on this older snapshot.
    channel, message_id = state.channel, state.message_id
    client, company, occurred = state.client_identifier, state.company_identifier, state.occurred_at
    db.rollback()
    try:
        latest = latest_message(sms_messages_table if channel == "sms" else conversations_table,
                                channel, client, company)
    except (BotoCoreError, ClientError, TimeoutError, ValueError):
        logger.exception("Could not verify message state %s/%s", channel, message_id)
        return {"removed": 0, "result": "unverified"}
    normalized = occurred.replace(tzinfo=timezone.utc) if occurred.tzinfo is None else occurred
    if not latest or latest[1] == "unknown":
        return {"removed": 0, "result": "unverified"}
    if latest[1] != "outbound" or latest[0] <= normalized:
        return {"removed": 0, "result": "still_unanswered"}
    removed = db.query(MessageState).filter_by(channel=channel, message_id=message_id,
        client_identifier=client, company_identifier=company, occurred_at=occurred,
        conversation_ended=False).delete(synchronize_session=False)
    db.commit()
    if removed:
        publish_realtime_event({"type": "message_state_changed", "event_id": str(uuid.uuid4()),
            "action": "remove", "channel": channel, "message_ids": [message_id],
            "count_delta": {"unanswered": -removed, "ended": 0}})
    return {"removed": removed, "result": "answered" if removed else "changed_during_check"}


@router.get("/message-states/all")
def list_all_message_states(
    user: User = Depends(queue_user),
    db: Session = Depends(get_db),
):
    """Return active states and the last 24 hours of ended history."""
    states = (
        db.query(MessageState)
        .filter(visible_message_states(), _only_mine(MessageState.lead_id, user))
        .order_by(MessageState.occurred_at.desc(), MessageState.channel.asc(), MessageState.message_id.asc())
        .all()
    )
    return _with_smartmoving_links({
        "items": [
            {
                "channel": state.channel,
                "message_id": state.message_id,
                "lead_id": state.lead_id,
                "client_identifier": state.client_identifier,
                "company_identifier": state.company_identifier,
                "direction": state.direction,
                "conversation_ended": state.conversation_ended,
                "occurred_at": state.occurred_at.isoformat(),
            }
            for state in states
        ],
        "count": len(states),
    }, db)


@router.get("/missed-call-states/all")
def list_all_missed_call_states(
    user: User = Depends(queue_user),
    db: Session = Depends(get_db),
):
    """Return the CRM missed-call state table exactly as stored, without side effects."""
    states = (
        db.query(MissedCallState)
        .filter(_only_mine(MissedCallState.lead_id, user))
        .order_by(MissedCallState.latest_missed_at.desc(), MissedCallState.client_identifier.asc())
        .all()
    )
    return _with_smartmoving_links({
        "items": [
            {
                "client_identifier": state.client_identifier,
                "company_identifier": state.company_identifier,
                "call_id": state.call_id,
                "lead_id": state.lead_id,
                "missed_count": state.missed_count,
                "first_missed_at": state.first_missed_at.isoformat(),
                "latest_missed_at": state.latest_missed_at.isoformat(),
            }
            for state in states
        ],
        "count": len(states),
    }, db)


@router.get("/ignored-call-numbers")
def list_ignored_call_numbers(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    ignored = _ignored_call_numbers(db)
    return {"items": [
        {"number": number, "direction": direction}
        for number in sorted(ignored)
        for direction in sorted(ignored[number])
    ]}


@router.post("/ignored-call-numbers")
def add_ignored_call_number(
    body: IgnoredNumberRequest,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    number = _digits(body.number)
    if len(number) < 7 or len(number) > 15:
        raise HTTPException(status_code=400, detail="Phone number must contain 7 to 15 digits")
    direction = body.direction.strip().lower()
    if direction not in {"from", "to", "both"}:
        raise HTTPException(status_code=400, detail="Direction must be from, to, or both")
    numbers = _ignored_call_numbers(db)
    if direction == "both":
        numbers[number] = {"both"}
    elif "both" not in numbers.get(number, set()):
        numbers.setdefault(number, set()).add(direction)
    _save_ignored_call_numbers(db, numbers)
    side_filter = (
        or_(MissedCallState.client_identifier == number, MissedCallState.company_identifier == number)
        if direction == "both"
        else MissedCallState.client_identifier == number
        if direction == "from"
        else MissedCallState.company_identifier == number
    )
    call_states = db.query(MissedCallState).filter(side_filter).all()
    call_ids = [state.call_id for state in call_states]
    for state in call_states:
        db.delete(state)
    message_side_filter = (
        or_(MessageState.client_identifier == number, MessageState.company_identifier == number)
        if direction == "both"
        else MessageState.client_identifier == number
        if direction == "from"
        else MessageState.company_identifier == number
    )
    message_states = db.query(MessageState).filter(MessageState.channel == "sms", message_side_filter).all()
    message_ids = [state.message_id for state in message_states]
    unanswered_removed = sum(not state.conversation_ended for state in message_states)
    ended_removed = len(message_states) - unanswered_removed
    for state in message_states:
        db.delete(state)
    db.commit()
    call_event = {
        "type": "missed_call_state_changed",
        "event_id": f"ignored-number:{uuid.uuid4()}",
        "action": "remove",
        "call_ids": call_ids,
        "count_delta": -len(call_states),
    }
    message_event = {
        "type": "message_state_changed",
        "event_id": f"ignored-number:{uuid.uuid4()}",
        "action": "remove",
        "channel": "sms",
        "message_ids": message_ids,
        "count_delta": {"unanswered": -unanswered_removed, "ended": -ended_removed},
    }
    publish_realtime_event(call_event)
    publish_realtime_event(message_event)
    return {"items": [
        {"number": saved_number, "direction": saved_direction}
        for saved_number in sorted(numbers)
        for saved_direction in sorted(numbers[saved_number])
    ], "events": [call_event, message_event]}


@router.delete("/ignored-call-numbers/{number}")
def remove_ignored_call_number(
    number: str,
    direction: str = Query(""),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    normalized = _digits(number)
    numbers = _ignored_call_numbers(db)
    normalized_direction = direction.strip().lower()
    if normalized_direction in {"from", "to", "both"}:
        numbers.get(normalized, set()).discard(normalized_direction)
        if not numbers.get(normalized):
            numbers.pop(normalized, None)
    else:
        numbers.pop(normalized, None)
    _save_ignored_call_numbers(db, numbers)
    db.commit()
    return {"items": [
        {"number": saved_number, "direction": saved_direction}
        for saved_number in sorted(numbers)
        for saved_direction in sorted(numbers[saved_number])
    ]}


@router.delete("/missed-calls")
def ignore_missed_call(
    body: IgnoreMissedCallRequest,
    user: User = Depends(queue_user),
    db: Session = Depends(get_db),
):
    state = db.query(MissedCallState).filter(
        MissedCallState.client_identifier == body.client_identifier.strip(),
        MissedCallState.company_identifier == body.company_identifier.strip(),
    ).first()
    if not state:
        raise HTTPException(status_code=404, detail="Missed call item not found")
    _check_mine(db, user, state.lead_id)
    call_id = state.call_id
    db.delete(state)
    db.commit()
    realtime_event = {
        "type": "missed_call_state_changed",
        "event_id": f"manual:{uuid.uuid4()}",
        "action": "remove",
        "call_ids": [call_id],
        "count_delta": -1,
    }
    publish_realtime_event(realtime_event)
    return {"ok": True, "event": realtime_event}


@router.get("/customer-page")
def list_customer_page_states(user: User = Depends(queue_user), db: Session = Depends(get_db)):
    """The Customer page and Customer chat cards' rows: each lead's customer's latest step on the page, newest first."""
    return {"items": customer_page_states.items(db, only=_only_mine(Lead.id, user))}


@router.delete("/customer-page/{lead_id}")
def ignore_customer_page_state(lead_id: str, user: User = Depends(queue_user), db: Session = Depends(get_db)):
    """Ignore: the lead's row leaves the card."""
    _check_mine(db, user, lead_id)
    if not customer_page_states.clear(db, CustomerPageState.lead_id == lead_id):
        raise HTTPException(status_code=404, detail="Customer page item not found")
    db.commit()
    realtime_event = customer_page_states.cleared_event(db)
    publish_realtime_event(realtime_event)
    return {"ok": True, "event": realtime_event}


def _exact_source_message(channel: str, message_id: str) -> dict:
    table = sms_messages_table if channel == "sms" else conversations_table
    response = table.query(IndexName="message_id_index", KeyConditionExpression=Key("message_id").eq(message_id), Limit=1)
    items = response.get("Items") or []
    if not items:
        return {}
    item = items[0]
    key = (
        {"phone_number": item.get("phone_number"), "timestamp": item.get("timestamp")}
        if channel == "sms"
        else {"user_id": item.get("user_id"), "timestamp": item.get("timestamp")}
    )
    if any(value is None for value in key.values()):
        return item
    return table.get_item(Key=key).get("Item") or item


def _preview_messages(states: list[MessageState]) -> dict[tuple[str, str], dict]:
    def load(state: MessageState):
        key = (state.channel, state.message_id)
        try:
            return key, _exact_source_message(*key)
        except (BotoCoreError, ClientError, TypeError, ValueError):
            logger.exception("Message preview lookup failed channel=%s message_id=%s", *key)
            return key, {}

    with ThreadPoolExecutor(max_workers=min(8, max(1, len(states)))) as executor:
        return dict(executor.map(load, states))


@router.get("")
def list_message_states(
    ended: bool = Query(False),
    limit: int = Query(20, ge=1, le=100),
    cursor: str = Query(""),
    rep: str = Query(""),
    company: str = Query(""),
    platform: str = Query(""),
    user: User = Depends(queue_user),
    db: Session = Depends(get_db),
):
    started_at = time.perf_counter()
    ignored_numbers = _ignored_call_numbers(db)
    ignored_from = {number for number, directions in ignored_numbers.items() if directions & {"from", "both"}}
    ignored_to = {number for number, directions in ignored_numbers.items() if directions & {"to", "both"}}
    global_visible_filter = and_(visible_message_states(), _only_mine(MessageState.lead_id, user))
    if ignored_numbers:
        global_visible_filter = and_(global_visible_filter, ~and_(
            MessageState.channel == "sms",
            or_(
                MessageState.client_identifier.in_(ignored_from) if ignored_from else False,
                MessageState.company_identifier.in_(ignored_to) if ignored_to else False,
            ),
        ))
    global_count_rows = (
        db.query(MessageState.conversation_ended, func.count())
        .filter(global_visible_filter)
        .group_by(MessageState.conversation_ended)
        .all()
    )
    global_counts_by_ended = {bool(value): int(count) for value, count in global_count_rows}
    visible_filter = global_visible_filter
    if platform:
        visible_filter = and_(visible_filter, MessageState.channel == platform.strip().lower())
    if rep:
        if rep == "Unassigned":
            visible_filter = and_(visible_filter, or_(MessageState.lead_id.is_(None), MessageState.lead.has(Lead.assigned_to.is_(None))))
        else:
            visible_filter = and_(visible_filter, MessageState.lead.has(Lead.assignee.has(User.name == rep)))
    if company:
        visible_filter = and_(visible_filter, MessageState.lead.has(Lead.company.has(Company.name == company)))
    count_rows = global_count_rows if not (rep or company or platform) else (
        db.query(MessageState.conversation_ended, func.count())
        .filter(visible_filter)
        .group_by(MessageState.conversation_ended)
        .all()
    )
    counts_by_ended = {bool(value): int(count) for value, count in count_rows}
    query = (
        db.query(MessageState)
        .options(*_queue_lead_options(MessageState.lead))
        .filter(visible_filter, MessageState.conversation_ended.is_(ended))
        .order_by(MessageState.occurred_at.desc(), MessageState.channel.asc(), MessageState.message_id.asc())
    )
    if cursor:
        try:
            padding = "=" * (-len(cursor) % 4)
            cursor_data = json.loads(base64.urlsafe_b64decode(cursor + padding).decode("utf-8"))
            cursor_time = datetime.fromisoformat(cursor_data["occurred_at"])
            cursor_channel = str(cursor_data["channel"])
            cursor_message_id = str(cursor_data["message_id"])
        except (ValueError, TypeError, KeyError, json.JSONDecodeError):
            raise HTTPException(status_code=400, detail="Invalid message cursor")
        query = query.filter(or_(
            MessageState.occurred_at < cursor_time,
            and_(MessageState.occurred_at == cursor_time, MessageState.channel > cursor_channel),
            and_(MessageState.occurred_at == cursor_time, MessageState.channel == cursor_channel, MessageState.message_id > cursor_message_id),
        ))
    page = query.limit(limit + 1).all()
    has_more = len(page) > limit
    states = page[:limit]
    sql_finished_at = time.perf_counter()
    unanswered_count = counts_by_ended.get(False, 0)
    ended_count = counts_by_ended.get(True, 0)
    messages = _preview_messages(states)
    previews_finished_at = time.perf_counter()
    companies_by_phone = {_digits(phone): name for name, phone in db.query(Company.name, Company.phone).all() if _digits(phone)}
    reps_by_phone = {_digits(phone): name for name, phone in db.query(User.name, User.phone).all() if _digits(phone)}
    items = []
    for state in states:
        lead = state.lead
        message = messages.get((state.channel, state.message_id), {})
        destination_number = _digits(state.company_identifier) if state.channel == "sms" else ""
        items.append({
            "channel": state.channel,
            "message_id": state.message_id,
            "lead_id": state.lead_id or "",
            "client_identifier": state.client_identifier,
            "company_identifier": state.company_identifier,
            "client": lead.full_name if lead else state.client_identifier,
            "client_number": _digits(state.client_identifier) if state.channel == "sms" else "",
            "message": str(message.get("text") or "") if message else "Preview is being prepared",
            "attachments": message.get("attachments") or [],
            "rep": lead.assignee.name if lead and lead.assignee else "Unassigned",
            "company": lead.company.name if lead and lead.company else "",
            "destination_number": destination_number,
            "destination_name": _ring_target(destination_number, companies_by_phone, reps_by_phone) if destination_number else "",
            "occurred_at": state.occurred_at.isoformat(),
        })
    logger.info(
        "Unanswered messages load total_rows=%d displayed_rows=%d sql_ms=%.1f previews_ms=%.1f total_ms=%.1f",
        unanswered_count + ended_count,
        len(states),
        (sql_finished_at - started_at) * 1000,
        (previews_finished_at - sql_finished_at) * 1000,
        (time.perf_counter() - started_at) * 1000,
    )
    next_cursor = ""
    if has_more and states:
        last = states[-1]
        payload = json.dumps({"occurred_at": last.occurred_at.isoformat(), "channel": last.channel, "message_id": last.message_id}, separators=(",", ":"))
        next_cursor = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")
    return _with_smartmoving_links({
        "items": items,
        "counts": {"unanswered": unanswered_count, "ended": ended_count},
        "global_counts": {"unanswered": global_counts_by_ended.get(False, 0), "ended": global_counts_by_ended.get(True, 0)},
        "next_cursor": next_cursor,
        "has_more": has_more,
    }, db)


@router.patch("/end")
def set_conversation_ended(
    body: EndStateRequest,
    user: User = Depends(queue_user),
    db: Session = Depends(get_db),
):
    state = db.query(MessageState).filter(
        MessageState.channel == body.channel.strip().lower(),
        MessageState.message_id == body.message_id.strip(),
    ).first()
    if not state:
        raise HTTPException(status_code=404, detail="Message state not found")
    _check_mine(db, user, state.lead_id)
    previous_ended = bool(state.conversation_ended)
    if previous_ended == body.ended:
        return {"message_id": state.message_id, "conversation_ended": previous_ended, "event": None}
    state.conversation_ended = body.ended
    state.ended_at = datetime.now(timezone.utc) if body.ended else None
    db.commit()
    lead = (
        db.query(Lead)
        .options(joinedload(Lead.company), joinedload(Lead.assignee))
        .filter(Lead.id == state.lead_id)
        .first()
        if state.lead_id else None
    )
    try:
        message = _exact_source_message(state.channel, state.message_id)
    except (BotoCoreError, ClientError, TypeError, ValueError):
        logger.exception("Message preview lookup failed while changing ended state channel=%s message_id=%s", state.channel, state.message_id)
        message = {}
    company = lead.company.name if lead and lead.company else str(message.get("company_name") or "")
    if not company and state.channel != "sms":
        matched_company = db.query(Company).filter(Company.facebook_page_id == state.company_identifier).first()
        company = matched_company.name if matched_company else ""
    row = {
        "channel": state.channel,
        "message_id": state.message_id,
        "lead_id": state.lead_id or "",
        "client_identifier": state.client_identifier,
        "client": lead.full_name if lead else state.client_identifier,
        "message": str(message.get("text") or ""),
        "attachments": message.get("attachments") or [],
        "rep": lead.assignee.name if lead and lead.assignee else "Unassigned",
        "company": company,
        "occurred_at": state.occurred_at.isoformat(),
    }
    realtime_event = {
        "type": "message_state_changed",
        "event_id": f"manual:{uuid.uuid4()}",
        "action": "ended" if body.ended else "reopened",
        "row": row,
        "count_delta": {
            "unanswered": -1 if body.ended else 1,
            "ended": 1 if body.ended else -1,
        },
    }
    publish_realtime_event(realtime_event)
    return {"message_id": state.message_id, "conversation_ended": state.conversation_ended, "event": realtime_event}


def _mine_email(user: User):
    """A sales rep's emails: those on one of their own leads."""
    if user.role != "sales_rep":
        return true()
    return EmailState.email_id.in_(select(EmailLead.email_id).join(Lead, Lead.id == EmailLead.lead_id).where(Lead.assigned_to == user.id))


# Unanswered Emails: as Unanswered Messages, from the companies' Gmail (email_states). Ended ones stay listed a day.
@router.get("/emails")
def list_email_states(ended: bool = Query(False), user: User = Depends(queue_user), db: Session = Depends(get_db)):
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    visible = and_(or_(EmailState.conversation_ended.is_(False), EmailState.ended_at > cutoff), _mine_email(user))
    counts = dict(db.query(EmailState.conversation_ended, func.count()).filter(visible).group_by(EmailState.conversation_ended).all())
    rows = (db.query(EmailState, Email, Company.name).join(Email, Email.id == EmailState.email_id)
            .join(Company, Company.id == EmailState.company_id)
            .filter(visible, EmailState.conversation_ended.is_(ended)).order_by(EmailState.occurred_at.desc()).limit(200).all())
    # The lead each row opens: the email's first lead (an email on several leads is still one row); for a sales rep, one
    # of their own (never another rep's lead).
    lead_ids = {}
    for email_id, lead_id in db.query(EmailLead.email_id, EmailLead.lead_id).filter(
            EmailLead.email_id.in_([email.id for _, email, _ in rows]), _only_mine(EmailLead.lead_id, user)):
        lead_ids.setdefault(email_id, lead_id)
    leads = {lead.id: lead for lead in db.query(Lead).options(*_queue_lead_options()).filter(Lead.id.in_(set(lead_ids.values())))}
    items = []
    for state, email, company in rows:
        lead = leads.get(lead_ids.get(email.id))
        items.append({"company_id": state.company_id, "thread_id": state.thread_id, "email_id": email.id, "lead_id": lead.id if lead else "",
                      "client": lead.full_name if lead else email.from_address, "from": email.from_address,
                      "subject": email.subject, "message": email.body_text[:500], "company": company,
                      "rep": lead.assignee.name if lead and lead.assignee else "Unassigned",
                      "occurred_at": state.occurred_at.isoformat()})
    return {"items": items, "counts": {"unanswered": counts.get(False, 0), "ended": counts.get(True, 0)}}


class EmailEndRequest(BaseModel):
    company_id: str
    thread_id: str
    ended: bool


@router.patch("/emails/end")
def set_email_ended(body: EmailEndRequest, user: User = Depends(queue_user), db: Session = Depends(get_db)):
    state = db.get(EmailState, (body.company_id, body.thread_id))
    if state is None or not db.query(EmailState).filter(EmailState.company_id == body.company_id,
                                                         EmailState.thread_id == body.thread_id, _mine_email(user)).first():
        raise HTTPException(status_code=404, detail="This email was already answered")
    state.conversation_ended = body.ended
    state.ended_at = datetime.now(timezone.utc) if body.ended else None
    db.commit()
    return {"ok": True}
