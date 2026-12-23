"""A company's Gmail (Company.mail_provider == "google"): the CRM sends through it, so its emails are in the Sent
folder, and saves the mailbox's emails with the company's leads (emails, email_leads).

The company's Google codes (gmail_client_id, gmail_client_secret, from Google Cloud > Clients) and one sign-in with
Google from the company's settings (Connect Gmail): Google then gives a lasting token (gmail_refresh_token). New mail:
Gmail tells the company's Pub/Sub topic, whose push subscription calls the CRM (push_path); Gmail stops after 7 days
unless renewed (renew_watches, every day)."""
import base64
import hashlib
import hmac
import json
import logging
import re
import time
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr, getaddresses, make_msgid, parseaddr
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import HTTPException

logger = logging.getLogger("moving-crm")

SCOPE = "https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/gmail.readonly"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
BODY_LIMIT = 200_000
TOKEN_URL = "https://oauth2.googleapis.com/token"
CALLBACK_PATH = "/api/gmail/oauth/callback"


def uses_gmail(company) -> bool:
    return bool(company is not None and (getattr(company, "mail_provider", "") or "") == "google")


def connect_url(company, origin):
    """Google's sign-in page for the company's mailbox; Google sends the browser back to the CRM (origin)."""
    from auth import _secret_key
    if not company.gmail_client_id or not company.gmail_client_secret:
        raise HTTPException(400, "Save the Google Client ID and secret first.")
    redirect_uri = origin.rstrip("/") + CALLBACK_PATH
    state = jwt.encode({"company_id": company.id, "redirect_uri": redirect_uri, "exp": int(time.time()) + 900},
                       _secret_key(), algorithm="HS256")
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": company.gmail_client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "login_hint": company.sender_email or "", "state": state})


