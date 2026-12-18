from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import case, func, desc
from sqlalchemy.orm import Session

from auth import get_current_user, require_admin
from database import get_db
from models import AccessAuditLog, CustomerPageEmbedSite, LeadPriority, User

router = APIRouter(prefix="/api", tags=["System"])


@router.get("/health")
def health():
    return {"status": "ok"}


# Lead priorities (Settings > Priorities): a number, from 0 to 99 as the follow-up filters take, and what it means.
class LeadPriorityBody(BaseModel):
    label: str = Field(min_length=1, max_length=255, pattern=r"\S")


class NewLeadPriority(LeadPriorityBody):
    number: int = Field(ge=0, le=99)


@router.get("/lead-priorities")
def list_lead_priorities(_: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return [{"number": row.number, "label": row.label} for row in db.query(LeadPriority).order_by(LeadPriority.number)]


@router.post("/lead-priorities")
def add_lead_priority(body: NewLeadPriority, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    if db.get(LeadPriority, body.number):
        raise HTTPException(409, f"Priority {body.number} already exists")
    db.add(LeadPriority(number=body.number, label=body.label.strip()))
    db.commit()
    return {"number": body.number, "label": body.label.strip()}


@router.put("/lead-priorities/{number}")
def edit_lead_priority(number: int, body: LeadPriorityBody, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    row = db.get(LeadPriority, number)
    if not row:
        raise HTTPException(404, "Priority not found")
    row.label = body.label.strip()
    db.commit()
    return {"number": number, "label": row.label}


# Leads with this priority keep their number.
@router.delete("/lead-priorities/{number}")
def delete_lead_priority(number: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    db.query(LeadPriority).filter(LeadPriority.number == number).delete()
    db.commit()
    return {"ok": True}


def _apply_audit_filters(
    query,
    user_id: str = "",
    ip_address: str = "",
    path: str = "",
    method: str = "",
    status_filter: str = "",
    search: str = "",
    start_date: str = "",
    end_date: str = "",
):
    if user_id.strip():
        if user_id == "anonymous":
            query = query.filter(AccessAuditLog.user_id.is_(None))
        else:
            query = query.filter(AccessAuditLog.user_id == user_id.strip())

    if ip_address.strip():
        query = query.filter(AccessAuditLog.ip_address.ilike(f"%{ip_address.strip()}%"))

    if path.strip():
        query = query.filter(AccessAuditLog.path == path.strip())

    if method.strip():
        query = query.filter(AccessAuditLog.method == method.strip().upper())

    if status_filter.strip():
        sf = status_filter.strip().lower()
        if sf == "errors":
            query = query.filter(AccessAuditLog.status_code >= 400)
        elif sf == "client_errors":
            query = query.filter(AccessAuditLog.status_code >= 400, AccessAuditLog.status_code < 500)
        elif sf == "server_errors":
            query = query.filter(AccessAuditLog.status_code >= 500)
        elif sf.isdigit():
            query = query.filter(AccessAuditLog.status_code == int(sf))

    if search.strip():
        pattern = f"%{search.strip()}%"
        query = query.filter(
            (AccessAuditLog.path.ilike(pattern)) |
            (AccessAuditLog.user_name.ilike(pattern)) |
            (AccessAuditLog.user_email.ilike(pattern)) |
            (AccessAuditLog.ip_address.ilike(pattern)) |
            (AccessAuditLog.user_agent.ilike(pattern))
        )

    if start_date.strip():
        try:
            start_dt = datetime.fromisoformat(start_date.strip())
            query = query.filter(AccessAuditLog.created_at >= start_dt)
        except ValueError:
            pass

    if end_date.strip():
        try:
            end_dt = datetime.fromisoformat(end_date.strip())
            query = query.filter(AccessAuditLog.created_at <= end_dt)
        except ValueError:
            pass

    return query


@router.get("/system/access-logs")
def get_access_logs(
    user_id: str = Query(default=""),
    ip_address: str = Query(default=""),
    path: str = Query(default=""),
    status_filter: str = Query(default=""),  # "errors", "success", "401", "403", etc.
    method: str = Query(default=""),
    search: str = Query(default=""),
    start_date: str = Query(default=""),
    end_date: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    query = _apply_audit_filters(
        db.query(AccessAuditLog),
        user_id=user_id,
        ip_address=ip_address,
        path=path,
        method=method,
        status_filter=status_filter,
        search=search,
        start_date=start_date,
        end_date=end_date,
    )

    total = query.count()
    items = (
        query.order_by(AccessAuditLog.created_at.desc())
        .offset((page - 1) * limit)
        .limit(limit)
        .all()
    )

    return {
        "items": [item.to_dict() for item in items],
        "total": total,
        "page": page,
        "limit": limit,
    }


@router.get("/system/access-logs/grouped")
def get_access_logs_grouped(
    group_by: str = Query(default="user"),  # "user", "ip", "path", "status"
    user_id: str = Query(default=""),
    ip_address: str = Query(default=""),
    path: str = Query(default=""),
    method: str = Query(default=""),
    status_filter: str = Query(default=""),
    start_date: str = Query(default=""),
    end_date: str = Query(default=""),
    search: str = Query(default=""),
    limit: int = Query(default=100, ge=1, le=500),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if group_by == "user":
        query = (
            db.query(
                AccessAuditLog.user_id,
                AccessAuditLog.user_name,
                AccessAuditLog.user_email,
                AccessAuditLog.user_role,
                func.count(AccessAuditLog.id).label("total_requests"),
                func.count(func.distinct(AccessAuditLog.ip_address)).label("distinct_ips"),
                func.sum(case((AccessAuditLog.status_code >= 400, 1), else_=0)).label("total_errors"),
                func.max(AccessAuditLog.created_at).label("last_active"),
                func.avg(AccessAuditLog.duration_ms).label("avg_duration_ms"),
            )
            .group_by(
                AccessAuditLog.user_id,
                AccessAuditLog.user_name,
                AccessAuditLog.user_email,
                AccessAuditLog.user_role,
            )
            .order_by(desc("total_requests"))
        )
        query = _apply_audit_filters(
            query,
            user_id=user_id,
            ip_address=ip_address,
            path=path,
            method=method,
            status_filter=status_filter,
            search=search,
            start_date=start_date,
            end_date=end_date,
        )
        rows = query.limit(limit).all()
        return {
            "group_by": "user",
            "results": [
                {
                    "user_id": r.user_id,
                    "user_name": r.user_name,
                    "user_email": r.user_email,
                    "user_role": r.user_role,
                    "total_requests": int(r.total_requests or 0),
                    "distinct_ips": int(r.distinct_ips or 0),
                    "total_errors": int(r.total_errors or 0),
                    "last_active": r.last_active.isoformat() if r.last_active else None,
                    "avg_duration_ms": round(float(r.avg_duration_ms or 0), 1),
                }
                for r in rows
            ],
        }

    elif group_by == "ip":
        query = (
            db.query(
                AccessAuditLog.ip_address,
                func.count(AccessAuditLog.id).label("total_requests"),
                func.count(func.distinct(AccessAuditLog.user_id)).label("distinct_users"),
                func.sum(case((AccessAuditLog.status_code >= 400, 1), else_=0)).label("total_errors"),
                func.max(AccessAuditLog.created_at).label("last_active"),
                func.max(AccessAuditLog.user_agent).label("sample_user_agent"),
            )
            .group_by(AccessAuditLog.ip_address)
            .order_by(desc("total_requests"))
        )
        query = _apply_audit_filters(
            query,
            user_id=user_id,
            ip_address=ip_address,
            path=path,
            method=method,
            status_filter=status_filter,
            search=search,
            start_date=start_date,
            end_date=end_date,
        )
        rows = query.limit(limit).all()
        return {
            "group_by": "ip",
            "results": [
                {
                    "ip_address": r.ip_address,
                    "total_requests": int(r.total_requests or 0),
                    "distinct_users": int(r.distinct_users or 0),
                    "total_errors": int(r.total_errors or 0),
                    "last_active": r.last_active.isoformat() if r.last_active else None,
                    "sample_user_agent": r.sample_user_agent or "",
                }
                for r in rows
            ],
        }

    elif group_by == "path":
        query = (
            db.query(
                AccessAuditLog.method,
                AccessAuditLog.path,
                func.count(AccessAuditLog.id).label("total_requests"),
                func.sum(case((AccessAuditLog.status_code >= 400, 1), else_=0)).label("total_errors"),
                func.avg(AccessAuditLog.duration_ms).label("avg_duration_ms"),
                func.max(AccessAuditLog.created_at).label("last_active"),
            )
            .group_by(AccessAuditLog.method, AccessAuditLog.path)
            .order_by(desc("total_requests"))
        )
        query = _apply_audit_filters(
            query,
            user_id=user_id,
            ip_address=ip_address,
            path=path,
            method=method,
            status_filter=status_filter,
            search=search,
            start_date=start_date,
            end_date=end_date,
        )
        rows = query.limit(limit).all()
        return {
            "group_by": "path",
            "results": [
                {
                    "method": r.method,
                    "path": r.path,
                    "total_requests": int(r.total_requests or 0),
                    "total_errors": int(r.total_errors or 0),
                    "avg_duration_ms": round(float(r.avg_duration_ms or 0), 1),
                    "last_active": r.last_active.isoformat() if r.last_active else None,
                }
                for r in rows
            ],
        }

    elif group_by == "status":
        query = (
            db.query(
                AccessAuditLog.status_code,
                func.count(AccessAuditLog.id).label("total_requests"),
                func.count(func.distinct(AccessAuditLog.user_id)).label("distinct_users"),
                func.count(func.distinct(AccessAuditLog.ip_address)).label("distinct_ips"),
                func.avg(AccessAuditLog.duration_ms).label("avg_duration_ms"),
                func.max(AccessAuditLog.created_at).label("last_active"),
            )
            .group_by(AccessAuditLog.status_code)
            .order_by(desc("total_requests"))
        )
        query = _apply_audit_filters(
            query,
            user_id=user_id,
            ip_address=ip_address,
            path=path,
            method=method,
            status_filter=status_filter,
            search=search,
            start_date=start_date,
            end_date=end_date,
        )
        rows = query.limit(limit).all()
        return {
            "group_by": "status",
            "results": [
                {
                    "status_code": r.status_code,
                    "total_requests": int(r.total_requests or 0),
                    "distinct_users": int(r.distinct_users or 0),
                    "distinct_ips": int(r.distinct_ips or 0),
                    "avg_duration_ms": round(float(r.avg_duration_ms or 0), 1),
                    "last_active": r.last_active.isoformat() if r.last_active else None,
                }
                for r in rows
            ],
        }

    else:
        return {"group_by": group_by, "results": []}
        # Default or fallback
        return {"group_by": group_by, "results": []}


# Websites allowed to show the customer page in a frame (Settings > Customer page embedding).
class EmbedSiteBody(BaseModel):
    # A website's address: https://site.com, or with a port; no path.
    origin: str = Field(min_length=8, max_length=255)


def _clean_origin(value: str) -> str:
    import re
    origin = value.strip().rstrip('/').lower()
    if not re.fullmatch(r'https?://[a-z0-9.-]+(:[0-9]+)?', origin):
        raise HTTPException(422, 'Enter a website address like https://site.com, without a path.')
    return origin


@router.get("/embed-sites")
def list_embed_sites(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    return [row.origin for row in db.query(CustomerPageEmbedSite).order_by(CustomerPageEmbedSite.origin)]


@router.post("/embed-sites")
def add_embed_site(body: EmbedSiteBody, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    origin = _clean_origin(body.origin)
    if db.get(CustomerPageEmbedSite, origin):
        raise HTTPException(409, f"{origin} is already on the list")
    db.add(CustomerPageEmbedSite(origin=origin))
    db.commit()
    return {"origin": origin}


@router.delete("/embed-sites")
def delete_embed_site(origin: str, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    db.query(CustomerPageEmbedSite).filter(CustomerPageEmbedSite.origin == origin.strip().rstrip('/').lower()).delete()
    db.commit()
    return {"ok": True}


@router.get("/gmail/oauth/callback")
def gmail_oauth_callback(state: str = "", code: str = "", error: str = "", db: Session = Depends(get_db)):
    """Where Google sends the browser after Connect Gmail (public: the signed state names the company). Back to the
    Companies page, saying how it went."""
    import jwt as pyjwt
    from fastapi.responses import RedirectResponse
    from auth import _secret_key
    from gmail_mail import CALLBACK_PATH, finish_connect
    try:
        origin = pyjwt.decode(state, _secret_key(), algorithms=["HS256"])["redirect_uri"].removesuffix(CALLBACK_PATH)
    except pyjwt.PyJWTError:
        raise HTTPException(400, "The Gmail connection expired. Try again.")
    if error or not code:
        return RedirectResponse(origin + "/settings/companies?gmail=cancelled", status_code=303)
    try:
        company = finish_connect(db, code, state)
    except HTTPException:
        return RedirectResponse(origin + "/settings/companies?gmail=failed", status_code=303)
    # Gmail starts telling the CRM about new mail.
    from gmail_mail import start_watch
    try:
        start_watch(company)
        db.commit()
    except HTTPException:
        db.rollback()
        return RedirectResponse(origin + "/settings/companies?gmail=nomail", status_code=303)
    return RedirectResponse(origin + "/settings/companies?gmail=connected", status_code=303)


@router.post("/gmail/push/{company_id}")
async def gmail_push(company_id: str, request: Request, token: str = "", db: Session = Depends(get_db)):
    """The company's Pub/Sub push: Gmail has new mail (public; checked by the address's token). An error makes Pub/Sub
    push it again."""
    import base64
    import json
    from fastapi.responses import Response
    from gmail_mail import check_push, sync_mailbox
    from models import Company
    company = db.get(Company, company_id)
    if company is None:
        raise HTTPException(404, "Not found")
    check_push(company, token)
    try:
        history_id = json.loads(base64.b64decode((await request.json())["message"]["data"]))["historyId"]
    except (KeyError, TypeError, ValueError):
        return Response(status_code=204)  # Not a Gmail notice: nothing to do, no retry.
    if company.gmail_refresh_token:
        sync_mailbox(db, company, history_id)
    return Response(status_code=204)


def _email_message(row):
    """An email as the lead's Email tab shows it."""
    return {"message_id": row.id, "timestamp": int(row.sent_at.replace(tzinfo=timezone.utc).timestamp()),
            "platform": "email", "role": "user" if row.direction == "in" else "agent",
            "text": (row.subject + "\n\n" if row.subject else "") + row.body_text,
            "subject": row.subject, "from_address": row.from_address}


@router.get("/leads/{lead_id}/emails")
def lead_emails(lead_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The lead's emails (its company's Gmail, and those the CRM sent), oldest first, as the lead's Email tab shows them."""
    from models import Email, EmailLead
    from routes.leads import _get_visible_lead_or_404
    lead = _get_visible_lead_or_404(lead_id, user, db)
    rows = (db.query(Email).join(EmailLead, EmailLead.email_id == Email.id).filter(EmailLead.lead_id == lead.id)
            .order_by(Email.sent_at).all())
    return {"messages": [_email_message(row) for row in rows]}


# An email sent by SES (a company without Gmail): its SES message id, marked, in place of a Gmail id.
SES_EMAIL = "ses:"


class LeadEmail(BaseModel):
    to: str = Field(min_length=3, max_length=320)
    subject: str = Field(min_length=1, max_length=998)
    html: str = Field(min_length=1, max_length=500_000)
    # The lead's email answered: the new one goes in its thread.
    reply_to: str | None = Field(default=None, max_length=36)
    # Files of the lead attached: "attachment:<id>" (its files), "document:<job id>:<id>" (a job's customer page
    # documents) or "signed:<id>" (the signed PDF archive), as the lead's Files show them.
    lead_files: list[str] = Field(default=[], max_length=50)
    # Files uploaded from the computer.
    files: list[UploadFile] = Field(default=[], max_length=50)
    # The pictures in the email (such as the company logo), each named inline-<n>, its HTML pointing to cid:inline-<n>.
    inline_images: list[UploadFile] = Field(default=[], max_length=20)


# Gmail sends at most 25 MB of attachments.
ATTACHMENTS_LIMIT = 25 * 1024 * 1024
ATTACHMENTS_TOO_BIG = "The attachments are over 25 MB in total. Remove some and send again."
INLINE_IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}


def _with_inline_images(html, uploads):
    """The email's pictures, sent beside it (inline_images), back in its HTML as data: images, which the sending makes
    inline parts. They come apart from the HTML because the firewall blocks a request with a data: image written in it."""
    import base64
    import re
    for upload in uploads:
        name, content_type = upload.filename or "", (upload.content_type or "").lower()
        if not re.fullmatch(r"inline-\d{1,3}", name) or content_type not in INLINE_IMAGE_TYPES:
            raise HTTPException(400, "A picture in the email could not be read. Remove it and send again.")
        source = f"data:{content_type};base64,{base64.b64encode(upload.file.read()).decode()}"
        html = re.sub(rf"cid:{name}(?=[\"'])", lambda _: source, html)
    return html


def _lead_file(ref, lead, user, db):
    """(file name, bytes, content type) of one of the lead's files, as its Files show it (lead_files above)."""
    from job_documents import job_document, job_document_items
    from models import LeadAttachment, LeadJob
    kind, _, key = ref.partition(":")
    office = user.role not in ("dispatch", "foreman")
    if kind == "attachment":
        row = db.query(LeadAttachment).filter_by(id=key, lead_id=lead.id).first()
        if row is not None:
            from routes.leads import _clean_optional_text, _stored_attachment_bytes, download_opportunity_document
            content = _stored_attachment_bytes(row)
            smartmoving_id = _clean_optional_text(lead.smartmoving_id)
            if content is None and (row.external_source or "").strip().lower() == "smartmoving" and smartmoving_id:
                fetched = download_opportunity_document(smartmoving_id, document_id=(row.source_external_id or "").strip(),
                                                        document_url=(row.external_url or "").strip())
                content = fetched.get("content") if fetched.get("ok") else None
            if content is None:
                raise HTTPException(400, f"{row.file_name} is a link, not a stored file, so it can't be attached.")
            return row.file_name, content, row.content_type
    if kind == "document":
        job_id, _, document_id = key.partition(":")
        job = db.query(LeadJob).filter_by(id=job_id, lead_id=lead.id).first()
        if job is not None:
            names = {item["id"]: item["file_name"] for item in job_document_items(db, job, history=office)}
            if document_id in names:
                return names[document_id], job_document(db, job, document_id)[0], "application/pdf"
    if kind == "signed" and office:
        from routes.signed_pdfs import signed_pdf_file
        found = signed_pdf_file(db, lead, key)
        if found is not None:
            return (*found, "application/pdf")
    raise HTTPException(404, "A chosen file was not found on this lead.")


@router.post("/leads/{lead_id}/emails")
def send_lead_email(lead_id: str, body: Annotated[LeadEmail, Form()], user: User = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    """An email to the lead from its Email tab, from the company's address: through its Gmail when it uses Gmail (in its
    Sent folder; the customer's replies come back to the lead), else by SES. Saved on the lead, and returned as the tab
    shows it. Only to one of the lead's email addresses. Attachments: files uploaded and the lead's files chosen (Gmail
    only)."""
    import gmail_mail
    from customer_email_auth import send_company_email
    from models import Email, EmailLead, LeadContact, contact_key
    from routes.leads import _get_visible_lead_or_404, _html_to_text
    from routes.public_moves import _company_for
    lead = _get_visible_lead_or_404(lead_id, user, db)
    to = contact_key("email", body.to)
    addresses = {contact_key("email", lead.email)} | {key for (key,) in db.query(LeadContact.normalized).filter(
        LeadContact.lead_id == lead.id, LeadContact.kind == "email")}
    if "@" not in to or to not in addresses:
        raise HTTPException(400, "Send only to one of this lead's email addresses.")
    answered = None
    if body.reply_to:
        answered = db.query(Email).join(EmailLead, EmailLead.email_id == Email.id).filter(
            Email.id == body.reply_to, EmailLead.lead_id == lead.id).first()
        if answered is None:
            raise HTTPException(404, "The email you are replying to was not found on this lead.")
    company = _company_for(lead, db)
    if company is None or not (company.sender_email or "").strip():
        raise HTTPException(400, "This lead's company has no sender email set up, so the email can't be sent.")
    # Over the limit by their sizes alone: refused before any file is read.
    if sum(upload.size or 0 for upload in [*body.files, *body.inline_images]) > ATTACHMENTS_LIMIT:
        raise HTTPException(400, ATTACHMENTS_TOO_BIG)
    html = _with_inline_images(body.html, body.inline_images)
    subject, text = body.subject.strip(), _html_to_text(html)
    attachments = [(upload.filename or "attachment", upload.file.read(), upload.content_type or "") for upload in body.files]
    attachments += [_lead_file(ref, lead, user, db) for ref in dict.fromkeys(body.lead_files)]
    if sum(len(content) for _, content, _ in attachments) > ATTACHMENTS_LIMIT:
        raise HTTPException(400, ATTACHMENTS_TOO_BIG)
    try:
        if gmail_mail.uses_gmail(company):
            # A reply goes in a Gmail thread; an email the CRM sent by SES before has none.
            thread = answered if answered is not None and not answered.gmail_message_id.startswith(SES_EMAIL) else None
            email = gmail_mail.send(company, to, subject, text, html, lead=lead, reply_to=thread, attachments=attachments)
        elif attachments:
            raise HTTPException(400, "Attachments are sent through the company's Gmail: connect Gmail in the company's settings.")
        else:
            message_id = SES_EMAIL + send_company_email(to, subject, text, company, html)
            email = gmail_mail.save_sent(company, lead, message_id, answered.thread_id if answered else message_id, to, subject, text)
    except gmail_mail.SendError as failed:
        # The Email tab shows the mail service's own error, whole.
        raise HTTPException(failed.status_code, f"{failed.detail} {failed.original}") from failed
    db.commit()
    return _email_message(email)


