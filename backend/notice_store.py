"""The CRM's notices, saved (table notices) so they are not lost with the page they showed on. publish_realtime_event, which
every notice goes through, is the one place that saves them.

A row says what the notice is about, by id; the names, job number and wording are read from those tables when it shows."""

import logging
from datetime import datetime, timedelta

logger = logging.getLogger("moving-crm")

KEPT_DAYS = 30


def notice_events(event: dict) -> list[dict]:
    """The events in this one that are a notice, one notice each; most events only refresh open pages. The one list of
    what goes to phones and is saved: a new kind of notice is added here and in _row, and its wording in notices.ts."""
    if event.get("other_rep"):
        return []  # On an admin's quiet bell only.
    kind = event.get("type")
    if kind == "sales_work_queue_batch":
        return [notice for item in event.get("events") or [] for notice in notice_events(item)]
    if kind == "email_state_changed":
        return [{**event, "emails": [email]} for email in event.get("emails") or [] if not email.get("other_rep")]
    if kind == "lead_message":
        text = (event.get("message") or {}).get("text")
        return [{**event, "message": {"text": text}}] if event.get("notify") else []
    is_notice = {
        "customer_activity": event.get("activity"),
        "customer_page_state_changed": event.get("row"),
        "meeting_requested": event.get("meeting"),
        "lead_activity_changed": event.get("action") == "created",
        "lead_assigned": True,
    }.get(kind)
    return [event] if is_notice else []


def _row(event: dict) -> dict:
    """What one notice (an item of notice_events) is about, as its notices row holds it."""
    row = dict.fromkeys(("lead_id", "job_id", "activity_id", "meeting_id", "email_id", "channel", "detail", "text"))
    kind = event["type"]
    if kind == "customer_activity":
        row.update(kind="activity", activity_id=event["activity"]["id"])
    elif kind == "customer_page_state_changed":
        page = event["row"]
        row.update(kind="customer_page", lead_id=page["lead_id"], job_id=page["job_id"], detail=page["state"],
                   channel=page["code_channel"] or None)
    elif kind == "meeting_requested":
        meeting = event["meeting"]
        row.update(kind="meeting", meeting_id=meeting["id"], detail="rescheduled" if meeting["rescheduled"] else None)
    elif kind == "email_state_changed":
        row.update(kind="email", email_id=event["emails"][0]["id"])
    elif kind == "lead_message":
        row.update(kind="message", lead_id=event["lead_id"], channel=event["channel"], text=(event["message"]["text"] or "")[:300])
    else:
        row.update(kind="assigned" if kind == "lead_assigned" else "lead", lead_id=event["lead_id"])
    return row


def _rep_ids(db, event: dict) -> set[str | None]:
    """Whose leads the notice is about right now: a row for each (None: an unassigned lead, or no lead)."""
    from models import EmailLead, Lead
    if event["type"] == "lead_assigned":
        return set(event["user_ids"])
    if event["type"] == "email_state_changed":
        if event.get("user_ids"):
            return set()  # A rep's own event, of emails the admins' event had already.
        return {rep_id for rep_id, in db.query(Lead.assigned_to).join(EmailLead, EmailLead.lead_id == Lead.id)
                .filter(EmailLead.email_id == event["emails"][0]["id"])} or {None}
    rep_ids = set(event.get("rep_ids") or [])
    if event["type"] == "lead_message" and not rep_ids:
        # A text on several leads, one of them unassigned: the lead it shows on may still have a rep.
        return {None, db.query(Lead.assigned_to).filter(Lead.id == event["lead_id"]).scalar()}
    return rep_ids or {None}


def save_notices(event: dict) -> None:
    """Adds the event's notices, if it has any: a new row for each, never changed after. A failure is logged only: it
    never stops what the notice is about."""
    try:
        notices = notice_events(event)
        if not notices:
            return
        from database import SessionLocal
        from models import Notice
        now = datetime.utcnow()
        with SessionLocal() as db:
            db.add_all([Notice(**_row(notice), rep_id=rep_id, created_at=now) for notice in notices for rep_id in _rep_ids(db, notice)])
            db.query(Notice).filter(Notice.created_at < now - timedelta(days=KEPT_DAYS)).delete(synchronize_session=False)
            db.commit()
    except Exception:
        logger.exception("Notices of a %s event not saved", event.get("type"))