def finish_connect(db, code, state):
    """Google's answer after the sign-in: the lasting token saved on the company. Returns the company."""
    from auth import _secret_key
    from models import Company
    try:
        data = jwt.decode(state, _secret_key(), algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(400, "The Gmail connection expired. Try again.")
    company = db.get(Company, data["company_id"])
    if company is None:
        raise HTTPException(404, "Company not found")
    response = httpx.post(TOKEN_URL, data={"code": code, "client_id": company.gmail_client_id,
                                           "client_secret": company.gmail_client_secret,
                                           "redirect_uri": data["redirect_uri"], "grant_type": "authorization_code"}, timeout=15)
    if response.status_code != 200 or not response.json().get("refresh_token"):
        logger.error(json.dumps({"event": "gmail_connect", "company": company.id, "status": response.status_code,
                                 "error": response.text[:500]}))
        raise HTTPException(502, "Google did not connect the Gmail. Try again.")
    company.gmail_refresh_token = response.json()["refresh_token"]
    company.gmail_history_id = None
    db.commit()
    return company


def _token(company):
    """An access token to send as the company's Gmail."""
    if not company.gmail_refresh_token:
        raise HTTPException(503, "Gmail is not connected: click Connect Gmail in the company's settings.")
    response = httpx.post(TOKEN_URL, data={"client_id": company.gmail_client_id, "client_secret": company.gmail_client_secret,
                                           "refresh_token": company.gmail_refresh_token, "grant_type": "refresh_token"}, timeout=15)
    if response.status_code != 200:
        logger.error(json.dumps({"event": "gmail_token", "company": company.id, "status": response.status_code,
                                 "error": response.text[:500]}))
        raise SendError("Gmail is disconnected: click Connect Gmail in the company's settings again.",
                        f"Google error {response.status_code}: {response.text}")
    return response.json()["access_token"]


class SendError(HTTPException):
    """The email was not sent: the short message for everyone, and the mail service's own error (original) for the CRM
    pages that show it whole."""

    def __init__(self, detail, original):
        super().__init__(502, detail)
        self.original = original


def send(company, to, subject, text, html_body=None, lead=None, reply_to=None, attachments=()):
    """Sends from the company's Gmail (it lands in its Sent folder). reply_to: an email of its Gmail, answered in its
    thread. attachments: (file name, bytes, content type) each. With lead, the email is saved on that lead, its thread
    the lead's only, and returned (not committed)."""
    sender = company.sender_email.strip()
    message = EmailMessage()
    message["From"] = formataddr(((company.name or "").strip() or "Your moving team", sender))
    message["To"] = to
    message["Subject"] = subject
    request = {}
    if reply_to is not None:
        # Gmail keeps a reply in the thread with the thread's id and the answered email's Message-ID.
        request["threadId"] = reply_to.thread_id
        found = _get(company, f"/messages/{reply_to.gmail_message_id}", format="metadata", metadataHeaders="Message-ID")
        if found.status_code == 200:
            answered = next((header["value"] for header in (found.json().get("payload") or {}).get("headers") or []
                             if header["name"].lower() == "message-id"), "")
            if answered:
                message["In-Reply-To"] = message["References"] = answered
    message.set_content(text)
    if html_body:
        html_body, images = _inline_images(html_body)
        message.add_alternative(html_body, subtype="html")
        # An image written into the HTML (data:, such as the company logo) goes with the email as an inline part:
        # Gmail does not show data: images.
        html_part = message.get_payload()[1]
        for cid, (maintype, subtype, content) in images.items():
            html_part.add_related(content, maintype=maintype, subtype=subtype, cid=f"<{cid}>")
    for file_name, content, content_type in attachments:
        maintype, _, subtype = (content_type or "").partition("/")
        if not maintype or not subtype:
            maintype, subtype = "application", "octet-stream"
        message.add_attachment(content, maintype=maintype, subtype=subtype, filename=file_name)
    request["raw"] = base64.urlsafe_b64encode(message.as_bytes()).decode()
    response = httpx.post("https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                          headers={"Authorization": "Bearer " + _token(company)}, json=request, timeout=30)
    if response.status_code != 200:
        logger.error(json.dumps({"event": "gmail_send", "sender": sender, "status": response.status_code,
                                 "error": response.text[:500]}))
        raise SendError("Could not send email. Please retry.", f"Gmail error {response.status_code}: {response.text}")
    if lead is not None:
        data = response.json()
        return save_sent(company, lead, data["id"], data["threadId"], to, subject, text)
    return None


_DATA_IMAGE = re.compile(r"""src=(["'])data:image/(png|jpe?g|gif|webp);base64,([A-Za-z0-9+/=\s]+)\1""", re.IGNORECASE)


def _inline_images(html_body):
    """The HTML with each data: image pointing to an inline part (cid:), and those parts: {cid: (type, subtype, bytes)}.
    The same image twice is one part."""
    images, by_data = {}, {}

    def swap(match):
        quote, subtype, data = match.group(1), match.group(2).lower(), re.sub(r"\s", "", match.group(3))
        try:
            content = base64.b64decode(data, validate=True)
        except ValueError:
            return match.group(0)
        cid = by_data.get(data)
        if cid is None:
            cid = by_data[data] = make_msgid(domain="crm").strip("<>")
            images[cid] = ("image", "jpeg" if subtype == "jpg" else subtype, content)
        return f"src={quote}cid:{cid}{quote}"
    return _DATA_IMAGE.sub(swap, html_body), images


def save_sent(company, lead, message_id, thread_id, to, subject, text):
    """An email the CRM sent from a lead, saved on that lead (its thread the lead's only); returned, not committed."""
    from sqlalchemy.orm import object_session
    from models import Email, EmailLead
    db = object_session(lead)
    email = Email(company_id=company.id, gmail_message_id=message_id, thread_id=thread_id, direction="out",
                  sent_by_crm=True, from_address=company.sender_email.strip().lower(), to_addresses=to,
                  subject=subject or "", body_text=(text or "")[:BODY_LIMIT], sent_at=datetime.utcnow())
    db.add(email)
    db.flush()
    db.add(EmailLead(email_id=email.id, lead_id=lead.id))
    update_email_state(db, email)
    return email


def update_email_state(db, email):
    """Unanswered Emails, as Unanswered Messages: a customer's email puts its thread there (back from ended too); a
    reply (from the CRM or Gmail) takes it off. Not committed."""
    from models import EmailState
    state = db.get(EmailState, (email.company_id, email.thread_id))
    occurred = email.sent_at.replace(tzinfo=timezone.utc)
    if state is not None and state.occurred_at.replace(tzinfo=timezone.utc) > occurred:
        return  # An older email arriving late changes nothing.
    if email.direction == "out":
        if state is not None:
            db.delete(state)
        return
    if state is None:
        db.add(EmailState(company_id=email.company_id, thread_id=email.thread_id, email_id=email.id, occurred_at=occurred))
    else:
        state.email_id, state.occurred_at, state.conversation_ended, state.ended_at = email.id, occurred, False, None


# ---------------------------------------------------------------------------
# New mail
# ---------------------------------------------------------------------------
def push_path(company):
    """The CRM address the company's Pub/Sub push subscription calls, with its check."""
    from auth import _secret_key
    token = hmac.new(_secret_key().encode(), ("gmail-push:" + company.id).encode(), hashlib.sha256).hexdigest()
    return f"/api/gmail/push/{company.id}?token={token}"


def check_push(company, token):
    expected = push_path(company).rsplit("=", 1)[1]
    if not hmac.compare_digest(expected, token or ""):
        raise HTTPException(401, "Not authorized")


def _get(company, path, **params):
    return httpx.get(GMAIL + path, headers={"Authorization": "Bearer " + _token(company)}, params=params, timeout=30)


def start_watch(company):
    """Asks Gmail to tell the company's Pub/Sub topic about new mail (inbox and sent) for 7 days. Not committed."""
    if not company.gmail_pubsub_topic:
        raise HTTPException(400, "Save the Google Pub/Sub topic first.")
    response = httpx.post(GMAIL + "/watch", headers={"Authorization": "Bearer " + _token(company)}, timeout=30,
                          json={"topicName": company.gmail_pubsub_topic, "labelIds": ["INBOX", "SENT"],
                                "labelFilterBehavior": "include"})
    if response.status_code != 200:
        logger.error(json.dumps({"event": "gmail_watch", "company": company.id, "status": response.status_code,
                                 "error": response.text[:500]}))
        raise HTTPException(502, "Gmail would not send new mail to the CRM. Check the Pub/Sub topic.")
    data = response.json()
    if not company.gmail_history_id:
        company.gmail_history_id = str(data["historyId"])
    company.gmail_watch_expires_at = datetime.utcfromtimestamp(int(data["expiration"]) / 1000)


def renew_watches(db):
    """Every day: each connected Gmail's new-mail notices renewed (Gmail stops them after 7 days)."""
    from models import Company
    result = {"renewed": 0, "failed": 0}
    for company in db.query(Company).filter(Company.mail_provider == "google", Company.gmail_refresh_token.isnot(None),
                                            Company.gmail_pubsub_topic.isnot(None)):
        try:
            start_watch(company)
            db.commit()
            result["renewed"] += 1
        except Exception:
            db.rollback()
            result["failed"] += 1
            logger.exception("Gmail watch renewal failed for company %s", company.id)
    return result


def _addresses(*values):
    return [address.strip().lower() for _, address in getaddresses([value for value in values if value]) if "@" in address]


def _body(payload):
    """The message's text: its plain part, else its HTML part as text."""
    from routes.leads import _html_to_text
    found = {}

    def walk(part):
        data = (part.get("body") or {}).get("data")
        mime = part.get("mimeType", "")
        if data and mime in ("text/plain", "text/html") and mime not in found:
            found[mime] = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
        for child in part.get("parts") or []:
            walk(child)
    walk(payload)
    return found.get("text/plain") or _html_to_text(found.get("text/html", ""))


def _lead_ids(db, company, thread_id, addresses):
    """The leads an email shows on: a thread the CRM started from a lead stays that lead's; any other email shows on
    each of the company's leads with one of the addresses (main or extra email)."""
    from sqlalchemy import func, or_
    from models import Email, EmailLead, Lead, LeadContact, contact_key
    owners = [lead_id for (lead_id,) in db.query(EmailLead.lead_id).join(Email, Email.id == EmailLead.email_id).filter(
        Email.company_id == company.id, Email.thread_id == thread_id, Email.sent_by_crm.is_(True)).distinct()]
    if owners:
        return owners
    if not addresses:
        return []
    keys = [contact_key("email", address) for address in addresses]
    extra = db.query(LeadContact.lead_id).filter(LeadContact.kind == "email", LeadContact.normalized.in_(keys))
    return [lead_id for (lead_id,) in db.query(Lead.id).filter(
        Lead.company_id == company.id, or_(func.lower(func.trim(Lead.email)).in_(keys), Lead.id.in_(extra)))]


def _save_message(db, company, message_id):
    """Saves the message when it is with one of the company's leads; returns the email saved, or None."""
    from models import Email, EmailLead
    if db.query(Email.id).filter(Email.company_id == company.id, Email.gmail_message_id == message_id).first():
        return None
    response = _get(company, f"/messages/{message_id}", format="full")
    if response.status_code == 404:
        return None  # Deleted since.
    response.raise_for_status()
    message = response.json()
    payload = message.get("payload") or {}
    headers = {header["name"].lower(): header["value"] for header in payload.get("headers") or []}
    outgoing = "SENT" in (message.get("labelIds") or [])
    sender = parseaddr(headers.get("from", ""))[1].lower()
    lead_ids = _lead_ids(db, company, message["threadId"], _addresses(headers.get("to"), headers.get("cc")) if outgoing else [sender])
    if not lead_ids:
        return None
    email = Email(company_id=company.id, gmail_message_id=message_id, thread_id=message["threadId"],
                  direction="out" if outgoing else "in", from_address=sender, to_addresses=headers.get("to", "")[:5000],
                  subject=headers.get("subject", ""), body_text=_body(payload)[:BODY_LIMIT],
                  sent_at=datetime.fromtimestamp(int(message.get("internalDate", 0)) / 1000, timezone.utc).replace(tzinfo=None))
    db.add(email)
    db.flush()
    db.add_all(EmailLead(email_id=email.id, lead_id=lead_id) for lead_id in lead_ids)
    update_email_state(db, email)
    return email


def sync_mailbox(db, company, history_id):
    """A push for the company's Gmail: the messages added since the last place read, each saved when it is with one
    of the company's leads. One at a time per company (the row is locked)."""
    db.refresh(company, with_for_update=True)
    start = company.gmail_history_id
    if not start:
        company.gmail_history_id = str(history_id)
        db.commit()
        return 0
    ids, page, latest = [], None, start
    while True:
        response = _get(company, "/history", startHistoryId=start, historyTypes="messageAdded", **({"pageToken": page} if page else {}))
        if response.status_code == 404:
            ids, latest = [], str(history_id)  # Too old for Gmail to list: start again from now.
            break
        response.raise_for_status()
        data = response.json()
        latest = data.get("historyId", latest)
        ids += [added["message"]["id"] for row in data.get("history") or [] for added in row.get("messagesAdded") or []]
        page = data.get("nextPageToken")
        if not page:
            break
    saved = [email for email in (_save_message(db, company, message_id) for message_id in dict.fromkeys(ids)) if email]
    # The notices: each new customer email, with a lead's name when it has one, for admins; and for each rep with a new
    # email (in or out) on their leads, their count, with the customer emails on their own leads. One query: the new
    # emails' leads.
    from models import EmailLead, Lead, User
    incoming = [email for email in saved if email.direction == "in"]
    leads: dict[str, list[tuple[str, str | None]]] = {}
    sales_reps = set()  # An admin with leads of their own has the admins' event already.
    if saved:
        for email_id, name, rep_id, role in (db.query(EmailLead.email_id, Lead.full_name, Lead.assigned_to, User.role)
                                       .join(Lead, Lead.id == EmailLead.lead_id)
                                       .outerjoin(User, User.id == Lead.assigned_to)
                                       .filter(EmailLead.email_id.in_([email.id for email in saved])).all()):
            leads.setdefault(email_id, []).append((name, rep_id))
            if role == "sales_rep":
                sales_reps.add(rep_id)
    notices = []
    rep_notices: dict[str, list[dict]] = {rep_id: [] for rep_id in sales_reps}
    for email in incoming:
        on = leads.get(email.id, [])
        # rep_ids: whose leads it is on; none when one of them is unassigned.
        reps = [rep_id for _, rep_id in on]
        notices.append({"id": email.id, "client": (on[0][0] if on else "") or email.from_address, "subject": email.subject,
                        "rep_ids": reps if all(reps) else []})
        for name, rep_id in on:
            if rep_id in sales_reps and not any(notice["id"] == email.id for notice in rep_notices.get(rep_id, [])):
                rep_notices.setdefault(rep_id, []).append({"id": email.id, "client": name or email.from_address, "subject": email.subject})
    company.gmail_history_id = str(latest)
    db.commit()
    if ids:
        # Open work queues: Unanswered Emails' count now (a customer's email, or a reply that answered one).
        from realtime import publish_realtime_event
        from models import EmailState
        unanswered = db.query(EmailState).filter(EmailState.conversation_ended.is_(False)).count()
        publish_realtime_event({"type": "email_state_changed", "unanswered": unanswered, "emails": notices})
        if rep_notices:
            # Each rep's own count: the unanswered emails on their leads (one query for all of them).
            from sqlalchemy import func
            counts = dict(db.query(Lead.assigned_to, func.count(func.distinct(EmailState.email_id)))
                          .join(EmailLead, EmailLead.email_id == EmailState.email_id).join(Lead, Lead.id == EmailLead.lead_id)
                          .filter(EmailState.conversation_ended.is_(False), Lead.assigned_to.in_(list(rep_notices)))
                          .group_by(Lead.assigned_to).all())
            for rep_id, rep_emails in rep_notices.items():
                publish_realtime_event({"type": "email_state_changed", "unanswered": counts.get(rep_id, 0), "emails": rep_emails,
                                        "user_ids": [rep_id]})
    return len(saved)
