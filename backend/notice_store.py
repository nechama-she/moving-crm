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
    """The notices row of one notice (an item of notice_events)."""
    row = dict.fromkeys(("lead_id", "job_id", "activity_id", "meeting_id", "email_id", "channel", "detail", "text"))
    kind = event["type"]
    if kind == "customer_activity":
        about = row["activity_id"] = event["activity"]["id"]
        row["kind"] = "activity"
    elif kind == "customer_page_state_changed":
        page = event["row"]
        about = row["lead_id"] = page["lead_id"]
        row.update(kind="customer_page", job_id=page["job_id"], detail=page["state"], channel=page["code_channel"] or None)
    elif kind == "meeting_requested":
        about = row["meeting_id"] = event["meeting"]["id"]
        row.update(kind="meeting", detail="rescheduled" if event["meeting"]["rescheduled"] else None)
    elif kind == "email_state_changed":
        about = row["email_id"] = event["emails"][0]["id"]
        row["kind"] = "email"
    elif kind == "lead_message":
        row["lead_id"] = event["lead_id"]
        about = f"{event['lead_id']}:{event['channel']}"
        row.update(kind="message", channel=event["channel"], text=(event["message"]["text"] or "")[:300])
    elif kind == "lead_assigned":
        about = row["lead_id"] = event["lead_id"]
        row["kind"] = "assigned"
    else:
        about = row["lead_id"] = event["lead_id"]
        row["kind"] = "lead"
    row["key"] = f"{row['kind']}:{about}"
    return row


def _rep_ids(db, event: dict) -> list[str | None]:
    """Whose leads the notice is about right now: a row for each (None: an unassigned lead)."""
    if event["type"] == "lead_assigned":
        return event["user_ids"]
    if event["type"] == "email_state_changed":
        # The admins' event says whose leads the email is on; a rep's own event is for that rep's leads.
        email = event["emails"][0]
        return (email["rep_ids"] or [None]) if "rep_ids" in email else event.get("user_ids") or [None]
    rep_ids = event.get("rep_ids") or [None]
    if event["type"] == "lead_message" and rep_ids == [None]:
        # A text on several leads, one of them unassigned: the lead it shows on may still have a rep.
        from models import Lead
        rep_id = db.query(Lead.assigned_to).filter(Lead.id == event["lead_id"]).scalar()
        return [None, rep_id] if rep_id else [None]
    return rep_ids


def save_notices(event: dict) -> None:
    """Saves the event's notices, if it has any. One row per subject and rep, as each one's bell shows them: the lead's
    next step or message replaces the one before, but a rep who had the lead before keeps theirs. A failure is logged only:
    it never stops what the notice is about."""
    try:
        notices = notice_events(event)
        if not notices:
            return
        from database import SessionLocal
        from models import Notice
        now = datetime.utcnow()
        with SessionLocal() as db:
            rows = {}
            for notice in notices:
                row = _row(notice)
                for rep_id in _rep_ids(db, notice):
                    key = f"{row['key']}:{rep_id or ''}"
                    rows[key] = {**row, "key": key, "rep_id": rep_id, "created_at": now}
            # The Lambda packages leave out SQLAlchemy's sqlite dialect (buildspec.yml): it is imported only on sqlite.
            if db.get_bind().dialect.name == "sqlite":
                from sqlalchemy.dialects.sqlite import insert
            else:
                from sqlalchemy.dialects.postgresql import insert
            statement = insert(Notice).values(list(rows.values()))
            db.execute(statement.on_conflict_do_update(
                index_elements=[Notice.key], set_={name: statement.excluded[name] for name in next(iter(rows.values())) if name != "key"}))
            db.query(Notice).filter(Notice.created_at < now - timedelta(days=KEPT_DAYS)).delete(synchronize_session=False)
            db.commit()
    except Exception:
        logger.exception("Notices of a %s event not saved", event.get("type"))
