from catalog_names import resolve_catalog_names
import customer_page_states
from inventory_edits import InventoryEdits, load_inventory_editor, save_inventory_edits, report_inventory, lead_job_id
"""Verified, job-scoped public access. Staff credentials never enter the public page."""
from manual_inventory import ManualInventoryInput
from spark_history import archive_report_for_new_media, report_history
from estimate_signature_history import attach_signatures, signed_estimates
from pricing_addresses import unpicked_addresses, with_job_locations
from report_files import active_report_files, move_files, file_list, remove_report_file, preview_report_file
import hmac
import json
import logging
import os
import re
import secrets
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Literal
from types import SimpleNamespace
from uuid import uuid4
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import boto3
from fastapi import APIRouter, BackgroundTasks, Depends, File, Header, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import case, func, or_, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, joinedload

from auth import get_current_user, require_admin
from config import get_config
from company_colors import resolve_company_color
from database import get_db
from libs.aircall.client import find_number_id, send_sms
from models import Lead, LeadJob, Company, User, LeadAttachment, LeadLiveSwitch, PublicMoveAccess, PublicMoveSession, PublicMoveRepVerification, PublicMoveUpload, PublicMoveRate, PublicMovePendingUpload, WalkthroughRequest, LeadPayment, EstimateSignature, job_number
from public_move_security import digest, secret_digest, link_token, contact_fingerprint, normalize_phone, file_type
from public_move_sync import queue_files, sync_status
from routes.leads import LeadContactInput, save_lead_contacts, _get_visible_lead_or_404, _get_user_company_ids, _persist_job_route, _read_job_route, _upload_attachment_bytes_to_s3, _delete_s3_url, _safe_attachment_name

router = APIRouter(tags=['Customer move portal'])
logger = logging.getLogger('moving-crm')

NOW = datetime.utcnow
# The one switch: customers can see everything and sign, but change nothing, until changes made at the same time by a
# rep and a customer reach each other. The customer page reads it (verify-options), and the link message says so.
# Set to True to let customers edit their move again.
CUSTOMER_CAN_EDIT = True


def setting(name):
    return str(get_config().get(name) or os.getenv(name, '')).strip()


def rate(db, key, limit=90, seconds=60):
    window = int(time.time()) // seconds
    hashed = digest(key)
    stmt = insert(PublicMoveRate).values(key=hashed, window=window, count=1)
    stmt = stmt.on_conflict_do_update(index_elements=['key'], set_={
        'window': window,
        'count': case((PublicMoveRate.window == window, PublicMoveRate.count + 1), else_=1),
    }).returning(PublicMoveRate.count)
    count = db.execute(stmt).scalar_one()
    db.commit()
    if count > limit:
        raise HTTPException(429, 'Too many requests. Please try again later.', headers={'Retry-After': str(seconds)})


def public_access(access_id: str, request: Request, db: Session = Depends(get_db)):
    rate(db, 'ip:' + (request.client.host if request.client else 'unknown'), 120)
    row = db.get(PublicMoveAccess, access_id)
    supplied = request.headers.get('x-public-link', '')
    if not row or row.revoked or row.expires_at < NOW() or not (hmac.compare_digest(row.token_hash, digest(supplied)) or is_rep_request(row, request)):
        raise HTTPException(404, 'This link is unavailable or expired. Please contact your moving team.')
    return row


def rep_link_token(access):
    return secret_digest('rep-move-link:' + access.id + ':' + access.token_hash)


def is_rep_request(access, request):
    return bool(request and hmac.compare_digest(request.headers.get('x-public-link', ''), rep_link_token(access)))


def rep_contacts(access, db):
    lead = db.get(Lead, access.lead_id)
    job = db.get(LeadJob, access.job_id)
    company_id = (job.company_id if job else None) or lead.company_id
    company = db.get(Company, company_id) if company_id else db.query(Company).filter(Company.is_default_company.is_(True)).one_or_none()
    rep = db.get(User, lead.assigned_to) if lead.assigned_to else None
    contacts = {}
    for channel, label, phone in [('rep_sms', 'Assigned rep', rep.phone if rep else None),
                                  ('company_sms', 'Company phone', company.phone if company else None)]:
        try:
            normalized = normalize_phone(phone)
        except ValueError:
            continue
        contacts[channel] = {'label': label, 'phone': normalized}
    fingerprint = secret_digest('rep-contact:' + json.dumps([lead.assigned_to, company.id if company else None, contacts], sort_keys=True))
    return contacts, fingerprint, company


def verification_fingerprint(access, db, request):
    if is_rep_request(access, request):
        return rep_contacts(access, db)[1]
    return contact_fingerprint(db.get(Lead, access.lead_id))


def verification_state(access, db, request):
    if not is_rep_request(access, request):
        return access
    # The caller holds the access-row lock, which serializes first creation too.
    state = db.get(PublicMoveRepVerification, access.id)
    if state is None:
        state = PublicMoveRepVerification(id=access.id)
        db.add(state)
        db.flush()
    return state


def verified(access: PublicMoveAccess = Depends(public_access), request: Request = None, db: Session = Depends(get_db), response: Response = None):
    session = db.get(PublicMoveSession, digest(request.headers.get('x-public-session', '')))
    lead = db.get(Lead, access.lead_id)
    if not session or session.access_id != access.id or session.expires_at < NOW() or session.contact_hash != verification_fingerprint(access, db, request):
        raise HTTPException(401, 'Please verify your phone or email to continue.')
    set_move_page_cookie(response, access, request.headers.get('x-public-session', ''), min(session.expires_at, access.expires_at), is_rep_request(access, request))
    return access


def set_move_page_cookie(response, access, token, expires_at, rep=False):
    if response is not None:
        response.set_cookie('cm_rep' if rep else 'cm_customer', token,
                            max_age=max(0, int((expires_at - NOW()).total_seconds())),
                            path=f'/move/{access.id}', secure=True, httponly=True, samesite='lax')


def embed_policy(db) -> str:
    """The customer page's Content-Security-Policy: framed only by itself and the websites in Settings > Customer page
    embedding (customer_page_embed_sites). On prod CloudFront replaces it with its own fixed list."""
    from models import CustomerPageEmbedSite
    origins = ' '.join(origin for (origin,) in db.query(CustomerPageEmbedSite.origin).order_by(CustomerPageEmbedSite.origin))
    return f"frame-ancestors 'self'{' ' + origins if origins else ''}; object-src 'none'; base-uri 'self'"


@router.get('/move/s/{code}', include_in_schema=False)
def open_short_link(code: str, db: Session = Depends(get_db)):
    """A short customer page link: on to the page's full link, while it opens."""
    from fastapi.responses import HTMLResponse, RedirectResponse
    access = db.query(PublicMoveAccess).filter_by(short_code=code).first() if re.fullmatch(r'[A-Za-z0-9]{10}', code) else None
    if access is None or access.revoked or access.expires_at <= NOW():
        return HTMLResponse('<!doctype html><meta charset="utf-8"><title>Link not active</title><p>This link is no longer active. '
                            'Please contact your moving company for a new one.</p>', status_code=404, headers={'Cache-Control': 'no-store'})
    return RedirectResponse(public_url(access), status_code=302, headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})


@router.get('/move/{access_id}', include_in_schema=False)
def initial_move_page(access_id: str, request: Request, db: Session = Depends(get_db)):
    from pathlib import Path
    from fastapi.responses import HTMLResponse
    from customer_page_html import render, with_title
    template_path = Path(__file__).resolve().parents[1] / 'customer-page.html'
    if not template_path.exists():
        template_path = Path(__file__).resolve().parents[2] / 'frontend/dist/index.html'
    template = template_path.read_text(encoding='utf-8')
    # Titled like the estimate's file: Estimate - customer - company.
    link = db.get(PublicMoveAccess, access_id)
    lead = db.get(Lead, link.lead_id) if link and not link.revoked and link.expires_at > NOW() else None
    if lead:
        template = with_title(template, ' - '.join(value for value in ('Estimate', (lead.full_name or '').strip(), _company_details(_company_for(lead, db))['name']) if value))
    rep = request.query_params.get('audience') == 'rep'
    token = request.cookies.get('cm_rep' if rep else 'cm_customer', '')
    bootstrap = None
    if token:
        access = db.get(PublicMoveAccess, access_id)
        session = db.get(PublicMoveSession, digest(token))
        if access and not access.revoked and access.expires_at > NOW() and session and session.access_id == access.id and session.expires_at > NOW():
            key = rep_link_token(access) if rep else link_token(access.id)
            scoped_request = Request({**request.scope, 'headers': [(b'x-public-link', key.encode())]})
            if hmac.compare_digest(session.contact_hash, verification_fingerprint(access, db, scoped_request)):
                bootstrap = {'accessId': access.id, 'rep': rep, 'key': key, 'session': token,
                             'expiresAt': min(session.expires_at, access.expires_at).replace(tzinfo=timezone.utc).timestamp() * 1000,
                             'move': move_section('move', access, db, scoped_request)}
    return HTMLResponse(render(template, bootstrap), headers={
        'Cache-Control': 'no-store, private', 'Referrer-Policy': 'no-referrer',
        'X-Content-Type-Options': 'nosniff', 'Vary': 'Cookie', 'Content-Security-Policy': embed_policy(db)})


@router.post('/api/public-moves/{access_id}/realtime-token')
def customer_realtime_token(access: PublicMoveAccess = Depends(verified), request: Request = None, db: Session = Depends(get_db)):
    import jwt
    session = db.get(PublicMoveSession, digest(request.headers.get('x-public-session', '')))
    expires = min(access.expires_at, session.expires_at, NOW() + timedelta(hours=2))
    token = jwt.encode({'sub': access.id, 'role': 'customer_updates', 'purpose': 'customer_updates',
                        'lead_id': access.lead_id, 'iss': os.getenv('JWT_ISSUER', 'moving-crm'),
                        'exp': int(expires.replace(tzinfo=timezone.utc).timestamp())},
                       os.environ['JWT_SECRET'], algorithm='HS256')
    return {'token': token}


class Stop(BaseModel):
    address: str = Field(min_length=1, max_length=1000)
    type: Literal['pickup', 'delivery'] | None = None

    @field_validator('address')
    @classmethod
    def address_required(cls, value):
        if not value.strip(): raise ValueError('Stop address is required')
        return value.strip()


class Intake(BaseModel):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    source: str = Field(min_length=1, max_length=50)
    company_id: str | None = None
    move_date: date
    pickup: str = Field(min_length=1, max_length=1000)
    delivery: str = Field(min_length=1, max_length=1000)
    stops: list[Stop] = Field(default_factory=list, max_length=20)
    phone: str = Field(min_length=1, max_length=50)
    email: str | None = Field(default=None, max_length=254)

    @field_validator('first_name', 'last_name', 'source', 'pickup', 'delivery')
    @classmethod
    def nonblank(cls, value):
        if not value.strip(): raise ValueError('This field is required')
        return value.strip()

    @field_validator('phone')
    @classmethod
    def phone_number(cls, value):
        return normalize_phone(value)

    @field_validator('email')
    @classmethod
    def email_address(cls, value):
        if not value or not value.strip(): return None
        value = value.strip().lower()
        if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', value): raise ValueError('Provide a valid email address')
        return value


def public_url(row, rep=False):
    origin = _public_origin()
    return f'{origin}/move/{row.id}' + ('?audience=rep' if rep else '') + f'#key={rep_link_token(row) if rep else link_token(row.id)}' + ('&audience=rep' if rep else '')


SHORT_CODE_CHARACTERS = 'abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789'  # No 0/O, 1/l/I.


def short_customer_url(access):
    """The customer page's short link (/move/s/<code>): opens the same page as public_url. Its code is made the first
    time, on the row (no query); saved with the row."""
    if not access.short_code:
        # 56^10 codes: a repeat is not a real possibility, and the column's unique index refuses one anyway.
        access.short_code = ''.join(secrets.choice(SHORT_CODE_CHARACTERS) for _ in range(10))
    return f'{_public_origin()}/move/s/{access.short_code}'


def _public_origin():
    # Older deployments supplied the comma-separated CloudFront aliases here.
    # The first configured alias is the canonical customer/rep website.
    origin = setting('PUBLIC_MOVE_ORIGIN').split(',', 1)[0].strip().rstrip('/')
    try:
        parsed = urlsplit(origin)
        valid = (parsed.scheme == 'https' and parsed.hostname and not parsed.username
                 and not parsed.password and not parsed.path and not parsed.query
                 and not parsed.fragment and not any(c.isspace() for c in origin))
        parsed.port  # Reject malformed ports as configuration errors.
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(503, 'The customer website origin is not configured')
    return origin


def create_customer_page_access(db, lead, job, key_hash, request_hash):
    access_id = str(uuid4())
    access = PublicMoveAccess(id=access_id, lead_id=lead.id, job_id=job.id, key_hash=key_hash,
                              request_hash=request_hash, token_hash=digest(link_token(access_id)),
                              expires_at=NOW()+timedelta(days=90))
    db.add(access)
    return access


@router.post('/api/inventory')
def intake(body: Intake, request: Request, x_api_secret: str = Header(default=''), idempotency_key: str = Header(min_length=8, max_length=128), db: Session = Depends(get_db)):
    # Trace only this endpoint's operations; keep credentials and SQL parameters out.
    from fastapi.responses import JSONResponse
    from fastapi.encoders import jsonable_encoder
    from sqlalchemy.exc import SQLAlchemyError

    definitions = [
        ('authenticate', 'endpoint'), ('rate_limit', 'db'),
        ('idempotency_lock', 'db'), ('find_existing_request', 'db'),
        ('validate_existing_request', 'endpoint'), ('validate_company', 'db'),
        ('create_lead', 'db'), ('create_job', 'db'), ('save_job_route', 'db'),
        ('create_customer_access', 'db'), ('commit', 'db'),
        ('build_customer_url', 'endpoint'), ('send_customer_sms', 'aircall'), ('send_customer_email', 'ses'), ('rollback', 'db'),
    ]
    actions = [dict(action=name, target=target, status='not_attempted', response=None, error=None)
               for name, target in definitions]
    by_name = {row['action']: row for row in actions}
    current = None
    committed = False
    result = {}

    def run(name, operation, response=lambda value: value):
        nonlocal current
        current = by_name[name]
        current['status'] = 'in_progress'
        value = operation()
        current.update(status='succeeded', response=response(value))
        return value

    def authenticate():
        expected = setting('PUBLIC_MOVE_API_KEY')
        if not expected or not hmac.compare_digest(expected, x_api_secret):
            raise HTTPException(401, 'Not authorized')
        return expected

    try:
        expected = run('authenticate', authenticate, lambda _: {'authorized': True})
        run('rate_limit', lambda: rate(db, 'intake:' + digest(expected), 60), lambda _: {'allowed': True})
        key = secret_digest('intake:' + idempotency_key)
        run('idempotency_lock', lambda: db.execute(text('SELECT pg_advisory_xact_lock(:key)'),
            {'key': int(key[:15], 16)}), lambda _: {'acquired': True})
        payload_hash = digest(json.dumps(body.model_dump(mode='json'), sort_keys=True))
        existing = run('find_existing_request', lambda: db.query(PublicMoveAccess).filter(
            PublicMoveAccess.key_hash == key).first(), lambda row: {'found': row is not None})
        if existing:
            def validate_existing():
                if existing.request_hash != payload_hash:
                    raise HTTPException(409, 'Idempotency key was already used for different details')
                if existing.revoked or existing.expires_at < NOW():
                    raise HTTPException(409, 'This request exists but its link has expired or was revoked')
                return {'reused': True}
            run('validate_existing_request', validate_existing)
            result = {'lead_id': existing.lead_id, 'job_id': existing.job_id}
            access = existing
        else:
            def validate_company():
                if body.company_id and not db.get(Company, body.company_id):
                    raise HTTPException(400, 'Unknown company')
                return {'company_id': body.company_id, 'valid': True}
            run('validate_company', validate_company)
            def create_lead():
                row = Lead(full_name=f'{body.first_name} {body.last_name}', company_id=body.company_id, source=body.source,
                    phone=body.phone, email=body.email, move_date=body.move_date.isoformat(), pickup_zip=body.pickup,
                    delivery_zip=body.delivery, status='new')
                db.add(row)
                db.flush()
                return row
            lead = run('create_lead', create_lead, lambda row: {'lead_id': row.id})
            def create_job():
                row = LeadJob(lead_id=lead.id, company_id=body.company_id, job_order=1,
                    move_date=body.move_date.isoformat(), pickup_zip=body.pickup, delivery_zip=body.delivery,
                    stop_types=json.dumps([stop.model_dump() for stop in body.stops]))
                db.add(row)
                db.flush()
                return row
            job = run('create_job', create_job, lambda row: {'job_id': row.id})
            run('save_job_route', lambda: _persist_job_route(db, job.id, body.pickup,
                [stop.address for stop in body.stops], body.delivery),
                lambda _: {'job_id': job.id, 'pickup_count': 1, 'stop_count': len(body.stops), 'delivery_count': 1})
            access = run('create_customer_access', lambda: create_customer_page_access(db, lead, job, key, payload_hash),
                lambda row: {'access_id': row.id, 'expires_at': row.expires_at})
            # Capture IDs before commit expires ORM attributes.
            result = {'lead_id': lead.id, 'job_id': job.id}
            run('commit', db.commit, lambda _: {'committed': True})
            committed = True
            from first_contact_state import add_created_lead
            add_created_lead(result['lead_id'])
        url = run('build_customer_url', lambda: public_url(access), lambda value: {'url': value})
        result['url'] = url
        failures = []
        dry_run = (setting('PUBLIC_MOVE_LINK_DRY_RUN') or 'true').strip().lower() != 'false'
        for name, recipient, deliver in [
            ('send_customer_sms', lead.phone if existing is None else None, deliver_customer_link_sms),
            ('send_customer_email', lead.email if existing is None else None, deliver_customer_link_email),
        ]:
            if existing is not None:
                by_name[name]['response'] = {'message': 'Existing submission; customer link is not resent.'}
            elif not recipient or not recipient.strip():
                by_name[name]['response'] = {'message': 'No recipient provided.'}
            elif dry_run:
                by_name[name]['response'] = {'dry_run': True, 'message': 'Customer-link delivery is disabled by PUBLIC_MOVE_LINK_DRY_RUN.'}
            else:
                try:
                    run(name, lambda: deliver(lead, access, db))
                except Exception as delivery_error:
                    by_name[name].update(status='failed', error={
                        'type': type(delivery_error).__name__,
                        'message': delivery_error.detail if isinstance(delivery_error, HTTPException) else 'The message provider could not send this message.',
                        'http_status': delivery_error.status_code if isinstance(delivery_error, HTTPException) else 502})
                    failures.append((name, delivery_error))
        if failures:
            name, delivery_error = failures[0]
            current = by_name[name]
            if isinstance(delivery_error, HTTPException): raise delivery_error
            raise HTTPException(502, 'The message provider could not send this message.')
        return {**result, 'status': 'succeeded', 'reused': existing is not None, 'actions': actions}
    except Exception as exc:
        code = exc.status_code if isinstance(exc, HTTPException) else 500
        # SQLAlchemy exception strings include SQL and bound customer data.
        if isinstance(exc, HTTPException):
            message = exc.detail
        elif isinstance(exc, SQLAlchemyError):
            message = 'Database operation failed.'
        else:
            message = 'The operation failed unexpectedly.'
        error = {'type': type(exc).__name__, 'message': message, 'http_status': code}
        if isinstance(exc, SQLAlchemyError):
            sqlstate = getattr(getattr(exc, 'orig', None), 'sqlstate', None) or getattr(getattr(exc, 'orig', None), 'pgcode', None)
            if sqlstate: error['database_code'] = sqlstate
        if current is not None:
            current.update(status='failed', error=error)
        try:
            db.rollback()
            by_name['rollback'].update(status='succeeded', response={'rolled_back': True})
            if not committed:
                for name in ('create_lead', 'create_job', 'save_job_route', 'create_customer_access'):
                    if by_name[name]['status'] == 'succeeded': by_name[name]['status'] = 'rolled_back'
        except Exception as rollback_error:
            by_name['rollback'].update(status='failed', error={'type': type(rollback_error).__name__,
                'message': 'Database rollback failed.'})
        return JSONResponse(status_code=code, headers=exc.headers if isinstance(exc, HTTPException) else None,
            content=jsonable_encoder({**(result if committed else {}), 'status': 'partial' if committed else 'failed',
                'detail': message, 'error': error, 'actions': actions}))


@router.get('/api/public-moves/{access_id}/verify-options')
def verify_options(access: PublicMoveAccess = Depends(public_access), db: Session = Depends(get_db), request: Request = None):
    lead = db.query(Lead).options(joinedload(Lead.contacts)).filter(Lead.id == access.lead_id).one()
    shown = _company_details(_company_for(lead, db))
    company_color = shown['color']
    if is_rep_request(access, request):
        contacts, _, company = rep_contacts(access, db)
        rep_shown = _company_details(company) if company else shown
        return {'audience': 'rep', 'options': [{'channel': channel, 'label': value['label'], 'destination': '***' + value['phone'][-4:]} for channel, value in contacts.items()],
                'company': {**{key: rep_shown[key] for key in ('name', 'logo', 'phone', 'office_address')},
                            'color': company.color if company and company.color else company_color}}
    def masked(kind, value):
        if kind == 'phone':
            return '***' + value[-4:]
        local, domain = value.split('@', 1)
        return local[:1] + '***@' + domain
    # The phone first: the page checks the first option by default.
    options = []
    if lead.phone: options.append({'channel': 'sms', 'destination': masked('phone', lead.phone)})
    if lead.email:
        options.append({'channel': 'email', 'destination': masked('email', lead.email)})
    # Extras after the main ones; the code request names the extra by its id.
    options += [{'channel': 'sms' if row.kind == 'phone' else 'email', 'destination': masked(row.kind, row.value), 'contact_id': row.id}
                for row in lead.contacts if row.kind == 'phone' or '@' in row.value]
    shown_to_customer = {
        'options': options,
        'customer_can_edit': CUSTOMER_CAN_EDIT,
        'link_sms': customer_link_sms_notice(access),
        'link_email': customer_link_email_notice(access),
        # The page's header before the customer is verified: the company's public details only.
        'company': {key: shown[key] for key in ('name', 'color', 'logo', 'phone', 'office_address')},
    }
    # The customer opened the page (the rep's own visits are not counted): Verified when their verified session came
    # with it, else Opened, for the work queue's Customer page card.
    token = request.headers.get('x-public-session', '') if request else ''
    session = db.get(PublicMoveSession, digest(token)) if token else None
    returning = (session is not None and session.access_id == access.id and session.expires_at > NOW()
                 and hmac.compare_digest(session.contact_hash, contact_fingerprint(lead)))
    if customer_page_states.advance(db, access, customer_page_states.VERIFIED if returning else customer_page_states.OPENED):
        db.commit()
        customer_page_states.publish_row(db, access.lead_id)
    return shown_to_customer


class CodeRequest(BaseModel):
    channel: Literal['sms', 'email', 'rep_sms', 'company_sms']
    # An extra phone or email of the lead; without it the code goes to the main one.
    contact_id: str | None = Field(default=None, max_length=36)


def deliver_code(lead, channel, code, db: Session):
    message = customer_page_states.VERIFICATION_CODE_TEXT.format(code=code)
    region = setting('AWS_REGION') or 'us-east-1'
    if channel == 'email':
        sender = setting('PUBLIC_MOVE_EMAIL_FROM')
        if not sender: raise HTTPException(503, 'Email verification is not configured. Please contact the moving team.')
        boto3.client('ses', region_name=region).send_email(Source=sender, Destination={'ToAddresses': [lead.email]}, Message={
            'Subject': {'Data': 'Your verification code'}, 'Body': {'Text': {'Data': message}}})
    else:
        # The default supplies a sender only; never assign it to the lead/job.
        company = db.get(Company, lead.company_id) if lead.company_id else db.query(Company).filter(
            Company.is_default_company.is_(True)
        ).one_or_none()
        if company is None:
            raise HTTPException(503, 'No verification SMS sender is configured. Please contact the moving team.')
        number_id = str(company.aircall_number_id or '').strip()
        if not number_id and company.phone:
            number_id = find_number_id(company.phone)
            if number_id:
                db.query(Company).filter(
                    Company.id == company.id,
                    Company.phone == company.phone,
                    func.trim(func.coalesce(Company.aircall_number_id, '')) == '',
                ).update({Company.aircall_number_id: number_id}, synchronize_session='fetch')
                db.commit()
        if not number_id:
            raise HTTPException(503, 'The sending company has no Aircall SMS number configured. Please contact the moving team.')
        # Always pass an explicit number so Aircall cannot use its global default.
        result = send_sms(to=lead.phone, text=message, number_id=number_id, sensitive=True)
        if not result.get('ok'):
            raise HTTPException(502, 'Unable to deliver a code. Please try later or contact your moving team.')


@router.post('/api/public-moves/{access_id}/send-code')
def send_code(body: CodeRequest, access: PublicMoveAccess = Depends(public_access), db: Session = Depends(get_db), request: Request = None):
    access = db.query(PublicMoveAccess).filter_by(id=access.id).with_for_update().one()
    lead = db.get(Lead, access.lead_id)
    channel = body.channel
    fingerprint = verification_fingerprint(access, db, request)
    rep = is_rep_request(access, request)
    if rep:
        contacts, _, company = rep_contacts(access, db)
        contact = contacts.get(channel)
        if not contact:
            raise HTTPException(400, 'This rep verification method is unavailable.')
        lead = SimpleNamespace(phone=contact['phone'], email=None, company_id=company.id if company else None)
        channel = 'sms'
    elif channel not in ('sms', 'email'):
        raise HTTPException(400, 'This customer verification method is unavailable.')
    elif body.contact_id:
        extra = next((row for row in lead.contacts if row.id == body.contact_id and row.kind == ('email' if channel == 'email' else 'phone')), None)
        if extra is None:
            raise HTTPException(400, 'This contact method is unavailable')
        lead = SimpleNamespace(phone=extra.value if extra.kind == 'phone' else None, email=extra.value if extra.kind == 'email' else None,
                               company_id=lead.company_id)
    if not (lead.email if channel == 'email' else lead.phone):
        raise HTTPException(400, 'This contact method is unavailable')
    access = verification_state(access, db, request)
    now = NOW()
    if access.otp_sent_at and (now-access.otp_sent_at).total_seconds() < 60: raise HTTPException(429, 'Wait a minute before requesting another code')
    if not access.otp_hour or (now-access.otp_hour).total_seconds() >= 3600:
        access.otp_hour = now; access.otp_sends = 0
    try:
        hourly_limit = int(setting('PUBLIC_MOVE_OTP_HOURLY_LIMIT') or '50')
    except (ValueError, TypeError):
        hourly_limit = 50
    if access.otp_sends >= hourly_limit: raise HTTPException(429, 'Too many codes requested. Please try again in an hour.')
    code = f'{secrets.randbelow(1000000):06d}'
    access.otp_hash = secret_digest(access.id+':'+code); access.otp_expires = now+timedelta(minutes=10)
    access.otp_attempts = 0; access.otp_sent_at = now; access.otp_sends += 1; access.contact_hash = fingerprint
    if channel == 'email':
        # Serialize resends and store only the CRM hash of the emailed code.
        from customer_email_auth import send_email_code
        # Send as the lead's company (or the default company), like the SMS path.
        sender_company = db.get(Company, lead.company_id) if lead.company_id else db.query(Company).filter(
            Company.is_default_company.is_(True)).one_or_none()
        try:
            send_email_code(lead.email, code, access.id, sender_company)
        except Exception:
            access.otp_hash = None
            db.commit()
            raise
        db.commit()
    else:
        db.commit()
        try: deliver_code(lead, channel, code, db)
        except HTTPException: raise
        except Exception as exc: raise HTTPException(502, 'Unable to deliver a code. Please try later or contact your moving team.') from exc
    # The customer asked for a code: their Customer page card row moves on to Code requested (not the rep's code).
    if not rep and customer_page_states.request_code(db, access, channel):
        db.commit()
        customer_page_states.publish_row(db, access.lead_id)
    return {'sent': True, 'expires_in': 600, 'resend_after': 60}


class VerifyCode(BaseModel):
    code: str = Field(pattern=r'^\d{6}$')


@router.post('/api/public-moves/{access_id}/verify')
def verify_code(body: VerifyCode, access: PublicMoveAccess = Depends(public_access), db: Session = Depends(get_db), request: Request = None, response: Response = None):
    page_access = access
    access = db.query(PublicMoveAccess).filter_by(id=access.id).with_for_update().one()
    link_expires_at = access.expires_at
    fingerprint = verification_fingerprint(access, db, request)
    access = verification_state(access, db, request)
    if not access.otp_hash or not access.otp_expires or access.otp_expires < NOW() or access.otp_attempts >= 5 or access.contact_hash != fingerprint:
        raise HTTPException(400, 'Code expired or unavailable. Request a new code.')
    access.otp_attempts += 1
    if not hmac.compare_digest(access.otp_hash, secret_digest(access.id+':'+body.code)):
        db.commit(); raise HTTPException(400, 'Incorrect code. Please check and try again.')
    access.otp_hash = None
    token = secrets.token_urlsafe(32)
    expires_at = min(link_expires_at, NOW()+timedelta(hours=8))
    db.add(PublicMoveSession(token_hash=digest(token), access_id=access.id, expires_at=expires_at, contact_hash=fingerprint))
    # The customer verified: their Customer page card row moves on to Verified (not the rep's own verification).
    rep = is_rep_request(page_access, request)
    verified = not rep and customer_page_states.advance(db, page_access, customer_page_states.VERIFIED)
    db.commit()
    if verified:
        customer_page_states.publish_row(db, page_access.lead_id)
    set_move_page_cookie(response, page_access, token, expires_at, rep)
    return {'session': token, 'expires_in': max(0, int((expires_at - NOW()).total_seconds())),
            'expires_at': expires_at.isoformat() + 'Z', 'move': move_section('move', page_access, db, request)}


def _parse_availability_stamps(value: str) -> list[datetime]:
    return [datetime.fromisoformat(stamp.replace('Z', '+00:00')).replace(tzinfo=None) for stamp in re.findall(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z', value)]


def _meeting_move_date_limit(job: LeadJob | None) -> datetime | None:
    if job is None or not job.move_date:
        return None
    try:
        parsed = datetime.strptime(str(job.move_date), '%Y-%m-%d')
    except ValueError:
        return None
    return parsed.replace(hour=23, minute=59, second=59, microsecond=999999)


def _assert_meeting_before_move_date(job: LeadJob | None, stamps: list[datetime], *, label: str = 'Appointment'):
    limit = _meeting_move_date_limit(job)
    if limit is None or not stamps:
        return
    # If the move date on file is already in the past, allow scheduling
    if limit < datetime.utcnow():
        return
    if max(stamps) > limit:
        raise HTTPException(400, f'{label} must be on or before the pickup date.')


def meeting_dict(row):
    return {'id': row.id, 'status': row.status, 'availability': row.availability or '', 'timezone': row.timezone,
            'scheduled_at': row.scheduled_at.isoformat()+'Z' if row.scheduled_at else None, 'assigned_to': row.assigned_to or '',
            'created_at': row.created_at.isoformat()+'Z' if row.created_at else None}


def _group_box_packing_charges(charges):
    """Combine room-specific box packing lines for customer estimates and PDFs."""
    result = []
    groups = {}
    for charge in charges:
        # A discounted box line has the rep discount's "| <title>: -$X" after it; it combines all the same.
        match = re.fullmatch(r'Movers pack (\d+) of (\d+) boxes; labor and materials included( \| [^|]*: -\$[\d,]+\.\d{2})?', charge['description'])
        if not match:
            result.append(charge)
            continue
        key = charge['name']
        if key not in groups:
            combined = dict(charge)
            groups[key] = (combined, 0, 0)
            result.append(combined)
        else:
            combined = groups[key][0]
            for field in ('total', 'subtotal', 'discount_amount'):
                combined[field] = float(Decimal(str(combined[field])) + Decimal(str(charge[field])))
        combined, packed, available = groups[key]
        packed += int(match[1])
        available += int(match[2])
        groups[key] = (combined, packed, available)
        combined['description'] = f'Movers pack {packed} of {available} boxes; labor and materials included'
        combined['discount_percent'] = round(combined['discount_amount'] / combined['subtotal'] * 100, 2) if combined['subtotal'] else 0
    return result


def _customer_charge_description(name: str, desc: str) -> str:
    if not desc:
        return ''
    original, separator, adjustment = desc.rpartition(' | ')
    if separator and re.search(r': -\$\d', adjustment):
        cleaned = _customer_charge_description(name, original)
        return ' | '.join(part for part in (cleaned, adjustment) if part)
    text_val = desc.strip()
    # Strip internal bulky matching text / local discount notes
    if 'matched from report' in text_val.lower() or 'bulky item' in text_val.lower():
        match_qty = re.search(r'(\d+(?:\.\d+)?)\s*×', text_val)
        if match_qty and float(match_qty.group(1)) > 1:
            return f'Qty: {float(match_qty.group(1)):g}'
        return ''
    # Simplify travel fee formula notes if present
    if 'estimated mileage including' in text_val.lower() or 'allowance' in text_val.lower():
        miles = [float(m) for m in re.findall(r'(\d+(?:\.\d+)?)\s*miles', text_val)]
        hours_rate = re.search(r'(\d+(?:\.\d+)?)\s*(?:rounded\s+)?hours?\s+at\s+(\$\d+(?:\.\d+)?(?:/hour|/hr)?)', text_val)
        if miles and hours_rate:
            total_m = sum(miles)
            return f'{total_m:.2f} total travel miles ({hours_rate.group(1)} travel hours at {hours_rate.group(2)})'
    # Simplify fuel charge description
    if text_val.lower() in {'flat fuel charge per move', 'flat fuel charge'}:
        return 'Standard fuel surcharge'
    return text_val


def _has_inventory_list(state, job_id, db):
    """Whether the move's inventory is a completed report's (only then is it priced): a current report with items in
    the inventory table."""
    from inventory_edits import active_report
    from models import InventoryEditItem
    from request_cache import cached
    if not active_report(state) or not job_id:
        return False
    return cached(db, ('has-inventory', job_id), lambda: db.query(InventoryEditItem.id).filter_by(job_id=job_id).first() is not None)


def _inventory_rows(job_id, db):
    """The inventory table's rows (the list as the customer has it), read once per request: the item questions and
    the estimate number rows by their position in it."""
    from inventory_edits import list_rows
    from request_cache import cached
    return cached(db, ('inventory-rows', job_id), lambda: list_rows(job_id, db)[0])


@router.get('/api/public-moves/{access_id}/details')
def details(access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db), request: Request = None):
    from price_validity import refresh_expired_price
    lead, job = db.get(Lead, access.lead_id), db.get(LeadJob, access.job_id)
    conversation = db.get(LeadLiveSwitch, access.lead_id)
    state = json.loads(conversation.details or '{}') if conversation else {}
    if lead and job and _has_inventory_list(state, job.id, db):
        refresh_expired_price(lead, job, db)
    # lead_id (read only): BoxBot links its customer page conversations in the inbox to this lead.
    return dict(_move_details(access, db, individual_charges=is_rep_request(access, request)), lead_id=access.lead_id)


@router.get('/api/public-moves/{access_id}/summary')
def move_summary(access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    # Opening the page must not acquire pricing locks or calculate an estimate.
    return _move_details(access, db, include_pricing=False)


def _company_for(lead, db):
    return lead.company or db.query(Company).filter(Company.is_default_company.is_(True)).one_or_none()


def _company_details(company):
    """The company as the page and the estimate show it."""
    return {'name': company.name if company else 'Your moving team', 'phone': company.phone or '' if company else '',
            'office_address': company.office_address or '' if company else '',
            'color': company.color if company and company.color else resolve_company_color(company.name if company else None, None),
            'logo': company.logo if company else '', 'dot_number': company.dot_number or '' if company else ''}


def _typed_stops(job, stops):
    typed = json.loads(job.stop_types or '[]')
    return [{'address': s, 'type': typed[i].get('type') if i < len(typed) and typed[i].get('address') == s else None} for i, s in enumerate(stops)]


def _conversation_state(conversation, db):
    """The conversation record's JSON, parsed once per request; unreadable JSON reads as empty."""
    from request_cache import cached
    def parse():
        try:
            return json.loads(conversation.details or '{}')
        except ValueError:
            return {}
    return cached(db, ('conversation-state', conversation.lead_id), parse) if conversation else {}


def _report_status(state):
    """The inventory report as the page shows it, or None when there is no report."""
    if not state.get('last_spark_id'):
        return None
    return {'id': state['last_spark_id'], 'source': state.get('report_source', 'liveswitch'), 'status': state.get('last_spark_status', 'queued'),
            'shareUrl': state.get('last_spark_share_url'), 'cuft': state.get('spark_extracted_cuft'), 'update_error': state.get('notification_error')}


def _load_move(access, db, charges=False, contacts=False):
    """Lead, job, company and conversation (and price lines) in one query; later reads come from the session,
    which keeps them while the caller holds them."""
    from sqlalchemy.orm import contains_eager, joinedload
    query = (db.query(Lead, LeadJob, LeadLiveSwitch).select_from(Lead)
             .join(LeadJob, (LeadJob.id == access.job_id) & (LeadJob.lead_id == Lead.id))
             .outerjoin(LeadLiveSwitch, LeadLiveSwitch.lead_id == Lead.id)
             .outerjoin(Company, Company.id == Lead.company_id)
             .options(contains_eager(Lead.company), *([joinedload(LeadJob.charges)] if charges else []),
                      *([joinedload(Lead.contacts)] if contacts else []))
             .filter(Lead.id == access.lead_id))
    from request_cache import cached
    return cached(db, ('move', access.id, charges, contacts), query.one)


@router.get('/api/public-moves/{access_id}/sections/{section}')
def move_section(section: Literal['move', 'inventory', 'media', 'volume', 'estimate', 'pricing'], access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db), request: Request = None):
    lead, job, conversation = _load_move(access, db, charges=section in ('estimate', 'pricing'), contacts=section == 'move')
    if section == 'move':
        pickup, stops, delivery = _read_job_route(db, job)
        details = _company_details(_company_for(lead, db))
        details.pop('dot_number')  # The move section has never sent it.
        return dict(name=lead.full_name, phone=lead.phone or '', email=lead.email or '', move_date=job.move_date or '',
                    pickup_window_end=job.pickup_window_end.isoformat() if job.pickup_window_end else '', pickup=pickup, delivery=delivery,
                    contacts=[row.to_dict() for row in lead.contacts],
                    stops=_typed_stops(job, stops), company=details['name'], company_details=details,
                    unpicked=unpicked_addresses(lead, job, db),
                    link_sms=customer_link_sms_notice(access), link_email=customer_link_email_notice(access))
    state = _conversation_state(conversation, db)
    if section == 'inventory':
        return dict(report_history=attach_signatures(report_history(state, inventory=report_inventory(job.id, state, db)), signed_estimates(db, access.lead_id, access.job_id)), pricing_required=_has_inventory_list(state, job.id, db))
    if section == 'media':
        meeting = db.query(WalkthroughRequest).filter_by(job_id=job.id).order_by(WalkthroughRequest.created_at.desc()).first()
        files = active_report_files(access, db)
        previous = {row['id'] for row in state.get('report_files', [])}
        return dict(walkthrough=meeting_dict(meeting) if meeting else None,
                    participant_url=state.get('participantJoinUrl', '') if meeting and meeting.status == 'scheduled' else '',
                    google_maps_browser_key=setting('GOOGLE_MAPS_BROWSER_KEY'),
                    editable_files=file_list(files), files=state.get('report_files', file_list(files)), files_changed={f.id for f in files} != previous,
                    new_file_count=sum(f.id not in previous for f in files) if 'report_files' in state else 0)
    if section == 'estimate':
        # The saved price and its lines, read as they are; the pricing section fills in the rest.
        return {'estimate': saved_estimate(access, lead, job, state, db, is_rep_request(access, request))}
    if section == 'volume':
        return {'spark': _report_status(state)}
    # No new price until the customer picks the addresses from Google's suggestions.
    if _has_inventory_list(state, job.id, db) and not unpicked_addresses(lead, job, db):
        from price_validity import refresh_expired_price
        refresh_expired_price(lead, job, db)
    saved = lambda: (job.pricing_match_key, job.minimum_cuft)
    before = saved()
    result = _move_details(access, db, pricing_only=True, individual_charges=is_rep_request(access, request))
    from delivery_fees import browser_fee_routes
    result['mileage_routes'] = browser_fee_routes(lead, job, db)
    # The browser measures a missing distance with this key as soon as this section loads.
    result['google_maps_browser_key'] = setting('GOOGLE_MAPS_BROWSER_KEY')
    # Keep a newly worked-out plan match, so the next load reads it instead of working it out again.
    # Compared by value: an automatic flush before a later query clears SQLAlchemy's change history.
    if saved() != before:
        db.commit()
    return result


def customer_price(job):
    """The customer's price: the total of the lines the customer page shows. SmartMoving's lines are not part of it."""
    shown = [c for c in job.charges or [] if c.source != 'smartmoving']
    if not shown:
        return None
    # Less the rep's discounts on fee tabs.
    return (sum((Decimal(str(c.total_cost or 0)) for c in shown), Decimal(0))
            - sum((Decimal(str(d.amount or 0)) for d in job.section_discounts), Decimal(0)))


def estimate_charges(job, individual_charges=False):
    """The estimate's price lines as the customer page shows them."""
    charges = [
        {
            'id': c.id,
            'name': re.sub(r'^Extra (?=(?:pickup|delivery) stop)', 'Additional ', c.name or ''),
            'description': _customer_charge_description(c.name, c.description or ''),
            'pending': (c.description or '').startswith('Calculation pending: '),
            'total': float(c.total_cost or 0),
            'subtotal': float(c.subtotal or 0),
            'discount_amount': float(c.discount_amount or 0),
            'discount_percent': round(float(c.discount_amount or 0) / float(c.subtotal) * 100, 2) if c.subtotal and c.subtotal > 0 else 0,
        }
        for c in (job.charges or [])
        if c.source != 'smartmoving' and (
            ((c.description or '').startswith('Calculation pending: ')) or (c.total_cost and float(c.total_cost) > 0) or (c.discount_amount and float(c.discount_amount) > 0)
        )
    ]
    # Keep individual charge IDs on rep pages for precise inline adjustments.
    return charges if individual_charges else _group_box_packing_charges(charges)


def _estimate_from(access, lead, job, charges):
    """The saved estimate: our lines and their total. SmartMoving's price and lines are the CRM lead's only."""
    from math import ceil
    price = customer_price(job)
    if price is None or (price <= 0 and not any(c.get('pending') for c in charges)):
        return None
    return {'price': str(price), 'cuft': str(ceil(access.published_cuft or lead.volume or 0)), 'charges': charges}


def saved_estimate(access, lead, job, state, db, individual_charges=False):
    """The estimate as saved, with no pricing work, so the page can show it at once."""
    spark_id = state.get('last_spark_id')
    if not _has_inventory_list(state, job.id, db) or json.loads(job.customer_packing_package or '{}').get('pricing_pending'):
        return None
    if spark_id and (state.get('last_spark_status', 'queued') in ('queued', 'running') or state.get('spark_extracted_id') != spark_id):
        return None
    if state.get('spark_pricing_ready') is False:
        return None
    return _estimate_from(access, lead, job, estimate_charges(job, individual_charges))


def _move_details(access, db, *, refresh_report=True, include_pricing=True, pricing_only=False, individual_charges=False, estimate_only=False):
    # Contacts always: the estimate shows them, and the signed status compares them.
    lead, job, conversation = _load_move(access, db, charges=True, contacts=True)
    pickup, stops, delivery = _read_job_route(db, job)
    meeting = db.query(WalkthroughRequest).filter_by(job_id=job.id).order_by(WalkthroughRequest.created_at.desc()).first() if not pricing_only else None
    files = active_report_files(access, db) if not pricing_only else []

    conv_details = _conversation_state(conversation, db)
    spark_info = _report_status(conv_details)
    # A report still running or not yet imported hides the old estimate until it completes.
    is_spark_pending = bool(spark_info and spark_info.get("status") in ("queued", "running"))
    saved_package = json.loads(job.customer_packing_package or '{}')
    report_import_pending = bool(spark_info and conv_details.get('spark_extracted_id') != spark_info['id'])
    estimate = saved_estimate(access, lead, job, conv_details, db, individual_charges)

    active_company = _company_for(lead, db)
    company_data = _company_details(active_company)

    packing_items = []
    packing_package = None
    shuttle = None
    storage = None
    extra_stops = None
    elevator = None
    long_carry = None
    stairs = None
    pricing_required = _has_inventory_list(conv_details, job.id, db)
    pricing_pending = saved_package.get('pricing_pending', False)
    pricing_error = 'Your changes are saved. An updated estimate is pending because pricing is not available for this route yet.' if pricing_pending else ''
    pricing_error = job.price_refresh_error or pricing_error
    if pricing_pending:
        pricing_error = saved_package.get('pricing_save_error') or pricing_error
    if not pricing_required:
        pricing_error = ''
    if include_pricing and pricing_required and not is_spark_pending and not report_import_pending and (job.company_id or lead.company_id):
        try:
            # Saved answers update the page without rebuilding the saved cards, so the estimate checks them too.
            pricing_options = _customer_pricing_options(lead, job, db)
            if estimate is not None:
                estimate['minimum_cuft'] = pricing_options.get('minimum_cuft')
            packing_package = pricing_options['packing_package']
            packing_items = pricing_options['packing_items']
            shuttle = pricing_options['shuttle']
            storage = pricing_options['storage']
            extra_stops = pricing_options['extra_stops']
            elevator = pricing_options['elevator']
            long_carry = pricing_options['long_carry']
            stairs = pricing_options['stairs']
        except HTTPException as exc:
            if exc.status_code not in (422, 502, 503, 504):
                raise
            pricing_error = pricing_error or 'We could not load pricing options for your address. Your saved details and estimate have not changed. Please retry or contact your moving team.'
    from inventory_questions import questions
    item_questions = questions(active_company, conv_details, db, _inventory_rows(job.id, db)) if spark_info and spark_info.get('status') == 'completed' else []
    from estimate_questions import unanswered_questions
    required_questions = unanswered_questions(dict(extra_stops=extra_stops, elevator=elevator, long_carry=long_carry,
        stairs=stairs, storage=storage, shuttle=shuttle, packing_package=packing_package,
        packing_items=packing_items, item_questions=item_questions),
        package_saved='mode' in saved_package)
    pricing_data = dict(pricing_error=pricing_error, extra_stops=extra_stops, elevator=elevator, long_carry=long_carry, stairs=stairs, storage=storage, shuttle=shuttle, item_questions=item_questions, packing_package=packing_package, packing_items=packing_items, packing_saved=job.customer_packing is not None, unanswered_questions=required_questions, pricing_required=pricing_required, estimate=estimate)
    # Each price line's tab, as the page groups them (and the PDFs group their fee rows).
    from fee_tabs import fee_tabs
    pricing_data['fee_tabs'] = fee_tabs(pricing_data)
    # The rep's discount on each tab, with the amount it takes off (kept with the job's price).
    pricing_data['tab_discounts'] = {d.tab: d.to_dict() for d in job.section_discounts}
    from estimate_signature_history import estimate_signature_status
    from item_selectors import inventory_selectors
    from company_documents import documents_for
    def estimate_data():
        """What the estimate shows: the page's data with the people, route, item services and documents."""
        # None without extras, so copies signed before extras existed still match.
        details = dict(pricing_data, name=lead.full_name, phone=lead.phone or '', email=lead.email or '',
            contacts=[{'kind': row.kind, 'value': row.value} for row in lead.contacts] or None,
            order_number=job_number(lead, job), move_date=job.move_date or '', pickup=pickup, delivery=delivery,
            pickup_window_end=job.pickup_window_end.isoformat() if job.pickup_window_end else None,
            stops=_typed_stops(job, stops),
            company_details=company_data, item_services=inventory_selectors(access, db),
            documents=documents_for(lead, job, db))
        # The list as the customer has it, numbered as the item questions number it.
        return details, _inventory_rows(job.id, db)
    estimate_needs_update = conv_details.get('spark_pricing_ready') is False
    if estimate_only:
        # The estimate PDF shows this same data: what the page shows, as the page builds it.
        details, rows = estimate_data()
        return dict(details, spark=spark_info, customer_notes=job.customer_notes or '', job_id=job.id,
                    discount_titles={key: value.get('title') for key, value in saved_package.get('rep_discounts', {}).items()},
                    estimate_needs_update=estimate_needs_update), rows
    # Built only when a signed copy exists to compare with.
    compared = estimate_signature_status(
        db, access.lead_id, access.job_id, estimate_data, None, inventory_pending=estimate_needs_update)
    # A signed estimate stays signed: only a person removes a signature. Changes made since only add a note for the rep.
    pricing_data['signature_status'] = 'signed' if compared == 'changed' else compared
    pricing_data['signature_changed'] = compared == 'changed'
    if compared == 'changed':
        # Customer Activity: the first time a signed estimate shows as changed, by whoever's page it is (the rep's page
        # shows every price line).
        from customer_activity_log import log_estimate_changed
        log_estimate_changed(db, lead, job, individual_charges)
    pricing_data['estimate_needs_update'] = estimate_needs_update
    pricing_data['signature_requires_resign'] = False
    # Rep pages show every price line (individual_charges), and only they get the work order, once the estimate is signed.
    pricing_data['work_order_available'] = bool(individual_charges and pricing_data['signature_status'] == 'signed')
    pricing_data['bill_of_lading'] = _bill_of_lading_status(access, db, pricing_data['signature_status'] == 'signed')
    pricing_data['discount_choices'] = None if individual_charges else _discount_choices(lead, job, db)
    # Rep pages: the price sheet the job is priced with (an earlier version when the job keeps it), opened in the CRM.
    pricing_data['price_sheet'] = _price_sheet(lead, job, db) if individual_charges else None
    # The CRM payments, as the customer sees them; SmartMoving's are not shown.
    payments = [{'id': row.id, 'amount': float(row.amount or 0), 'paid_at': row.paid_at.isoformat() if row.paid_at else '',
                 'method': row.method or '', 'confirmation_number': row.confirmation_number or ''}
                for row in sorted(lead.payments, key=lambda row: row.sort_order) if row.source == 'crm']
    if pricing_only:
        return dict(pricing_data, payments=payments)
    return {'payments': payments, 'fee_tabs': pricing_data['fee_tabs'], 'tab_discounts': pricing_data['tab_discounts'], 'discount_choices': pricing_data['discount_choices'], 'price_sheet': pricing_data['price_sheet'], 'signature_status': pricing_data['signature_status'], 'work_order_available': pricing_data['work_order_available'], 'estimate_needs_update': pricing_data['estimate_needs_update'], 'signature_requires_resign': pricing_data['signature_requires_resign'], 'signature_changed': pricing_data['signature_changed'], 'pricing_error': pricing_error, 'extra_stops': extra_stops, 'elevator': elevator, 'long_carry': long_carry, 'stairs': stairs, 'storage': storage, 'shuttle': shuttle, 'google_maps_browser_key': setting('GOOGLE_MAPS_BROWSER_KEY'), 'item_questions': item_questions, 'packing_package': packing_package, 'packing_items': packing_items, 'packing_saved': job.customer_packing is not None, 'name': lead.full_name, 'phone': lead.phone or '', 'email': lead.email or '', 'contacts': [row.to_dict() for row in lead.contacts], 'move_date': job.move_date or '', 'pickup_window_end': job.pickup_window_end.isoformat() if job.pickup_window_end else '',
            'pickup': pickup, 'delivery': delivery, 'stops': _typed_stops(job, stops),
            'unanswered_questions': required_questions,
            'pricing_required': pricing_required,
            'company': company_data['name'],
            'company_details': company_data,
            'link_sms': customer_link_sms_notice(access),
            'link_email': customer_link_email_notice(access),
            'estimate': estimate,
            'spark': spark_info,
            'report_history': attach_signatures(report_history(conv_details, inventory=report_inventory(job.id, conv_details, db)), signed_estimates(db, access.lead_id, access.job_id)),
            'editable_files': file_list(files),
            'files_changed': {f.id for f in files} != {row['id'] for row in conv_details.get('report_files', [])},
            'new_file_count': sum(f.id not in {row['id'] for row in conv_details.get('report_files', [])} for f in files) if 'report_files' in conv_details else 0,
            'walkthrough': meeting_dict(meeting) if meeting else None,
            'participant_url': conv_details.get('participantJoinUrl', '') if meeting and meeting.status == 'scheduled' else '',
            'files': conv_details.get('report_files', [{'id': f.id, 'name': f.file_name, 'size': f.file_size} for f in files])}


@with_job_locations
def _price_sheet(lead, job, db):
    """The job's price sheet for the rep page: its name, whether it is an earlier version the job keeps (signed, or
    within its valid days), the CRM page that shows it for this job, and how long the job keeps it: while signed, for
    good; otherwise for its valid days from when the job got it (or from when a signature was removed)."""
    from models import EstimateSignature, PricingPlan
    plan = db.get(PricingPlan, job.pricing_plan_id) if job.pricing_plan_id else None
    if plan is None:
        return None
    signed = db.query(EstimateSignature.id).filter(EstimateSignature.job_id == job.id,
                                                   EstimateSignature.signed_at.isnot(None)).first() is not None
    since = job.pricing_plan_at or job.price_calculated_at
    until = since + timedelta(days=plan.price_valid_days) if since and not signed else None
    from routes.pricing import _match_job_move_type
    _, current = _match_job_move_type(lead, job, db)
    return {'name': plan.name, 'earlier_version': bool(plan.retired_at),
            # The current sheet that fits the job, when it is not the one the job keeps: the rep may switch to it.
            'current': {'name': current.name} if current is not None and current.id != plan.id else None,
            'url': f'/pricing?lead_id={lead.id}&job_id={job.id}',
            'signed': signed, 'valid_days': plan.price_valid_days,
            'valid_until': until.replace(tzinfo=timezone.utc).isoformat() if until else None}


def _customer_pricing_options(lead, job, db):
    """The service cards, built from the plan and the customer's saved answers."""
    from routes.pricing import (customer_packing_options, customer_packing_package,
                                customer_shuttle, customer_storage, customer_elevator,
                                customer_long_carry, customer_stairs, customer_minimum_volume, infer_job_move_type)
    from extra_stops import option as extra_stops_option
    infer_job_move_type(lead, job, db)  # Brings the saved plan match up to date.
    return {
        'minimum_cuft': customer_minimum_volume(lead, job, db),
        'packing_package': customer_packing_package(lead, job, db),
        'packing_items': customer_packing_options(lead, job, db),
        'shuttle': customer_shuttle(lead, job, db),
        'storage': customer_storage(lead, job, db),
        'extra_stops': extra_stops_option(lead, job, db),
        'elevator': customer_elevator(lead, job, db),
        'long_carry': customer_long_carry(lead, job, db),
        'stairs': customer_stairs(lead, job, db),
    }


# The parts of the page's price data each answer changes, and the unanswered-question ids each part owns.
PRICING_PARTS = {'stairs': ('stairs',), 'elevator': ('elevator',), 'long_carry': ('long_carry', 'shuttle'),
                 'shuttle': ('shuttle', 'long_carry'), 'storage': ('storage',), 'extra_stops': ('extra_stops',)}
UNANSWERED_SCOPE = {'stairs': ('stairs_',), 'elevator': ('elevator_',), 'long_carry': ('carry_', 'shuttle'),
                    'shuttle': ('shuttle', 'carry_'), 'storage': ('storage',), 'extra_stops': ('stops_',),
                    'packing_package': ('package', 'protection'), 'packing_items': ('bulky',)}


def _pricing_delta(access, lead, job, db, kind, individual_charges):
    """What one saved answer changed: its part of the price data, the price lines and total, and its unanswered questions."""
    from routes.pricing import (customer_packing_options, customer_packing_package, customer_shuttle, customer_storage,
                                customer_elevator, customer_long_carry, customer_stairs)
    from extra_stops import option as extra_stops_option
    from estimate_questions import unanswered_questions
    builders = {'packing_package': customer_packing_package, 'packing_items': customer_packing_options,
                'shuttle': customer_shuttle, 'storage': customer_storage, 'extra_stops': extra_stops_option,
                'elevator': customer_elevator, 'long_carry': customer_long_carry, 'stairs': customer_stairs}
    parts = PRICING_PARTS.get(kind, ('packing_package', 'packing_items'))
    db.refresh(job)
    db.refresh(access)
    options = {part: builders[part](lead, job, db) for part in parts}
    price = customer_price(job)
    charges = estimate_charges(job, individual_charges)
    from fee_tabs import fee_tabs
    delta = {'saved': True, 'price': str(price) if price is not None else None,
             'charges': charges, 'options': options,
             # The tabs of this answer's lines (the page keeps the rest), and the tabs' discounts now.
             'fee_tabs': fee_tabs(dict(options, estimate={'charges': charges})),
             'tab_discounts': {d.tab: d.to_dict() for d in job.section_discounts},
             'unanswered': unanswered_questions(options, package_saved='mode' in json.loads(job.customer_packing_package or '{}')),
             'unanswered_scope': sorted({prefix for part in parts for prefix in UNANSWERED_SCOPE[part]})}
    return delta


def _item_answer_delta(access, lead, company, db, inventory_changed, individual_charges):
    """What one item answer changed. An answer that changes what ships also changes the list, volume and price."""
    from inventory_questions import questions
    from estimate_questions import unanswered_questions
    conversation = db.get(LeadLiveSwitch, lead.id)
    state = json.loads(conversation.details or '{}') if conversation else {}
    item_questions = questions(company, state, db, _inventory_rows(access.job_id, db))
    delta = {'saved': True, 'item_questions': item_questions, 'options': {},
             'unanswered': unanswered_questions({'item_questions': item_questions}), 'unanswered_scope': ['items']}
    if inventory_changed:
        job = db.get(LeadJob, access.job_id)
        db.refresh(job)
        db.refresh(access)
        price = customer_price(job)
        options = _customer_pricing_options(lead, job, db)
        charges = estimate_charges(job, individual_charges)
        from fee_tabs import fee_tabs
        delta.update(price=str(price) if price is not None else None, charges=charges,
                     options={key: value for key, value in options.items() if key != 'minimum_cuft'},
                     cuft=state.get('spark_extracted_cuft'), fee_tabs=fee_tabs(dict(options, estimate={'charges': charges})),
                     tab_discounts={d.tab: d.to_dict() for d in job.section_discounts})
        package_saved = 'mode' in json.loads(job.customer_packing_package or '{}')
        delta['unanswered'] = unanswered_questions({**options, 'item_questions': item_questions}, package_saved=package_saved)
        delta['unanswered_scope'] = sorted({prefix for scope in UNANSWERED_SCOPE.values() for prefix in scope} | {'items'})
    return delta


def _estimate_document(access, db):
    """The estimate PDF's data: what the page's pricing section shows, built by the same code."""
    data, rows = _move_details(access, db, pricing_only=True, estimate_only=True)
    missing = data.get('unanswered_questions') or []
    if missing or data.get('pricing_error'):
        raise HTTPException(409, {'message': 'Answer all required questions before viewing your estimate PDF.', 'unanswered_questions': missing})
    if not data.get('estimate') or not data.get('spark') or data['spark']['status'] != 'completed':
        raise HTTPException(409, 'Your inventory and estimate must be ready before downloading.')
    if not rows:
        raise HTTPException(409, 'There is no inventory to include in this estimate.')
    # The date it was prepared, in the moving company's time zone (the lead is already loaded; no query).
    company = _company_for(db.get(Lead, access.lead_id), db)
    data['prepared_at'] = datetime.now(ZoneInfo(company.timezone if company else 'America/New_York')).strftime('%B %d, %Y')
    return data, rows


@router.get('/api/public-moves/{access_id}/estimate.pdf')
def download_estimate(access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    from estimate_pdf import build_estimate_pdf
    data, rows = _estimate_document(access, db)
    return Response(build_estimate_pdf(data, rows), media_type='application/pdf', headers={
        'Content-Disposition': 'attachment; filename="moving-estimate.pdf"',
        'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


@router.post('/api/public-moves/{access_id}/reports/{report_id}/select')
def select_customer_report(report_id: str, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    from routes.liveswitch import select_spark_report
    result = select_spark_report(access.lead_id, report_id, db)
    if not result.get('ok'):
        raise HTTPException(422, result.get('detail'))
    return result


class SigningInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    consent: Literal[True]
    strokes: list[list[tuple[float, float]]] = Field(min_length=1, max_length=100)

    @field_validator('strokes')
    @classmethod
    def validate_strokes(cls, strokes):
        import math
        if sum(len(stroke) for stroke in strokes) > 10000:
            raise ValueError('Signature is too large')
        if any(len(stroke) < 2 for stroke in strokes):
            raise ValueError('Draw your signature')
        if any(not math.isfinite(v) or not 0 <= v <= 1 for stroke in strokes for point in stroke for v in point):
            raise ValueError('Invalid signature coordinates')
        if not any(len(set(stroke)) > 1 for stroke in strokes):
            raise ValueError('Draw your signature')
        return strokes


def _signature_record(signature_id, access, db, lock=False):
    from models import EstimateSignature
    query = db.query(EstimateSignature).filter_by(id=signature_id, lead_id=access.lead_id, job_id=access.job_id)
    record = (query.with_for_update() if lock else query).first()
    if record is None:
        raise HTTPException(404, 'Estimate not found')
    return record


@router.get('/api/public-moves/{access_id}/estimate-signatures')
def list_estimate_signatures(access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    return {'items': signed_estimates(db, access.lead_id, access.job_id)}


def _full_move_day(job, db):
    """The job's move day when it is marked Full on the dispatch calendar of the company doing the job (its
    subcontractor, else its company): {'day', 'company'}, else None. The rep page's estimate alerts it."""
    from models import DispatchCalendarDay
    from routes.leads import _parse_booked_move_date
    day = _parse_booked_move_date(job.move_date or '')
    company_id = job.dispatch_company_id or job.company_id
    if not (day and company_id and db.query(DispatchCalendarDay.id).filter(
            DispatchCalendarDay.company_id == company_id, DispatchCalendarDay.day_date == day,
            DispatchCalendarDay.is_full.is_(True)).first()):
        return None
    return {'day': f'{day:%a, %b} {day.day}, {day.year}', 'company': db.get(Company, company_id).name}


class EstimateViewing(BaseModel):
    # The copy the page is showing, when it asks again because the estimate changed or was approved while it was open.
    viewing: str | None = Field(default=None, max_length=36)


@router.post('/api/public-moves/{access_id}/estimate-signatures')
def prepare_estimate_signature(access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db), body: EstimateViewing | None = None,
                               request: Request = None):
    """The unsigned estimate to show; on the rep page, with its move day when that is marked Full on the dispatch
    calendar (full_day), for the estimate's alert."""
    job = db.get(LeadJob, access.job_id)
    full_day = _full_move_day(job, db) if is_rep_request(access, request) else None
    return {**_prepared_estimate(access, db, body, job), **({'full_day': full_day} if full_day else {})}


def _prepared_estimate(access, db, body, job):
    from fastapi.encoders import jsonable_encoder
    from models import EstimateSignature
    from estimate_pdf import build_estimate_pdf
    if job.estimate_approved_id:
        # The copy the rep approved, exactly as saved: nothing is built. same: the copy the page shows says the same, so
        # the page keeps it on screen and signs the approved one.
        same = False
        if body and body.viewing and body.viewing != job.estimate_approved_id:
            from estimate_signature_history import estimate_state
            shown, approved = db.get(EstimateSignature, body.viewing), db.get(EstimateSignature, job.estimate_approved_id)
            if shown and approved and shown.job_id == job.id and not shown.signed_at:
                states = [json.loads(row.snapshot) for row in (shown, approved)]
                same = estimate_state(states[0]['data'], states[0]['rows']) == estimate_state(states[1]['data'], states[1]['rows'])
        return {'id': job.estimate_approved_id, 'signed': False, 'approved': True, 'same': same}
    # A new, unsigned estimate from what is saved, as the page shows it: nothing is recalculated or compared.
    # A signed estimate is opened from its saved copy instead (estimate-signatures/{id}/pdf).
    data, rows = _estimate_document(access, db)
    pending = [c.get('name') or 'Unnamed charge' for c in data['estimate'].get('charges', []) if c.get('pending')]
    if pending:
        raise HTTPException(409, 'These charges still need calculation: ' + ', '.join(pending) + '.')
    # The page asks again after a change elsewhere: the copy it shows is kept when it still says the same.
    if body and body.viewing:
        from estimate_signature_history import estimate_state
        shown = db.get(EstimateSignature, body.viewing)
        if shown and shown.job_id == job.id and not shown.signed_at:
            saved = json.loads(shown.snapshot)
            if estimate_state(saved['data'], saved['rows']) == estimate_state(data, rows):
                return {'id': shown.id, 'signed': False, 'approved': False, 'same': True}
    record_id = str(uuid4())  # Returned as is: reading it from the row after the commit would load the row again.
    db.add(EstimateSignature(id=record_id, lead_id=access.lead_id, job_id=access.job_id,
        report_id=(data.get('spark') or {}).get('id'),
        snapshot=json.dumps(jsonable_encoder({'data': data, 'rows': rows})), pdf=build_estimate_pdf(data, rows)))
    db.commit()
    return {'id': record_id, 'signed': False, 'approved': False}


@router.post('/api/public-moves/{access_id}/estimate-signatures/{signature_id}/approve')
def approve_estimate(signature_id: str, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db), request: Request = None):
    """A rep approves this saved estimate copy for signing. The customer then opens and signs exactly this copy;
    any saved change to the estimate clears the approval."""
    if not is_rep_request(access, request):
        raise HTTPException(403, 'Only your moving team can approve an estimate.')
    from estimate_signature_history import estimate_state
    record = _signature_record(signature_id, access, db)
    if record.signed_at:
        raise HTTPException(409, 'This estimate is already signed.')
    _refuse_a_second_signature(record, access, db)
    snapshot = json.loads(record.snapshot)
    current_data, current_rows = _estimate_document(access, db)
    if estimate_state(current_data, current_rows) != estimate_state(snapshot['data'], snapshot['rows']):
        raise HTTPException(409, 'The estimate changed while you were reviewing it. Close this viewer and open the current estimate to approve it.')
    job = db.get(LeadJob, access.job_id)
    job.estimate_approved_id, job.estimate_approved_at = record.id, datetime.utcnow()
    db.commit()
    return {'approved': True}


@router.get('/api/public-moves/{access_id}/estimate-signatures/{signature_id}/pdf')
def signature_pdf(signature_id: str, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    record = _signature_record(signature_id, access, db)
    return Response(record.pdf, media_type='application/pdf', headers={
        'Content-Disposition': 'inline; filename="estimate-' + record.id + '.pdf"',
        'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


def _refuse_a_second_signature(record, access, db):
    """A job has one signed estimate at a time: another copy is approved or signed only after Re-sign removes it (a
    page that missed the signing still shows the estimate unsigned)."""
    if db.query(EstimateSignature.id).filter(
            EstimateSignature.lead_id == access.lead_id, EstimateSignature.job_id == access.job_id,
            EstimateSignature.signed_at.isnot(None), EstimateSignature.id != record.id).first():
        raise HTTPException(409, 'This estimate is already signed. Use Re-sign to change it.')


@router.post('/api/public-moves/{access_id}/estimate-signatures/{signature_id}/sign')
def sign_estimate(signature_id: str, body: SigningInput, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db), request: Request = None):
    from estimate_pdf import build_estimate_pdf
    record = _signature_record(signature_id, access, db, lock=True)
    if record.signed_at:
        return {'id': record.id, 'signed_at': record.signed_at.isoformat() + 'Z'}
    _refuse_a_second_signature(record, access, db)
    name = body.name.strip()
    if not name:
        raise HTTPException(422, 'Enter your full name')
    snapshot = json.loads(record.snapshot)
    from estimate_signature_history import estimate_state
    current_data, current_rows = _estimate_document(access, db)
    if current_data.get('estimate_needs_update') or estimate_state(current_data, current_rows) != estimate_state(snapshot['data'], snapshot['rows']):
        raise HTTPException(409, 'The estimate changed while you were reviewing it. Close this viewer and open the current estimate to review and sign.')
    if db.get(LeadJob, access.job_id).estimate_approved_id != record.id:
        raise HTTPException(409, 'Your moving team needs to approve this estimate before you can sign it.')
    signed_at = datetime.utcnow()
    signature = {'name': name, 'signed_at': signed_at.isoformat() + 'Z', 'strokes': body.strokes, 'estimate_id': record.id}
    snapshot['data']['signature'] = signature
    record.pdf = build_estimate_pdf(snapshot['data'], snapshot['rows'])
    record.signer_name, record.signed_at = name, signed_at
    record.signature = json.dumps(signature)
    from smartmoving_prices import detach_from_smartmoving, drop_smartmoving_prices
    drop_smartmoving_prices(db, db.get(LeadJob, access.job_id))
    detach_from_smartmoving(db, db.get(Lead, access.lead_id))
    from customer_activity_log import ESTIMATE_SIGNED, publish as publish_activity, record as log_activity
    activity_id = log_activity(db, access.lead_id, access.job_id, ESTIMATE_SIGNED, name, is_rep_request(access, request))
    db.commit()
    publish_activity(db, access.lead_id, activity_id)
    _archive_signed_pdf(db, 'estimate', record)
    # The page shows the estimate signed from this answer, without loading its pricing again.
    work_order = is_rep_request(access, request)
    return {'id': record.id, 'name': name, 'signed_at': signed_at.isoformat() + 'Z', 'report_id': record.report_id,
            'work_order_available': work_order, 'bill_of_lading': _bill_of_lading_status(access, db, True)}


@router.get('/api/public-moves/{access_id}/work-order.pdf')
def work_order_pdf(access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db), request: Request = None):
    if not is_rep_request(access, request):
        raise HTTPException(403, 'The work order is available to your moving team only.')
    pdf, file_name = work_order_document(access, db)
    return Response(pdf, media_type='application/pdf', headers={
        'Content-Disposition': 'inline; filename="' + file_name + '"',
        'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


def work_order_document(access, db):
    """For reps: the signed estimate as signed, with the job's notes and the CRM payments, as they are now, after the
    signature. (pdf, file name)."""
    from estimate_pdf import build_estimate_pdf
    record = db.query(EstimateSignature).filter(
        EstimateSignature.lead_id == access.lead_id, EstimateSignature.job_id == access.job_id,
        EstimateSignature.signed_at.isnot(None)).order_by(EstimateSignature.signed_at.desc()).first()
    payments = db.query(LeadPayment).filter(LeadPayment.lead_id == access.lead_id, LeadPayment.source == 'crm').order_by(LeadPayment.sort_order).all()
    if not record:
        raise HTTPException(409, 'The work order is ready once the estimate is signed.')
    job = db.get(LeadJob, access.job_id)
    snapshot = json.loads(record.snapshot)
    data = dict(snapshot['data'], signature=json.loads(record.signature))
    from company_documents import documents_for
    pdf = build_estimate_pdf(data, snapshot['rows'], work_order={
        'payments': [payment.to_dict() for payment in payments],
        'internal_notes': job.notes, 'foreman_notes': job.foreman_notes,
        'documents': documents_for(db.get(Lead, access.lead_id), job, db, 'work_order')})
    return pdf, 'work-order-' + record.id + '.pdf'


@router.get('/api/public-moves/{access_id}/invoice.pdf')
def invoice_pdf(access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    pdf, file_name = invoice_document(access, db)
    return Response(pdf, media_type='application/pdf', headers={
        'Content-Disposition': 'inline; filename="' + file_name + '"',
        'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


def invoice_document(access, db):
    """One invoice for the job: the signed estimate's prices as signed (changes since are not on it), or the live
    prices while nothing is signed; each CRM payment with its confirmation number, and the balance due. (pdf, file
    name)."""
    from invoice_pdf import build_invoice_pdf
    lead, job = db.get(Lead, access.lead_id), db.get(LeadJob, access.job_id)
    signed = db.query(EstimateSignature).filter(
        EstimateSignature.lead_id == access.lead_id, EstimateSignature.job_id == access.job_id,
        EstimateSignature.signed_at.isnot(None)).order_by(EstimateSignature.signed_at.desc()).first()
    data = json.loads(signed.snapshot)['data'] if signed else _estimate_document(access, db)[0]
    if not data.get('estimate'):
        raise HTTPException(409, 'The invoice is ready once the estimate has a price.')
    payments = db.query(LeadPayment).filter(LeadPayment.lead_id == access.lead_id, LeadPayment.source == 'crm').order_by(LeadPayment.sort_order).all()
    zone = _company_for(lead, db)
    today = datetime.now(ZoneInfo(zone.timezone if zone else 'America/New_York')).date()
    return build_invoice_pdf(data, payments, job_number(lead, job), today), 'invoice-' + job_number(lead, job) + '.pdf'


def _bill_of_lading(access, db):
    """The Bill of Lading for the move's signed estimate: (that signed copy, its company, the form's values, the back's
    documents, their fingerprint, its number of signature spots, the PDF with given signatures), or None when the estimate
    is not signed or the company has no Bill of Lading turned on. It is the company's uploaded form when that is turned on
    (bol_form_fill), else the built one; a Bill of Lading already being signed stays the one it was signed on."""
    import hashlib
    from bill_of_lading_pdf import SIGN_SPOTS, build_bill_of_lading_pdf
    from bol_form_fill import FINGERPRINT_PREFIX, form_for
    from company_documents import documents_for, fill_move_fields
    from estimate_pdf import money, _is_service
    from models import BillOfLadingSignature
    signed = db.query(EstimateSignature).filter(
        EstimateSignature.lead_id == access.lead_id, EstimateSignature.job_id == access.job_id,
        EstimateSignature.signed_at.isnot(None)).order_by(EstimateSignature.signed_at.desc()).first()
    if not signed:
        return None
    lead, job = db.get(Lead, access.lead_id), db.get(LeadJob, access.job_id)
    form = form_for(lead, job, db)
    latest = db.query(BillOfLadingSignature.content_hash).filter(
        BillOfLadingSignature.estimate_signature_id == signed.id, BillOfLadingSignature.signed_at >= signed.signed_at).order_by(
        BillOfLadingSignature.signed_at.desc()).first()
    if latest is not None:
        # Signed on the built one: it stays the built one. Signed on the form: the form, while the company has it.
        if not latest[0].startswith(FINGERPRINT_PREFIX):
            form = None
        elif form is None:
            from models import BillOfLadingForm
            form = db.query(BillOfLadingForm).filter_by(company_id=job.company_id or lead.company_id).first()
    documents = documents_for(lead, job, db, 'bill_of_lading')
    if not documents and form is None:
        return None
    # The move's details as the customer signed them on the estimate.
    data = json.loads(signed.snapshot)['data']
    estimate = data.get('estimate') or {}
    charges = estimate.get('charges') or []
    # The minimums the customer signed for: the estimate's volume (rounded up, as the estimate shows it), never below
    # the minimum billable volume the estimate states; and the transportation package's three lines after their
    # discount (the estimate's Subtotal), without the other fees.
    from math import ceil
    from rep_discounts import PACKAGE_LINES
    volume = max(ceil(float(estimate.get('cuft') or 0)),
                 ceil(float((data.get('packing_package') or {}).get('minimum_cubic_feet') or 0)))
    package = [charge for charge in charges if charge.get('name') in PACKAGE_LINES]
    values = {
        'customer_name': data.get('name'), 'customer_phone': data.get('phone'), 'customer_email': data.get('email'),
        'pickup_address': data.get('pickup'), 'delivery_address': data.get('delivery'),
        'stops': '; '.join(stop.get('address', '') for stop in data.get('stops') or []),
        'pickup_date': data.get('move_date'), 'first_available_delivery_date': (data.get('storage') or {}).get('available_date'),
        'order_number': job_number(lead, job),
        'total_estimate': money(estimate.get('price')), 'minimum_cuft': f"{volume} cu ft" if volume else '',
        'minimum_charge': money(sum(Decimal(str(charge.get('total') or 0)) for charge in package)) if package else '',
        'services_ordered': ', '.join(charge['name'] for charge in charges if _is_service(charge) and charge.get('total')),
        'mc_number': (_company_for(lead, db).mc_number if _company_for(lead, db) else '') or '',
    }
    company = data.get('company_details') or {}
    if form is not None:
        from bol_form_fill import fill_form_pdf, fingerprint as form_fingerprint, form_fields, form_values, signature_numbers
        fields, shown = form_fields(db, form), form_values(company, values)
        return (signed, company, shown, [], form_fingerprint(form, fields, shown), len(signature_numbers(fields)),
                lambda signatures=None: fill_form_pdf(form, fields, shown, signatures))
    filled = [dict(document, body_html=fill_move_fields(document['body_html'], values)) for document in documents]
    fingerprint = hashlib.sha256(json.dumps([company, values, [[d['title'], d['body_html']] for d in filled]], sort_keys=True,
                                            default=str).encode()).hexdigest()
    return (signed, company, values, filled, fingerprint, SIGN_SPOTS,
            lambda signatures=None: build_bill_of_lading_pdf(company, values, filled, signatures))


def _bill_of_lading_status(access, db, estimate_signed):
    """None when the company has no Bill of Lading turned on for this move; otherwise whether it is signed for the
    current signed estimate (never, while the estimate itself is not signed)."""
    from bol_form_fill import form_for
    from company_documents import documents_for
    lead, job = db.get(Lead, access.lead_id), db.get(LeadJob, access.job_id)
    if not documents_for(lead, job, db, 'bill_of_lading') and form_for(lead, job, db) is None:
        return None
    if not estimate_signed:
        return {'signed': False}
    found = _bill_of_lading(access, db)
    return {'signed': bool(found) and len(_signed_spots(found[0], found[4], db, found[5])) == found[5]}


def _signed_spots(estimate, fingerprint, db, spot_count=None):
    """The Bill of Lading's signed spots, {spot: its signature row}: of the version signed in full, or else of the
    version shown now (fingerprint); spots signed on an earlier version are signed again. Only signatures since the
    estimate's current signing count: removing the estimate's signature cancels the Bill of Lading's, even when the
    same estimate is signed again. spot_count: the Bill of Lading's spots (the built one's when not given)."""
    from bill_of_lading_pdf import SIGN_SPOTS
    from models import BillOfLadingSignature
    spot_count = SIGN_SPOTS if spot_count is None else spot_count
    versions = {}
    for row in db.query(BillOfLadingSignature).filter(BillOfLadingSignature.estimate_signature_id == estimate.id,
            BillOfLadingSignature.signed_at >= estimate.signed_at).order_by(BillOfLadingSignature.signed_at):
        versions.setdefault(row.content_hash, {})[row.spot] = row
    return next((spots for spots in versions.values() if len(spots) == spot_count), versions.get(fingerprint, {}))


@router.get('/api/public-moves/{access_id}/bill-of-lading.pdf')
def bill_of_lading_pdf(access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    """The Bill of Lading for the current signed estimate, with the spots signed so far (X-Signed once all are), ready to
    sign its other spots (its fingerprint in X-Revision)."""
    found = _bill_of_lading(access, db)
    if not found:
        raise HTTPException(409, 'The Bill of Lading is ready once the estimate is signed.')
    estimate, company, values, documents, fingerprint, spot_count, build = found
    spots = _signed_spots(estimate, fingerprint, db, spot_count)
    headers = {'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff', 'X-Revision': fingerprint,
               'Access-Control-Expose-Headers': 'X-Revision, X-Signed', 'X-Signed': '1' if len(spots) == spot_count else '0'}
    # The latest signing's PDF carries every spot signed so far.
    pdf = max(spots.values(), key=lambda row: row.signed_at).pdf if spots else build()
    return Response(pdf, media_type='application/pdf', headers={**headers, 'Content-Disposition': 'inline; filename="bill-of-lading.pdf"'})


@router.post('/api/public-moves/{access_id}/bill-of-lading/{spot}/{revision}/sign')
def sign_bill_of_lading(spot: int, revision: str, body: SigningInput, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db), request: Request = None):
    """Signs one of the Bill of Lading's signature spots."""
    from models import BillOfLadingSignature
    name = body.name.strip()
    if not name:
        raise HTTPException(422, 'Enter your full name')
    found = _bill_of_lading(access, db)
    if not found:
        raise HTTPException(409, 'The Bill of Lading is ready once the estimate is signed.')
    estimate, company, values, documents, fingerprint, spot_count, build = found
    if not 0 <= spot < spot_count:
        raise HTTPException(404, 'No such signature spot on the Bill of Lading.')
    if revision != fingerprint:
        raise HTTPException(409, 'The Bill of Lading changed while you were reviewing it. Close it and open it again to sign.')
    spots = _signed_spots(estimate, fingerprint, db, spot_count)
    if spot in spots or len(spots) == spot_count:
        existing = spots.get(spot) or max(spots.values(), key=lambda row: row.signed_at)
        return {'id': existing.id, 'name': existing.signer_name, 'signed_at': existing.signed_at.isoformat() + 'Z'}
    signed_at = datetime.utcnow()
    # The date on the form's signature lines, by the company's clock.
    zone = _company_for(db.get(Lead, access.lead_id), db)
    date = datetime.now(ZoneInfo(zone.timezone if zone else 'America/New_York')).strftime('%m/%d/%Y')
    signature = {'name': name, 'signed_at': signed_at.isoformat() + 'Z', 'date': date, 'strokes': body.strokes}
    signatures = {**{number: json.loads(row.signature) for number, row in spots.items()}, spot: signature}
    record = BillOfLadingSignature(lead_id=access.lead_id, job_id=access.job_id, estimate_signature_id=estimate.id,
        content_hash=fingerprint, spot=spot, signer_name=name, signature=json.dumps(signature), signed_at=signed_at,
        pdf=build(signatures))
    db.add(record)
    from customer_activity_log import BILL_OF_LADING_SIGNED, publish as publish_activity, record as log_activity
    activity_id = log_activity(db, access.lead_id, access.job_id, BILL_OF_LADING_SIGNED, name, is_rep_request(access, request), spot=spot + 1)
    db.commit()
    publish_activity(db, access.lead_id, activity_id)
    _archive_signed_pdf(db, 'bill_of_lading', record, spot + 1)
    # estimate_id and spot: the page adds this signature under its estimate in the report history.
    return {'id': record.id, 'name': name, 'signed_at': signature['signed_at'], 'spot': spot + 1, 'estimate_id': estimate.id}


@router.get('/api/public-moves/{access_id}/bill-of-lading-signatures/{signature_id}/pdf')
def bill_of_lading_signature_pdf(signature_id: str, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    """The Bill of Lading as it was when this spot was signed, from the report history."""
    from models import BillOfLadingSignature
    record = db.query(BillOfLadingSignature).filter_by(id=signature_id, lead_id=access.lead_id, job_id=access.job_id).first()
    if record is None:
        raise HTTPException(404, 'Signed Bill of Lading not found')
    return Response(record.pdf, media_type='application/pdf', headers={
        'Content-Disposition': 'inline; filename="bill-of-lading-' + record.id + '.pdf"',
        'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


def _archive_signed_pdf(db, kind, record, spot=None):
    """Copies a just-signed PDF to the archive. A failure does not undo the signing: the signed PDF is still saved on its
    signature, and removing an estimate signature copies it first."""
    from signed_pdf_archive import archive
    try:
        archive(db, kind, record, spot)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception('Could not archive signed %s %s', kind, record.id)


@router.post('/api/public-moves/{access_id}/estimate-signatures/{signature_id}/resign')
def clear_estimate_signature(signature_id: str, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db), request: Request = None,
                             without_copy: bool = Query(False)):
    from estimate_pdf import build_estimate_pdf
    from estimate_signature_history import estimate_signature_status
    record = _signature_record(signature_id, access, db, lock=True)
    # The signed PDF is copied to the archive before its signature comes off. When no copy can be saved, the person is
    # told and removes it only after confirming (without_copy).
    if record.signed_at:
        from signed_pdf_archive import archive
        try:
            archive(db, 'estimate', record)
        except Exception:
            logger.exception('Could not archive signed estimate %s before removing its signature', record.id)
            if not without_copy:
                raise HTTPException(409, {'code': 'no_copy', 'message': 'A copy of the signed estimate could not be saved. If you remove the signature, the signed PDF will not be kept. Remove it anyway?'})
    snapshot = json.loads(record.snapshot)
    snapshot['data'].pop('signature', None)
    pdf = build_estimate_pdf(snapshot['data'], snapshot['rows'])
    record.snapshot = json.dumps(snapshot)
    record.pdf = pdf
    record.signer_name = record.signed_at = record.signature = None
    # The price sheet the job kept while signed stays its sheet for the sheet's valid days from now, so the customer
    # can change the move and sign again on the same sheet (pricing_books.job_keeps_book counts from this).
    db.get(LeadJob, record.job_id).pricing_plan_at = datetime.utcnow()
    # Who removed it: the customer, or the rep the lead is assigned to.
    from customer_activity_log import ESTIMATE_SIGNATURE_REMOVED, publish as publish_activity, record as log_activity
    by_rep = is_rep_request(access, request)
    lead = db.get(Lead, access.lead_id)
    rep = db.get(User, lead.assigned_to) if by_rep and lead.assigned_to else None
    activity_id = log_activity(db, access.lead_id, access.job_id, ESTIMATE_SIGNATURE_REMOVED,
                               (rep.name if rep else '') if by_rep else lead.full_name, by_rep)
    db.commit()
    publish_activity(db, access.lead_id, activity_id)
    # The page updates from this answer: the signature it removed and the estimate's status now. The current
    # estimate is built only when another signed copy is left to compare with.
    status = estimate_signature_status(db, access.lead_id, access.job_id,
                                       lambda: _move_details(access, db, pricing_only=True, estimate_only=True), None)
    # Another signature still on the job stays signed: only a person removes a signature.
    status = 'signed' if status == 'changed' else status
    work_order = status == 'signed' and is_rep_request(access, request)
    # Rep pages show how long the job now keeps its price sheet.
    return {'removed_id': record.id, 'signature_status': status, 'work_order_available': work_order,
            'bill_of_lading': _bill_of_lading_status(access, db, status == 'signed'),
            'price_sheet': _price_sheet(lead, db.get(LeadJob, access.job_id), db) if by_rep else None}


@router.get('/api/public-moves/{access_id}/inventory-catalog/search')
def search_customer_inventory_catalog(q: str = Query(default='', max_length=200), ids: list[str] = Query(default=[], max_length=200),
                                      access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    from manual_inventory import search_inventory_catalog
    return search_inventory_catalog(db, access, q, ids)


class InventoryPdfInput(ManualInventoryInput):
    box_total: int | None = Field(default=None, ge=0, strict=True)


@router.post('/api/public-moves/{access_id}/inventory.pdf')
def download_inventory(body: InventoryPdfInput, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    from manual_inventory import build_inventory
    from inventory_pdf import build_inventory_pdf, inventory_photos
    from item_selectors import inventory_selectors
    rooms, _, cuft, weight = build_inventory(body, db, allow_empty=True)
    lead = db.get(Lead, access.lead_id)
    job = db.get(LeadJob, access.job_id) if access.job_id else None
    company_id = (job.company_id if job else None) or lead.company_id
    company = db.get(Company, company_id) if company_id else db.query(Company).filter(Company.is_default_company.is_(True)).one_or_none()
    company_details = {key: getattr(company, key, None) for key in ('name', 'logo', 'office_address', 'phone', 'dot_number', 'color')}
    client_details = {'name': lead.full_name, 'phone': lead.phone, 'email': lead.email}
    conversation = db.get(LeadLiveSwitch, access.lead_id)
    details = json.loads(conversation.details or '{}') if conversation else {}
    try:
        photos = inventory_photos(rooms, details)
    except Exception as exc:
        raise HTTPException(502, 'Could not load inventory pictures. Please try downloading again.') from exc
    client_name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', '', lead.full_name or '').strip().rstrip('.')
    company_name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', '', company_details.get('name') or '').strip().rstrip('.')
    filename = ' - '.join(part for part in [company_name, 'Inventory', client_name] if part) + '.pdf'
    liveswitch_used = bool(details.get('last_spark_id') and details.get('last_spark_status') == 'completed'
                           and details.get('report_source', 'liveswitch') in ('liveswitch', 'combined'))
    return Response(build_inventory_pdf(rooms, cuft, weight, photos, company=company_details, client=client_details,
                                       box_total=getattr(body, 'box_total', None), liveswitch_used=liveswitch_used,
                                       item_services=inventory_selectors(access, db)), media_type='application/pdf', headers={
        'Content-Disposition': f"attachment; filename=\"Inventory.pdf\"; filename*=UTF-8''{quote(filename, safe='')}",
        'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


@router.get('/api/public-moves/{access_id}/inventory/editor')
def get_inventory_editor(access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    return load_inventory_editor(access, db)


@router.patch('/api/public-moves/{access_id}/inventory/actions')
def patch_customer_inventory_actions(body: InventoryEdits, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    return save_inventory_edits(body, access, db)


def stored_selection(selection):
    """The packing choice as saved: box counts live only on the inventory rows."""
    return {key: value for key, value in selection.items() if key != 'box_quantities'}


class BrowserFeeDistance(BaseModel):
    # area: the company office to the pickup, for the out-of-area fee.
    kind: Literal['origin', 'delivery', 'area']
    revision: str = Field(min_length=64, max_length=64)
    meters: int = Field(ge=0, le=20000000, strict=True)


class BrowserFeeDistances(BaseModel):
    routes: list[BrowserFeeDistance] = Field(max_length=3)


@router.get('/api/public-moves/{access_id}/mileage')
def mileage_routes(access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    from delivery_fees import browser_fee_routes
    lead, job = db.get(Lead, access.lead_id), db.get(LeadJob, access.job_id)
    return {'routes': browser_fee_routes(lead, job, db)}


@router.post('/api/public-moves/{access_id}/mileage')
def save_mileage(body: BrowserFeeDistances, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    from delivery_fees import browser_fee_routes
    from routes.pricing import sync_origin_fee, sync_delivery_fee, sync_out_of_area_fee
    job = db.query(LeadJob).filter_by(id=access.job_id, lead_id=access.lead_id).with_for_update().one()
    lead = db.get(Lead, access.lead_id)
    current = {row['kind']: row for row in browser_fee_routes(lead, job, db)}
    selection = json.loads(job.customer_packing_package or '{}')
    for row in body.routes:
        if row.kind not in current or current[row.kind]['revision'] != row.revision:
            raise HTTPException(409, 'The mileage route changed. Retry with the current addresses.')
        if row.kind == 'area':
            # Kept on the job's own columns.
            job.out_of_area_meters, job.out_of_area_revision = row.meters, row.revision
        else:
            selection[row.kind + '_route'] = {'revision': row.revision, 'meters': row.meters}
    if any(row.kind != 'area' for row in body.routes):
        job.customer_packing_package = json.dumps(selection)
    syncs = {'origin': sync_origin_fee, 'delivery': sync_delivery_fee, 'area': sync_out_of_area_fee}
    for kind in {row.kind for row in body.routes}:
        syncs[kind](lead, job, db)
    db.commit()
    return {'saved': True}


def _save_package_discount(lead, job, db, title, kind, value, remove, source=None):
    """A discount on the transportation subtotal, saved on each of its lines: the same percent on each, a reduced cu-ft
    rate on the transportation line, or the amount split by their prices before discounts, the last line taking the
    rounding. source 'customer' marks one the customer picked; a rep's has none. Commits, and refreshes job."""
    from math import ceil
    from rep_discounts import cents, package_lines
    from routes.leads import _refresh_lead_estimated_total
    lines = package_lines(job.charges)
    if not lines:
        raise HTTPException(404, 'This estimate has no transportation lines to discount.')
    selection = json.loads(job.customer_packing_package or '{}')
    settings = selection.setdefault('rep_discounts', {})
    # Each line's price before any discount is its subtotal.
    prices = [cents(row.subtotal) for row in lines]
    subtotal = sum(prices, Decimal(0))
    title = title.strip() or 'Discount'
    marked = {'source': source} if source else {}
    if remove:
        for row in lines:
            settings.pop(row.id, None)
    elif kind == 'rate':
        # A reduced cu-ft rate changes the transportation line only; the other lines keep their price.
        transport = next((row for row in lines if row.name == 'Transportation charge'), None)
        if transport is None:
            raise HTTPException(422, 'Cu-ft rate discounts apply to transportation only.')
        for row in lines:
            settings.pop(row.id, None)
        settings[transport.id] = {'title': title, 'type': 'rate', 'value': str(value), 'volume': ceil(lead.volume or 0), **marked}
    elif kind == 'percent':
        for row in lines:
            settings[row.id] = {'title': title, 'type': 'percent', 'value': str(value), 'volume': ceil(lead.volume or 0), **marked}
    else:
        amount = min(subtotal, max(Decimal(0), subtotal - value if kind == 'total' else value))
        left = amount
        for index, (row, price) in enumerate(zip(lines, prices)):
            share = left if index == len(lines) - 1 else (amount * price / subtotal).quantize(Decimal('.01')) if subtotal else Decimal(0)
            left -= share
            settings[row.id] = {'title': title, 'type': 'amount', 'value': str(share), 'volume': ceil(lead.volume or 0), **marked}
    job.customer_packing_package = json.dumps(selection)
    _refresh_lead_estimated_total(lead.id, db)
    db.commit()
    db.refresh(job)


DISCOUNT_CATEGORIES = ('discount_amount', 'discount_percent', 'discount_rate')


def _discount_choices(lead, job, db):
    """What the customer can pick for the transportation subtotal: the price sheet's named discounts (each with its kind,
    amount, percent or cu-ft rate, and value), and the one they picked. None when there is nothing to pick, or when a rep
    set the subtotal's discount (the rep's stays)."""
    from rep_discounts import package_lines
    from routes.pricing import infer_job_move_type
    _, plan = infer_job_move_type(lead, job, db)
    options = [{'title': rule.title, 'type': rule.category[9:], 'value': float(rule.description or 0)}
               for rule in (plan.rules if plan else []) if rule.category in DISCOUNT_CATEGORIES and rule.title]
    lines = package_lines(job.charges)
    if not options or not lines:
        return None
    settings = json.loads(job.customer_packing_package or '{}').get('rep_discounts', {})
    picked = [settings[row.id] for row in lines if row.id in settings]
    if any(rule.get('source') != 'customer' for rule in picked):
        return None
    return {'options': options, 'selected': picked[0]['title'] if picked else None}


class CustomerDiscountInput(BaseModel):
    # One of the price sheet's discount names, or None for no discount.
    title: str | None = Field(default=None, max_length=120)


@router.post('/api/public-moves/{access_id}/customer-discount')
def save_customer_discount(body: CustomerDiscountInput, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    """The customer's pick among the price sheet's named discounts, for the transportation subtotal. Only the sheet's
    discounts, at the sheet's value; never over a discount a rep set."""
    from routes.pricing import infer_job_move_type
    lead = db.get(Lead, access.lead_id)
    job = db.query(LeadJob).filter_by(id=access.job_id, lead_id=access.lead_id).with_for_update().first()
    if not lead or not job:
        raise HTTPException(404, 'Move not found.')
    if _discount_choices(lead, job, db) is None:
        raise HTTPException(409, 'A discount cannot be chosen for this estimate.')
    if body.title is None:
        _save_package_discount(lead, job, db, 'Discount', 'amount', Decimal(0), True, 'customer')
    else:
        _, plan = infer_job_move_type(lead, job, db)
        rule = next((rule for rule in plan.rules if rule.category in DISCOUNT_CATEGORIES and rule.title == body.title), None)
        if rule is None:
            raise HTTPException(422, 'Choose one of the listed discounts.')
        _save_package_discount(lead, job, db, rule.title, rule.category[9:], Decimal(str(rule.description or 0)), False, 'customer')
    db.refresh(access)
    price = customer_price(job)
    return {'saved': True, 'price': str(price) if price is not None else None, 'charges': estimate_charges(job),
            'discount_choices': _discount_choices(lead, job, db)}


class SectionDiscountInput(BaseModel):
    tab: str = Field(min_length=1, max_length=40)
    title: str = Field(default='Discount', min_length=1, max_length=120)
    type: Literal['amount', 'percent'] = 'amount'
    value: Decimal = Field(default=0, ge=0, max_digits=12, decimal_places=2)
    remove: bool = False


@router.post('/api/public-moves/{access_id}/section-discounts')
def save_section_discount(body: SectionDiscountInput, request: Request, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    """Rep only: one discount on a tab of the job's fees, apart from its lines' own discounts."""
    if not is_rep_request(access, request):
        raise HTTPException(403, 'Rep access required.')
    from fee_tabs import TABS
    from models import JobSectionDiscount
    from routes.leads import _price_job_from_lines, _refresh_lead_estimated_total
    if body.tab not in TABS:
        raise HTTPException(422, 'Unknown section.')
    if body.type == 'percent' and body.value > 100:
        raise HTTPException(422, 'Percentage cannot exceed 100.')
    job = db.query(LeadJob).filter_by(id=access.job_id, lead_id=access.lead_id).with_for_update().first()
    if not job:
        raise HTTPException(404, 'Move not found.')
    discount = next((d for d in job.section_discounts if d.tab == body.tab), None)
    if body.remove:
        if discount:
            job.section_discounts.remove(discount)
    else:
        if discount is None:
            discount = JobSectionDiscount(tab=body.tab)
            job.section_discounts.append(discount)
        discount.title, discount.kind, discount.value = body.title.strip() or 'Discount', body.type, body.value
    db.flush()
    # Its amount, the job's price and the lead's total, as for any discount (a removed one too).
    _refresh_lead_estimated_total(access.lead_id, db)
    _price_job_from_lines(job, db)
    db.commit()
    return _discount_response(access, job, db)


def _discount_response(access, job, db):
    """What a discount save sends back: the price, the price lines and the tabs' discounts (no page reload)."""
    db.refresh(job)
    db.refresh(access)
    price = customer_price(job)
    return {'saved': True, 'price': str(price) if price is not None else None, 'charges': estimate_charges(job, individual_charges=True),
            'tab_discounts': {d.tab: d.to_dict() for d in job.section_discounts}}


class RepDiscountInput(BaseModel):
    charge_id: str
    title: str = Field(default='Discount', min_length=1, max_length=120)
    type: Literal['amount', 'percent', 'rate', 'total'] = 'amount'
    value: Decimal = Field(default=0, ge=0, max_digits=12, decimal_places=2)
    remove: bool = False


@router.get('/api/public-moves/{access_id}/rep-discounts')
def rep_discount_options(request: Request, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    if not is_rep_request(access, request):
        raise HTTPException(403, 'Rep access required.')
    from routes.pricing import infer_job_move_type
    lead, job = db.get(Lead, access.lead_id), db.get(LeadJob, access.job_id)
    if not lead or not job or job.lead_id != lead.id:
        raise HTTPException(404, 'Move not found.')
    _, plan = infer_job_move_type(lead, job, db)
    from rep_discounts import cents, package_lines
    selection = json.loads(job.customer_packing_package or '{}')
    settings = selection.get('rep_discounts', {})
    lines = package_lines(job.charges)
    rules = [settings.get(row.id) for row in lines]
    # Each line's price before any discount is its subtotal.
    before = sum((cents(row.subtotal) for row in lines), Decimal(0))
    after = sum((cents(row.total_cost) for row in lines), Decimal(0))
    # transportation: the editor offers the price sheet's named discounts and the reduced cu-ft rate here.
    package = {'id': 'package', 'name': 'Subtotal', 'total': float(before), 'transportation': True, 'discount': None}
    transport = next((settings.get(row.id) for row in lines if row.name == 'Transportation charge'), None)
    if transport and transport['type'] == 'rate':
        # A reduced rate is on the transportation line only.
        package['discount'] = transport
    elif any(rules) or after < before:
        # The same percent on each line reads back as that percent; otherwise as the amount they take off together.
        # Any discount on any of the lines reads back, so Remove discount is offered and clears all of them.
        present = [rule for rule in rules if rule]
        same = bool(present) and all(rules) and all(rule['type'] == 'percent' and rule['value'] == present[0]['value'] for rule in rules)
        package['discount'] = {'title': present[0]['title'] if present else 'Discount', 'type': 'percent' if same else 'amount',
                               'value': float(present[0]['value']) if same else float(before - after)}
    return {'presets': [{'title': r.title, 'type': r.category[9:], 'value': float(r.description)} for r in (plan.rules if plan else []) if r.category in ('discount_amount', 'discount_percent', 'discount_rate')],
            'charges': ([package] if lines else []) + [{'id': c.id, 'name': c.name, 'total': float(c.total_cost or 0), 'transportation': c.name == 'Transportation charge', 'discount': settings.get(c.id)} for c in job.charges]}


@router.post('/api/public-moves/{access_id}/rep-discounts')
def save_rep_discount(body: RepDiscountInput, request: Request, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    from math import ceil
    if not is_rep_request(access, request):
        raise HTTPException(403, 'Rep access required.')
    from models import LeadJobCharge
    from routes.leads import _refresh_lead_estimated_total
    lead = db.get(Lead, access.lead_id)
    job = db.query(LeadJob).filter_by(id=access.job_id, lead_id=access.lead_id).with_for_update().first()
    if not lead or not job:
        raise HTTPException(404, 'Move not found.')
    if body.type == 'percent' and body.value > 100:
        raise HTTPException(422, 'Percentage cannot exceed 100.')
    if body.charge_id == 'package':
        _save_package_discount(lead, job, db, body.title, body.type, body.value, body.remove)
        return _discount_response(access, job, db)
    charge = db.query(LeadJobCharge).filter_by(id=body.charge_id, job_id=job.id).first()
    if not charge:
        raise HTTPException(404, 'Charge not found.')
    if body.type == 'rate' and charge.name != 'Transportation charge':
        raise HTTPException(422, 'Cu-ft rate discounts apply to transportation only.')
    selection = json.loads(job.customer_packing_package or '{}')
    settings = selection.setdefault('rep_discounts', {})
    if body.remove:
        settings.pop(charge.id, None)
    else:
        settings[charge.id] = {'title': body.title.strip() or 'Discount', 'type': body.type, 'value': str(body.value), 'volume': ceil(lead.volume or 0)}
    job.customer_packing_package = json.dumps(selection)
    _refresh_lead_estimated_total(lead.id, db)
    db.commit()
    # Only the price lines and total changed; send them back instead of reloading the page.
    return _discount_response(access, job, db)


@router.post('/api/public-moves/{access_id}/recalculate-price')
def recalculate_current_price(access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    from routes.pricing import calculate_and_save_lead_job_price
    lead = db.get(Lead, access.lead_id)
    job = db.get(LeadJob, access.job_id)
    if not lead or not job or job.lead_id != lead.id:
        raise HTTPException(404, 'Move not found.')
    with db.begin_nested():
        price = calculate_and_save_lead_job_price(lead, job, db)
        if price is None:
            raise HTTPException(422, job.price_refresh_error or 'The pricing calculator returned no price without a reason.')
        selection = json.loads(job.customer_packing_package or '{}')
        selection.pop('pricing_pending', None)
        selection.pop('pricing_save_error', None)
        job.customer_packing_package = json.dumps(selection)
        job.price_calculated_at = NOW()
        job.price_refresh_error = None
        saved = db.query(LeadLiveSwitch).filter_by(lead_id=lead.id).with_for_update().first()
        if saved:
            details = json.loads(saved.details or '{}')
            if (details.get('last_spark_status') == 'completed'
                    and details.get('last_spark_id')
                    and details.get('spark_extracted_id') == details['last_spark_id']):
                details['spark_pricing_ready'] = True
                saved.details = json.dumps(details)
    db.commit()
    return {'ok': True, 'price': price}


@router.post('/api/public-moves/{access_id}/use-current-price-sheet')
def use_current_price_sheet(access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db), request: Request = None):
    """Rep only: the job leaves the price sheet it keeps for the current one that fits it, and is priced on it. On a
    signed job too: the signed estimate is not touched, and the job keeps the new sheet while it stays signed."""
    if not is_rep_request(access, request):
        raise HTTPException(403, 'Rep access required.')
    from routes.pricing import _match_job_move_type, _pricing_match_key
    lead = db.get(Lead, access.lead_id)
    job = db.query(LeadJob).filter_by(id=access.job_id, lead_id=access.lead_id).with_for_update().first()
    if not lead or not job:
        raise HTTPException(404, 'Move not found.')
    move_type, current = _match_job_move_type(lead, job, db)
    if current is None:
        raise HTTPException(409, 'No current price sheet fits this move.')
    if current.id != job.pricing_plan_id:
        job.pricing_match_key, job.pricing_plan_id, job.pricing_move_type = _pricing_match_key(lead, job, db), current.id, move_type
        job.pricing_plan_at = datetime.utcnow()  # Its valid days count from here.
        job.minimum_cuft = None
        db.flush()
    result = recalculate_current_price(access, db)
    return {**result, 'price_sheet': _price_sheet(lead, job, db)}


@router.post('/api/public-moves/{access_id}/calculate-price')
def calculate_report_price(access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    from routes.liveswitch import apply_spark_results_to_lead
    conversation = db.get(LeadLiveSwitch, access.lead_id)
    report = json.loads(conversation.details or '{}') if conversation else {}
    if report.get('last_spark_status') != 'completed' or (report.get('report_source') != 'manual' and not report.get('last_spark_share_url')):
        raise HTTPException(409, 'Your report is not ready yet.')
    if report.get('spark_extracted_id') == report.get('last_spark_id') and report.get('spark_pricing_ready') is False:
        # Calculate the edited inventory, rather than downloading the old report.
        result = apply_spark_results_to_lead(access.lead_id, report.get('last_spark_share_url', ''), db, use_snapshot=True)
    else:
        result = apply_spark_results_to_lead(access.lead_id, report.get('last_spark_share_url', ''), db)
    if not result.get('ok'):
        raise HTTPException(422, result.get('detail') or 'Could not process the report.')
    if result.get('price') is None:
        job = db.get(LeadJob, access.job_id)
        raise HTTPException(422, job.price_refresh_error if job and job.price_refresh_error else 'The pricing calculator returned no price without a reason.')
    return result


from material_calculation import CustomerMaterialItem


class CustomerPackageSelection(BaseModel):
    has_additional_protection: bool | None = None
    mode: Literal['full', 'partial', 'none'] = 'none'
    unpacking: bool = False
    item_ids: list[str] = Field(default_factory=list, max_length=1000)
    material_item_ids: list[str] | None = Field(default=None, max_length=1000)
    additional_items: dict[str, CustomerMaterialItem] = Field(default_factory=dict, max_length=100)
    box_quantities: dict[str, int] = Field(default_factory=dict, max_length=500)


class CustomerStopChange(BaseModel):
    previous: str | None = Field(default=None, min_length=1, max_length=500)
    address: str | None = Field(default=None, min_length=1, max_length=500)
    meters: int | None = Field(default=None, ge=0, le=20000000, strict=True)


class CustomerPackingChange(BaseModel):
    stop_change: CustomerStopChange | None = None
    kind: Literal['additional_protection', 'material', 'inventory_boxes', 'mode', 'unpacking', 'box', 'bulky', 'shuttle', 'storage', 'stairs', 'long_carry', 'elevator', 'extra_stops']
    material_item: CustomerMaterialItem | None = None
    location: Literal['pickup', 'delivery'] | None = None
    stops: list[str] = Field(default_factory=list, max_length=100)
    route_origin: str | None = Field(default=None, max_length=500)
    stop_meters: list[int] | None = Field(default=None, max_length=100)

    @field_validator('stop_meters', mode='before')
    @classmethod
    def valid_stop_meters(cls, values):
        if values is not None and (not isinstance(values, list) or any(type(value) is not int or not 0 <= value <= 20000000 for value in values)):
            raise ValueError('Each stop must have a valid driving distance in meters.')
        return values
    has_stops: bool | None = None
    elevator: bool | None = Field(default=None, strict=True)
    carry_feet: int | None = Field(default=None, ge=0, le=100000, strict=True)
    carry_unknown: bool = Field(default=False, strict=True)
    access_unknown: bool = Field(default=False, strict=True)
    carry_acknowledged: bool = Field(default=False, strict=True)
    flights: int | None = Field(default=None, ge=0, le=1000, strict=True)
    available_date: str = Field(default='', max_length=10)
    revision: str = ''
    item_id: str = ''
    mode: Literal['full', 'partial', 'none'] = 'none'
    enabled: bool = False
    materials: bool | None = None
    service: Literal['packing', 'crating'] | None = None
    box_quantities: dict[str, int] = Field(default_factory=dict, max_length=500)


class CustomerPackingPatch(BaseModel):
    change: CustomerPackingChange | None = None
    package: CustomerPackageSelection | None = None
    selected_ids: list[str] = Field(default_factory=list, max_length=1000)
    selections: dict[str, Literal['packing', 'crating']] = Field(default_factory=dict, max_length=1000)


@router.post('/api/public-moves/{access_id}/packing')
def save_customer_packing(body: CustomerPackingPatch, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db), compact: bool = False, request: Request = None):
    _save_packing_change(body, access, db)
    if not compact:
        return _move_details(access, db, refresh_report=False)
    lead, job = db.get(Lead, access.lead_id), db.get(LeadJob, access.job_id)
    return _pricing_delta(access, lead, job, db, body.change.kind if body.change else None, is_rep_request(access, request))


def _save_packing_change(body, access, db):
    """Saves one answer or packing choice and its charges (commits). The response is the caller's."""
    from models import LeadJobCharge
    from routes.pricing import customer_packing_options, customer_packing_charge_id
    from routes.leads import _refresh_lead_estimated_total
    job = db.query(LeadJob).filter_by(id=access.job_id, lead_id=access.lead_id).with_for_update().one()
    lead = db.get(Lead, access.lead_id)
    if body.change and body.change.kind == 'extra_stops':
        from extra_stops import option as stops_option, sync_charges
        change=body.change
        if change.location is None or change.has_stops is None:
            raise HTTPException(422,'Choose pickup or delivery and answer Yes or No.')
        pickup,old,delivery=_read_job_route(db,job)
        current_addresses=[row['address'] for row in _typed_stops(job,old) if row['type']==change.location]
        if change.stop_change:
            edit=change.stop_change
            addresses=list(current_addresses)
            if edit.previous:
                if edit.previous not in addresses:
                    raise HTTPException(409, 'This stop changed. Refresh before editing it.')
                index=addresses.index(edit.previous)
                if edit.address: addresses[index]=edit.address.strip()
                else: addresses.pop(index)
            elif edit.address:
                addresses.append(edit.address.strip())
            else:
                raise HTTPException(422, 'Choose a stop to add, update, or remove.')
            if edit.address and (change.route_origin != (getattr(job,change.location+'_zip') or '') or edit.meters is None):
                raise HTTPException(409, 'The route changed. Select the stop address again.')
        else:
            addresses=([address.strip() for address in change.stops] if 'stops' in change.model_fields_set else current_addresses) if change.has_stops else []
        if any(not address or len(address)>500 for address in addresses) or len(set(a.lower() for a in addresses)) != len(addresses):
            raise HTTPException(422,'Enter a different complete address for each stop.')
        origin=getattr(job,change.location+'_zip') or ''
        if change.stop_meters is not None and (change.route_origin != origin or len(change.stop_meters) != len(addresses)):
            raise HTTPException(409, 'The route changed. Refresh and calculate the stop distances again.')
        pickup,old,delivery=_read_job_route(db,job)
        retained=[row for row in _typed_stops(job,old) if row['type']!=change.location]
        rows=retained+[{'address':address,'type':change.location} for address in addresses]
        rows.sort(key=lambda row: {'pickup':0,None:1,'delivery':2}[row['type']])
        _persist_job_route(db,job.id,pickup,[row['address'] for row in rows],delivery)
        job.stop_types=json.dumps(rows)
        selection=json.loads(job.customer_packing_package or '{}')
        group=selection.setdefault('extra_stops',{}).setdefault(change.location,{})
        group['answer']=change.has_stops
        if change.stop_change:
            from extra_stops import route_revision
            from uuid import uuid5, NAMESPACE_URL
            existing={row['address']:row for row in group.get('stops', [])}
            edit=change.stop_change
            if edit.address:
                address=edit.address.strip()
                existing[address]={'id':str(uuid5(NAMESPACE_URL,f'extra-stop:{job.id}:{change.location}:{address}')),
                    'address':address,'meters':edit.meters,'revision':route_revision(origin,address),'distance_source':'google_browser'}
            group['stops']=[existing[address] for address in addresses if address in existing]
        if change.stop_meters is not None:
            from extra_stops import route_revision
            from uuid import uuid5, NAMESPACE_URL
            group['stops'] = [{'id': str(uuid5(NAMESPACE_URL, f'extra-stop:{job.id}:{change.location}:{address}')),
                               'address': address, 'meters': meters, 'revision': route_revision(origin, address),
                               'distance_source': 'google_browser'}
                              for address, meters in zip(addresses, change.stop_meters)]
        job.customer_packing_package=json.dumps(selection)
        from pricing_save import attempt_pricing
        attempt_pricing(lead,job,db,lambda: sync_charges(lead,job,db,refresh=False))
        db.commit()
        return
    if body.change and body.change.kind == 'elevator':
        from routes.pricing import customer_elevator, sync_elevator_charges
        change = body.change
        if change.location is None or (not change.access_unknown and change.elevator is None) or (change.access_unknown and change.elevator is not None):
            raise HTTPException(400, 'Choose Yes or No for elevator use at this address.')
        option = customer_elevator(lead, job, db)
        question = next((row for row in option['locations'] if row['location'] == change.location), None) if option else None
        if not question or question['revision'] != change.revision:
            raise HTTPException(409, 'The address or elevator settings changed. Refresh and answer again.')
        selection = json.loads(job.customer_packing_package or '{}')
        selection.setdefault('elevator', {})[change.location] = {'revision': question['revision'], 'uses_elevator': change.elevator, 'unknown': change.access_unknown}
        job.customer_packing_package = json.dumps(selection)
        sync_elevator_charges(lead, job, db, change.location)
        db.commit()
        return
    if body.change and body.change.kind == 'long_carry':
        from routes.pricing import customer_long_carry, sync_long_carry_charges
        change = body.change
        if change.location is None or (change.carry_unknown and (not change.carry_acknowledged or change.carry_feet is not None)) or (not change.carry_unknown and change.carry_feet is None):
            raise HTTPException(400, 'Enter the carrying distance in feet for this address.')
        option = customer_long_carry(lead, job, db)
        question = next((row for row in option['locations'] if row['location'] == change.location), None) if option else None
        if not question or question['revision'] != change.revision:
            raise HTTPException(409, 'The address or long carry settings changed. Refresh and answer again.')
        selection = json.loads(job.customer_packing_package or '{}')
        selection.setdefault('long_carry', {})[change.location] = {'revision': question['revision'], 'distance_feet': change.carry_feet,
            'unknown': change.carry_unknown, 'acknowledged': change.carry_unknown and change.carry_acknowledged}
        job.customer_packing_package = json.dumps(selection)
        sync_long_carry_charges(lead, job, db, change.location)
        db.commit()
        return
    if body.change and body.change.kind == 'stairs':
        from routes.pricing import customer_stairs, sync_stairs_charges
        change = body.change
        if change.location is None or (not change.access_unknown and change.flights is None) or (change.access_unknown and change.flights is not None):
            raise HTTPException(400, 'Choose the number of flights for this address, including zero if there are no stairs.')
        option = customer_stairs(lead, job, db)
        question = next((row for row in option['locations'] if row['location'] == change.location), None) if option else None
        if not question or question['revision'] != change.revision:
            raise HTTPException(409, 'The address or stairs settings changed. Refresh and answer again.')
        selection = json.loads(job.customer_packing_package or '{}')
        selection.setdefault('stairs', {})[change.location] = {'revision': question['revision'], 'flights': change.flights, 'unknown': change.access_unknown}
        job.customer_packing_package = json.dumps(selection)
        sync_stairs_charges(lead, job, db, change.location)
        db.commit()
        return
    if body.change and body.change.kind == 'storage':
        from routes.pricing import customer_storage, sync_storage_charge
        from datetime import date
        option = customer_storage(lead, job, db)
        if not option or not option['pickup_date']:
            raise HTTPException(409, 'Confirm the pickup date and storage pricing before choosing a delivery date.')
        try:
            available = date.fromisoformat(body.change.available_date)
        except ValueError:
            raise HTTPException(400, 'Choose a valid earliest delivery date.') from None
        if available.isoformat() < option['pickup_date']:
            raise HTTPException(400, 'Choose a date on or after pickup.')
        selection = json.loads(job.customer_packing_package or '{}')
        selection['storage_date'] = available.isoformat()
        job.customer_packing_package = json.dumps(selection)
        sync_storage_charge(lead, job, db)
        db.commit()
        return
    if body.change and body.change.kind == 'shuttle':
        from routes.pricing import customer_shuttle, sync_customer_shuttle_charge
        if 'enabled' not in body.change.model_fields_set and not body.change.access_unknown:
            raise HTTPException(400, 'Choose an answer for delivery truck access.')
        option = customer_shuttle(lead, job, db)
        if not option or option['automatic'] or body.change.revision != option['revision']:
            raise HTTPException(409, 'Delivery access requirements changed. Refresh your estimate.')
        selection = json.loads(job.customer_packing_package or '{}')
        previous_shuttle = selection.get('shuttle', {})
        selection['shuttle'] = ({'answer': None, 'unknown': True, 'revision': option['revision']} if body.change.access_unknown
                                else {'answer': body.change.enabled, 'revision': option['revision']})
        if previous_shuttle != selection['shuttle']:
            selection.get('long_carry', {}).pop('delivery', None)
        job.customer_packing_package = json.dumps(selection)
        sync_customer_shuttle_charge(lead, job, db)
        from routes.pricing import sync_long_carry_charges
        sync_long_carry_charges(lead, job, db, 'delivery')
        db.commit()
        return
    if body.change and body.change.kind == 'mode':
        from routes.pricing import infer_job_move_type
        move_type, plan = infer_job_move_type(lead, job, db)
        if (move_type or '').lower() == 'local':
            # A local job's packing choice changes its hours (and travel rate), not one line: save it, price the job once.
            from routes.local_pricing import load_settings
            mode = body.change.mode
            settings = load_settings(plan, db) if plan and mode == 'full' else None
            if mode not in ('full', 'none') or (mode == 'full' and not (settings and settings.full_pack_hourly)):
                raise HTTPException(409, 'That packing service is not priced. Refresh your estimate.')
            selection = json.loads(job.customer_packing_package or '{}')
            selection['mode'] = mode
            if mode == 'full':
                selection['item_ids'], selection['material_item_ids'] = [], []
            job.customer_packing_package = json.dumps(selection)
            from pricing_save import attempt_pricing
            from routes.pricing import calculate_and_save_lead_job_price
            attempt_pricing(lead, job, db, lambda: calculate_and_save_lead_job_price(lead, job, db))  # Also the lead's total.
            db.commit()
            return
    options = customer_packing_options(lead, job, db)
    change = body.change
    touched = None
    if change:
        stored = json.loads(job.customer_packing or '{}')
        choices = {item_id: 'packing' for item_id in stored} if isinstance(stored, list) else stored
        touched = set()
        if change.kind == 'bulky':
            if change.item_id not in {item['id'] for item in options}:
                raise HTTPException(409, 'This item is no longer available.')
            touched.add(change.item_id)
            if change.service is None:
                choices.pop(change.item_id, None)
            else:
                choices[change.item_id] = change.service
        else:
            selection = json.loads(job.customer_packing_package or '{}')
            if change.kind == 'mode':
                touched.update(['package:full', 'package:partial'])
                touched.update(f'box:{item_id}' for item_id in selection.get('item_ids', []))
                touched.update(f'material:{item_id}' for item_id in selection.get('additional_items', {}))
                touched.update(f'inventory-box:{item_id}' for item_id in selection.get('box_quantities', {}))
                selection['mode'] = change.mode
                if change.mode in ('partial', 'none'):
                    selection['box_quantities'] = {}
                if change.mode != 'none':
                    selection['item_ids'] = []
                    selection['material_item_ids'] = []
            elif change.kind == 'additional_protection':
                selection['has_additional_protection'] = change.enabled
                touched.update(f'material:{item_id}' for item_id in selection.get('additional_items', {}))
            elif change.kind == 'material':
                if not change.item_id or len(change.item_id) > 100:
                    raise HTTPException(422, 'A valid item ID is required.')
                touched.add(f'material:{change.item_id}')
                additional = selection.setdefault('additional_items', {})
                if change.material_item is None:
                    additional.pop(change.item_id, None)
                else:
                    if change.material_item.inventory_id and change.material_item.inventory_id != change.item_id:
                        raise HTTPException(422, 'Inventory item ID must match the selected item.')
                    additional[change.item_id] = change.material_item.model_dump(mode='json')
            elif change.kind == 'inventory_boxes':
                touched.update(f'inventory-box:{item_id}' for item_id in change.box_quantities)
                selection['box_quantities'] = {**selection.get('box_quantities', {}), **change.box_quantities}
            elif change.kind == 'unpacking':
                touched.add('package:unpacking')
                selection['unpacking'] = change.enabled
            elif change.kind == 'box':
                if selection.get('mode', 'none') != 'none':
                    raise HTTPException(409, 'Individual boxing is available with no packing selected.')
                touched.add(f'box:{change.item_id}')
                ids = set(selection.get('item_ids', []))
                materials = set(selection.get('material_item_ids', selection.get('item_ids', [])))
                if change.enabled: ids.add(change.item_id)
                else: ids.discard(change.item_id)
                if change.enabled and change.materials is not False: materials.add(change.item_id)
                else: materials.discard(change.item_id)
                selection['item_ids'] = sorted(ids)
                selection['material_item_ids'] = sorted(materials)
            body.package = CustomerPackageSelection(**selection)
    else:
        choices = dict(body.selections)
    for item_id in body.selected_ids:
        choices.setdefault(item_id, 'packing')
    if change:
        # Reconcile stored bulky selections independently of the question being edited.
        available_services = {item['id']: {service['kind'] for service in item['services']} for item in options}
        stale_choices = {item_id for item_id, service in choices.items()
                         if item_id not in available_services or service not in available_services[item_id]}
        # An explicitly requested service still needs to pass the validation below.
        if change.kind == 'bulky':
            stale_choices.discard(change.item_id)
        for item_id in stale_choices:
            choices.pop(item_id)
        touched.update(stale_choices)
    selected = set(choices)
    if not selected.issubset({item['id'] for item in options}):
        raise HTTPException(409, 'Your inventory or pricing changed. Refresh and select your items again.')
    for item in options:
        if item['id'] in choices and choices[item['id']] not in {service['kind'] for service in item['services']}:
            raise HTTPException(409, 'That service is unavailable for this item. Refresh and select again.')
    package_lines = None
    package_old_ids = []
    if body.package is not None:
        from routes.pricing import customer_packing_package, customer_package_lines
        package = (customer_packing_package(lead, job, db, selection_override=body.package.model_dump(mode='json'))
                   if body.package.additional_items else customer_packing_package(lead, job, db))
        if package is None:
            raise HTTPException(409, 'Packing is not available. Refresh your estimate.')
        selection = body.package.model_dump(mode='json')
        if selection['material_item_ids'] is None:
            selection['material_item_ids'] = list(selection['item_ids'])
        selection['item_ids'] = sorted(set(selection['item_ids']) | set(selection['material_item_ids']))
        if selection['mode'] != 'none' and selection['mode'] not in package['rates']:
            raise HTTPException(409, 'That packing service is not priced. Refresh your estimate.')
        available_item_ids = {item['id'] for item in package['items']}
        stale_item_ids = set(selection['item_ids']) - available_item_ids
        # A single-item update must not be blocked by saved selections for items
        # removed or replaced during an earlier inventory edit.
        if change:
            if change.kind == 'box' and change.enabled and change.item_id not in available_item_ids:
                raise HTTPException(409, 'Your required-box items changed. Refresh your estimate.')
            previous_selection = json.loads(job.customer_packing_package or '{}')
            previous_ids = set(previous_selection.get('item_ids', [])) | set(previous_selection.get('material_item_ids') or [])
            removable_ids = stale_item_ids & previous_ids
            selection['item_ids'] = [item_id for item_id in selection['item_ids'] if item_id not in removable_ids]
            selection['material_item_ids'] = [item_id for item_id in selection['material_item_ids'] if item_id not in removable_ids]
            if touched is not None:
                touched.update(f'box:{item_id}' for item_id in removable_ids)
        if not set(selection['item_ids']).issubset(available_item_ids):
            raise HTTPException(409, 'Your required-box items changed. Refresh your estimate.')
        box_limits = {item['id']: item['quantity'] for item in package.get('box_items', [])}
        if any(item_id not in box_limits or quantity < 0 or quantity > box_limits[item_id]
               for item_id, quantity in selection['box_quantities'].items()):
            raise HTTPException(409, 'Your box inventory changed. Refresh your estimate.')
        selection['box_quantities'] = {item_id: quantity for item_id, quantity in selection['box_quantities'].items() if quantity > 0}
        if selection['mode'] != 'none':
            selection['item_ids'] = []
            selection['material_item_ids'] = []
        previous_package = json.loads(job.customer_packing_package or '{}')
        if 'shuttle' in previous_package:
            selection['shuttle'] = previous_package['shuttle']
        if 'origin_route' in previous_package:
            selection['origin_route'] = previous_package['origin_route']
        if 'delivery_route' in previous_package:
            selection['delivery_route'] = previous_package['delivery_route']
        if 'storage_date' in previous_package:
            selection['storage_date'] = previous_package['storage_date']
        if 'extra_stops' in previous_package:
            selection['extra_stops'] = previous_package['extra_stops']
        if 'elevator' in previous_package:
            selection['elevator'] = previous_package['elevator']
        if 'long_carry' in previous_package:
            selection['long_carry'] = previous_package['long_carry']
        # A discount on the estimate (the rep's, or the one the customer picked) stays when the packing changes.
        for key in ('pricing_locations', 'pricing_pending', 'pricing_save_error', 'rep_discounts', 'rep_discount_bases'):
            if key in previous_package:
                selection[key] = previous_package[key]
        if 'stairs' in previous_package:
            selection['stairs'] = previous_package['stairs']
        package_old_ids = ['package:full', 'package:partial', 'package:unpacking'] + [f'box:{item_id}' for item_id in previous_package.get('item_ids', [])]
        package_old_ids += [f'inventory-box:{item_id}' for item_id in previous_package.get('box_quantities', {})]
        package_old_ids += [f"inventory-box:{item['id']}" for item in package.get('box_items', [])]
        if not (change and change.kind in ('inventory_boxes', 'mode')):
            # Only the Boxes step changes box counts; everything else uses what the inventory records.
            selection['box_quantities'] = {item['id']: item['movers'] for item in package.get('box_items', []) if item['movers'] > 0}
        package_old_ids += [f'material:{item_id}' for item_id in previous_package.get('additional_items', {})]
        try:
            package_lines = customer_package_lines(package, selection)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if change and change.kind in ('inventory_boxes', 'mode'):
            from routes.pricing import apply_box_packing_to_inventory
            inventory_selection = selection
            if selection['mode'] == 'full':
                inventory_selection = {**selection, 'box_quantities': {
                    item['id']: item['quantity'] for item in package.get('box_items', [])
                }}
            inventory_package = package
            if change.kind == 'inventory_boxes':
                inventory_package = {**package, 'box_items': [item for item in package.get('box_items', []) if item['id'] in change.box_quantities]}
            apply_box_packing_to_inventory(job, db, inventory_package, inventory_selection)
    if job.price is None:
        # Keep customer choices while the base estimate is still being prepared.
        # Repricing applies these selections when a complete price is available.
        job.customer_packing = json.dumps(choices, sort_keys=True)
        if body.package is not None:
            job.customer_packing_package = json.dumps(stored_selection(selection))
        db.commit()
        return
    previous = set(json.loads(job.customer_packing or '[]'))
    ids = [customer_packing_charge_id(job.id, item_id) for item_id in previous | selected]
    ids.extend(customer_packing_charge_id(job.id, item_id) for item_id in package_old_ids)
    if touched is not None:
        ids = [customer_packing_charge_id(job.id, item_id) for item_id in touched]
    old_rows = db.query(LeadJobCharge).filter(LeadJobCharge.job_id == job.id, LeadJobCharge.id.in_(ids)).all()
    old_total = sum((row.total_cost for row in old_rows), Decimal(0))
    from charge_updates import ChargeUpdates
    updates = ChargeUpdates(db, old_rows)
    new_total = Decimal(0)
    for index, item in enumerate(options):
        if item['id'] in selected and (touched is None or item['id'] in touched):
            service = next(service for service in item['services'] if service['kind'] == choices[item['id']])
            amount = Decimal(str(service['price']))
            updates.add(LeadJobCharge(id=customer_packing_charge_id(job.id, item['id']), job_id=job.id,
                                name=f"{item['label']} {choices[item['id']].title()}", description='', sort_order=1000 + index,
                                subtotal=amount, discount_amount=0, total_cost=amount))
            new_total += amount
    if package_lines is not None:
        for index, line in enumerate(package_lines):
            if touched is not None and line['id'] not in touched: continue
            updates.add(LeadJobCharge(id=customer_packing_charge_id(job.id, line['id']), job_id=job.id,
                                name=line['name'], description=line['description'], sort_order=2000 + index,
                                subtotal=line['amount'], discount_amount=0, total_cost=line['amount']))
            new_total += line['amount']
        job.customer_packing_package = json.dumps(stored_selection(selection))
    job.customer_packing = json.dumps(choices, sort_keys=True)
    updates.finish()
    delta = new_total - old_total
    job.price += delta
    for link in db.query(PublicMoveAccess).filter_by(job_id=job.id).all():
        if link.published_price is not None:
            link.published_price += delta
    _refresh_lead_estimated_total(lead.id, db)
    db.commit()
    return


@router.post('/api/public-moves/{access_id}/no-extra-fees')
def answer_no_extra_fees(access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db), request: Request = None):
    """The rep's one click: every extra-services question answered with the choice that adds no charge, each saved
    exactly as the customer's own answer is; moving terms still unanswered get their no-change answer."""
    if not is_rep_request(access, request):
        raise HTTPException(403, 'Only the rep can answer these questions for the customer.')
    lead, job = db.get(Lead, access.lead_id), db.get(LeadJob, access.job_id)
    options = _customer_pricing_options(lead, job, db)
    changes = []
    for group in (options['extra_stops'] or {}).get('locations', []):
        changes.append(dict(kind='extra_stops', location=group['location'], has_stops=False))
    for row in (options['elevator'] or {}).get('locations', []):
        changes.append(dict(kind='elevator', location=row['location'], revision=row['revision'], elevator=False))
    for row in (options['stairs'] or {}).get('locations', []):
        changes.append(dict(kind='stairs', location=row['location'], revision=row['revision'], flights=0))
    storage = options['storage']
    if storage and storage.get('pickup_date'):
        # Delivery available from the pickup date: no storage.
        changes.append(dict(kind='storage', available_date=storage['pickup_date']))
    shuttle = options['shuttle']
    asks_shuttle = bool(shuttle and not shuttle.get('automatic'))
    if asks_shuttle:
        # Yes, a semi-trailer can reach the delivery address: no shuttle.
        changes.append(dict(kind='shuttle', enabled=True, revision=shuttle['revision']))
    carry = options['long_carry']
    for row in (carry or {}).get('locations', []):
        if row['location'] == 'delivery' and asks_shuttle:
            continue  # With semi-trailer access the page asks no delivery carry question.
        # Yes, the truck parks within the included distance: no long carry.
        changes.append(dict(kind='long_carry', location=row['location'], revision=row['revision'], carry_feet=int(carry['included_feet'])))
    package = options['packing_package']
    if package:
        selection = package.get('selection') or {}
        if selection.get('mode', 'none') != 'none':
            changes.append(dict(kind='mode', mode='none'))
        if selection.get('unpacking'):
            changes.append(dict(kind='unpacking', enabled=False))
        for item_id in selection.get('item_ids') or []:
            changes.append(dict(kind='box', item_id=item_id, enabled=False))
        for item_id in selection.get('additional_items') or {}:
            changes.append(dict(kind='material', item_id=item_id))
        changes.append(dict(kind='additional_protection', enabled=False))
    for item in options['packing_items'] or []:
        if item.get('selected'):
            changes.append(dict(kind='bulky', item_id=item['id'], service=None))
    for change in changes:
        _save_packing_change(CustomerPackingPatch(change=CustomerPackingChange(**change)), access, db)
    _answer_open_terms(access, lead, db)
    return _move_details(access, db, refresh_report=False)


def _answer_open_terms(access, lead, db):
    """Moving terms not answered yet get the answer that changes nothing (no item taken off, nothing to acknowledge).
    Answers already given stay as they are."""
    from inventory_questions import questions, apply_answers
    saved = db.query(LeadLiveSwitch).filter_by(lead_id=access.lead_id).with_for_update().first()
    state = json.loads(saved.details or '{}') if saved else {}
    if state.get('last_spark_status') != 'completed':
        return
    company = _company_for(lead, db)
    current = questions(company, state, db, _inventory_rows(access.job_id, db))
    answers = {q['id']: q['saved'] for q in current if q.get('saved')}
    for question in current:
        saved_answer = answers.get(question['id'])
        if saved_answer and not saved_answer.get('pending'):
            continue
        option = (next((a for a in question['answers'] if a['action'] == 'none' and not a.get('acknowledge')), None)
                  or next((a for a in question['answers'] if a['action'] == 'none'), None))
        if not option:
            continue
        answers[question['id']] = {'answer_id': option['id'], 'name': question['name'], 'room': question['room'],
            'question': question['question'], 'answer': option['label'], 'acknowledged': bool(option.get('acknowledge')),
            'pending': False, 'action': option['action'], 'notice': option['notice'], 'answered_at': NOW().isoformat() + 'Z'}
        if question.get('all_items'):
            answers[question['id']].update(selected_items=[], selected_item_labels=[])
    state['report_question_answers'] = answers
    apply_answers(company, state, access.job_id, db)
    saved.details = json.dumps(state)
    db.commit()


class CustomerAddressSelection(BaseModel):
    proof: str | None = Field(default=None, max_length=4000)
    place_id: str = Field(min_length=1, max_length=300)
    formatted_address: str = Field(min_length=1, max_length=500)
    city: str = Field(min_length=1, max_length=200)
    state: str = Field(min_length=1, max_length=100)
    country: str = Field(min_length=2, max_length=3)

    @field_validator('place_id', 'formatted_address', 'city', 'state', 'country')
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError('Select a Google address with a city and state')
        return value.strip()


def selected_customer_address(value, current, selection, label, access_id):
    if value is None or value.strip() == current:
        return current
    if not value.strip():
        raise HTTPException(400, f'Enter a {label.lower()} address.')
    if selection is None:
        # Suggestions enhance this input; provider availability must not block edits.
        return value.strip()
    if selection.formatted_address != value.strip():
        raise HTTPException(400, f'Select a {label.lower()} suggestion with at least a city and state.')
    if selection.place_id == 'manual' and not selection.proof:
        from zip_state import STATE_CODES
        if selection.country != 'US' or selection.state not in STATE_CODES or not selection.formatted_address.endswith(f'{selection.city}, {selection.state}'):
            raise HTTPException(400, 'Enter a city and select a valid state for the manual address.')
        return selection.formatted_address
    from customer_addresses import validate_selection
    validate_selection(selection, access_id)
    return selection.formatted_address


class CustomerPricingLocation(BaseModel):
    address: str = Field(min_length=1, max_length=500)
    state: str
    zip_code: str = Field(default='', pattern=r'^(?:\d{5})?$')
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)

    @field_validator('state')
    @classmethod
    def valid_state(cls, value):
        from zip_state import STATE_CODES
        if value not in STATE_CODES:
            raise ValueError('Unknown US state')
        return value


class CustomerDetailsPatch(BaseModel):
    pricing_locations: list[CustomerPricingLocation] = Field(default_factory=list, max_length=3)
    pickup_place: CustomerAddressSelection | None = None
    delivery_place: CustomerAddressSelection | None = None
    name: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=50)
    email: str | None = Field(default=None, max_length=200)
    move_date: str | None = None
    # The pickup window's last day (YYYY-MM-DD); empty: the pickup date alone.
    pickup_window_end: str | None = Field(default=None, max_length=20)
    pickup: str | None = Field(default=None, max_length=500)
    delivery: str | None = Field(default=None, max_length=500)
    contacts: list[LeadContactInput] | None = Field(default=None, max_length=10)

    @field_validator('phone')
    @classmethod
    def phone_number(cls, value):
        if value is None:
            raise ValueError('Phone number is required')
        return normalize_phone(value)

    @field_validator('email')
    @classmethod
    def email_address(cls, value):
        return Intake.email_address(value)


@router.patch('/api/public-moves/{access_id}/details')
@router.post('/api/public-moves/{access_id}/details')
def update_customer_details(body: CustomerDetailsPatch, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db), request: Request = None):
    lead = db.query(Lead).filter_by(id=access.lead_id).with_for_update().one()
    job = db.query(LeadJob).filter_by(id=access.job_id).with_for_update().one()

    current_pickup, current_stops, current_delivery = _read_job_route(db, job)
    current_move_date = job.move_date
    # Validate route changes before mutating contact or scheduling details.
    addresses = {}
    for field, current in [('pickup', current_pickup), ('delivery', current_delivery)]:
        try:
            addresses[field] = selected_customer_address(getattr(body, field), current, getattr(body, field + '_place'), field.capitalize(), access.id)
        except HTTPException as exc:
            raise HTTPException(exc.status_code, {'field': field, 'message': exc.detail}) from exc
    new_pickup, new_delivery = addresses['pickup'], addresses['delivery']

    if body.name is not None:
        trimmed_name = body.name.strip()
        if trimmed_name:
            lead.full_name = trimmed_name
    if body.phone is not None:
        lead.phone = body.phone
    if 'email' in body.model_fields_set:
        lead.email = body.email
    if body.contacts is not None:
        save_lead_contacts(lead, body.contacts)

    if body.move_date is not None:
        raw_date = body.move_date.strip()
        if raw_date:
            try:
                parsed_date = datetime.strptime(raw_date[:10], '%Y-%m-%d').date()
                formatted_date = parsed_date.strftime('%Y-%m-%d')
                job.move_date = formatted_date
                # Check that any scheduled meeting is not after this move date
                scheduled = db.query(WalkthroughRequest).filter(
                    WalkthroughRequest.job_id == job.id,
                    WalkthroughRequest.status.in_(['requested', 'scheduled'])
                ).all()
                for req in scheduled:
                    if req.scheduled_at:
                        _assert_meeting_before_move_date(job, [req.scheduled_at], label='Existing appointment')
            except ValueError as e:
                raise HTTPException(400, {'field': 'move_date', 'message': 'Enter a valid pickup date.'}) from e
    # After the pickup date, which clears an earlier end when it changes.
    if body.pickup_window_end is not None:
        from routes.leads import pickup_window_end
        try:
            job.pickup_window_end = pickup_window_end(job.move_date, body.pickup_window_end)
        except HTTPException as exc:
            raise HTTPException(400, {'field': 'pickup_window_end', 'message': exc.detail}) from exc

    if body.pickup is not None or body.delivery is not None:
        job.pickup_zip = new_pickup
        job.delivery_zip = new_delivery
        _persist_job_route(db, job.id, new_pickup, current_stops, new_delivery)

    # An address picked again from Google's suggestions, with the same text, also prices the move again.
    pricing_changed = (new_pickup != current_pickup or new_delivery != current_delivery
                       or job.move_date != current_move_date or bool(body.pricing_locations))
    selection = json.loads(job.customer_packing_package or '{}')
    if body.pricing_locations:
        incoming = {row.address.strip().lower(): row.model_dump() for row in body.pricing_locations}
        locations = {row['address'].strip().lower(): row for row in selection.get('pricing_locations', [])}
        locations.update(incoming)
        selection['pricing_locations'] = list(locations.values())[-6:]
        job.customer_packing_package = json.dumps(selection)
    if pricing_changed and (job.price is not None or float(lead.volume or 0) > 0):
        from routes.pricing import calculate_and_save_lead_job_price
        from pricing_save import attempt_pricing
        attempt_pricing(lead,job,db,lambda: calculate_and_save_lead_job_price(lead,job,db),require_price=True)
    db.commit()
    # A move change can change the price and the estimate's signature status, never the inventory: the reply is the
    # page's move and pricing sections, built as the page loads them.
    return {**move_section('move', access, db, request), **move_section('pricing', access, db, request)}


@router.get('/api/public-moves/{access_id}/file-preview/{attachment_id}')
def customer_file_preview(attachment_id: str, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    return preview_report_file(access, attachment_id, db, active_media=True)


@router.delete('/api/public-moves/{access_id}/files/{attachment_id}')
def delete_customer_report_file(attachment_id: str, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    return remove_report_file(access, attachment_id, db)


@router.post('/api/public-moves/{access_id}/generate-inventory-report')
def customer_generate_inventory_report(access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    # Verify that this customer actually uploaded files
    count = len(active_report_files(access, db))
    if count == 0:
        # No media: the list in the inventory table becomes the current report, and is priced.
        from inventory_edits import list_rows
        if not list_rows(access.job_id, db)[0]:
            raise HTTPException(400, 'Add files or items to your list before generating a report.')
        from manual_inventory import submit_list_report
        result = submit_list_report(access, db)
        if not result.get('ok'):
            raise HTTPException(422, result.get('detail'))
        if result.get('price') is None:
            job = db.get(LeadJob, access.job_id)
            raise HTTPException(422, job.price_refresh_error if job and job.price_refresh_error else 'The pricing calculator returned no price without a reason.')
        return result

    from routes.liveswitch import trigger_lead_spark
    try:
        return trigger_lead_spark(access.lead_id, db=db)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"Could not generate inventory report: {exc}") from exc


class MeetingBody(BaseModel):
    availability: str = Field(min_length=1, max_length=1000)
    timezone: str = 'America/New_York'

    @field_validator('timezone')
    @classmethod
    def valid_zone(cls, value):
        try: ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError): raise ValueError('Unknown timezone')
        return value


@router.post('/api/public-moves/{access_id}/walkthrough')
def request_meeting(body: MeetingBody, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    job = db.query(LeadJob).filter_by(id=access.job_id).with_for_update().one()
    available = _parse_availability_stamps(body.availability)
    if available:
        _assert_meeting_before_move_date(job, available, label='Requested appointment')
    existing = db.query(WalkthroughRequest).filter(WalkthroughRequest.job_id == access.job_id, WalkthroughRequest.status.in_(['requested', 'scheduled'])).first()
    if existing: return meeting_dict(existing)
    row = WalkthroughRequest(lead_id=access.lead_id, job_id=access.job_id, availability=body.availability, timezone=body.timezone)
    db.add(row); db.commit(); db.refresh(row)
    _announce_meeting(row, job, db, rescheduled=False)
    return meeting_dict(row)


def _announce_meeting(row, job, db, rescheduled):
    """The notice (on every page) of admins and the lead's rep that a customer asked for a meeting or moved it."""
    from realtime import publish_realtime_event
    lead = db.get(Lead, row.lead_id)
    publish_realtime_event({'type': 'meeting_requested', 'meeting': {
        'id': row.id, 'client': lead.full_name if lead else '', 'job_number': job_number(lead, job) if lead else '',
        'availability': row.availability or '', 'rescheduled': rescheduled},
        'rep_ids': [lead.assigned_to] if lead and lead.assigned_to else []})


@router.post('/api/public-moves/{access_id}/reschedule')
def reschedule_meeting(body: MeetingBody, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    job = db.query(LeadJob).filter_by(id=access.job_id).with_for_update().one()
    row = db.query(WalkthroughRequest).filter(WalkthroughRequest.job_id == access.job_id, WalkthroughRequest.status.in_(['requested','scheduled'])).with_for_update().first()
    if not row: raise HTTPException(409, 'This meeting can no longer be rescheduled.')
    stamps = re.findall(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z', body.availability)
    if not stamps: raise HTTPException(400, 'Choose a new appointment window.')
    start = datetime.fromisoformat(stamps[0].replace('Z','+00:00')).replace(tzinfo=None)
    if start <= NOW(): raise HTTPException(400, 'Choose a future appointment window.')
    _assert_meeting_before_move_date(job, [start], label='Requested appointment')
    if window_count(db, start, row.id) >= 4: raise HTTPException(409, 'This time window is full. Choose another time.')
    row.availability = body.availability; row.timezone = body.timezone
    row.status = 'requested'; row.scheduled_at = None; row.updated_at = NOW()
    db.commit()
    _announce_meeting(row, job, db, rescheduled=True)
    return meeting_dict(row)


@router.post('/api/public-moves/{access_id}/files')
def upload(background_tasks: BackgroundTasks, file: UploadFile = File(...), x_upload_id: str = Header(min_length=8, max_length=64), access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    access = db.query(PublicMoveAccess).filter_by(id=access.id).with_for_update().one()
    existing = db.query(PublicMoveUpload).filter_by(access_id=access.id, request_id=x_upload_id).first()
    if existing: return {'id': existing.attachment_id}
    count, size = db.query(func.count(LeadAttachment.id), func.coalesce(func.sum(LeadAttachment.file_size), 0)).join(PublicMoveUpload, LeadAttachment.id == PublicMoveUpload.attachment_id).filter(PublicMoveUpload.access_id == access.id).one()
    content = file.file.read()
    mime = file_type(content, file.filename or '')
    if not mime or not content: raise HTTPException(400, 'Choose a non-empty file.')
    if count >= 200: raise HTTPException(400, 'The upload limit for this move has been reached. Please contact your moving team.')
    name = _safe_attachment_name(file.filename or 'Customer file')
    stored = _upload_attachment_bytes_to_s3(access.lead_id, access.job_id, name, content, mime, 'public_move')
    row = LeadAttachment(lead_id=access.lead_id, job_id=access.job_id, file_name=name, content_type=mime, file_size=len(content), file_blob=b'', external_url=stored, is_external_link=True, external_source='public_move_s3', uploaded_by=None)
    row.liveswitch_panel_visible = True
    try:
        db.add(row); db.flush(); db.add(PublicMoveUpload(attachment_id=row.id, access_id=access.id, request_id=x_upload_id))
        saved = db.query(LeadLiveSwitch).filter_by(lead_id=access.lead_id).with_for_update().first()
        if saved:
            details = json.loads(saved.details or '{}')
            if archive_report_for_new_media(details, report_inventory(lead_job_id(access.lead_id, db), details, db)): saved.details = json.dumps(details)
        db.commit()
    except Exception:
        db.rollback(); _delete_s3_url(stored); raise
    return {'id': row.id}


def staff_access(lead_id, user, db):
    lead = _get_visible_lead_or_404(lead_id, user, db)
    if user.role not in ('admin', 'sales_rep'): raise HTTPException(403, 'Staff access required')
    if user.role == 'sales_rep' and lead.assigned_to != user.id: raise HTTPException(403, 'Only the assigned rep can manage this move')
    db.query(Lead).filter(Lead.id == lead.id).with_for_update().one()
    access = db.query(PublicMoveAccess).filter_by(lead_id=lead.id).with_for_update().first()
    if not access: raise HTTPException(404, 'This lead has no customer page')
    return lead, access


@router.post('/api/leads/{lead_id}/customer-page/rep-session')
def open_rep_session(lead_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db), response: Response = None):
    _, access = staff_access(lead_id, user, db)
    if access.revoked or access.expires_at <= NOW():
        raise HTTPException(403, 'This move link is revoked or expired.')
    token = secrets.token_urlsafe(32)
    expires_at = min(access.expires_at, NOW() + timedelta(hours=8))
    db.add(PublicMoveSession(token_hash=digest(token), access_id=access.id,
                            expires_at=expires_at, contact_hash=rep_contacts(access, db)[1]))
    db.commit()
    set_move_page_cookie(response, access, token, expires_at, True)
    return {'url': public_url(access, rep=True), 'access_id': access.id,
            'session': token, 'expires_at': expires_at.isoformat() + 'Z'}


@router.get('/api/leads/{lead_id}/customer-page')
def staff_page(lead_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    lead, access = staff_access(lead_id, user, db)
    job = db.get(LeadJob, access.job_id)
    meetings = db.query(WalkthroughRequest).filter_by(lead_id=lead.id).order_by(WalkthroughRequest.created_at.desc()).all()
    pending = db.query(PublicMoveUpload).filter_by(access_id=access.id, synced_at=None).count()
    # The customer link to copy is the short one; its code is saved the first time it is shown.
    made = not access.short_code
    url = short_customer_url(access)
    if made:
        db.commit()
    return {'url': url, 'rep_url': public_url(access, rep=True), 'revoked': access.revoked, 'has_email': bool((lead.email or '').strip()),
            'job_id': job.id, 'company_id': lead.company_id or '',
            'price': str(job.price) if job.price is not None else '', 'cuft': str(lead.volume) if lead.volume is not None else '',
            'published': bool(access.published_at), 'pending_uploads': pending, 'requests': [{**meeting_dict(m), 'rep_name': (db.get(User, m.assigned_to).name if m.assigned_to and db.get(User, m.assigned_to) else '')} for m in meetings]}


@router.post('/api/leads/{lead_id}/customer-page/generate')
def generate_customer_page(lead_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    lead = _get_visible_lead_or_404(lead_id, user, db)
    if user.role not in ('admin', 'sales_rep'):
        raise HTTPException(403, 'Staff access required')
    if user.role == 'sales_rep' and lead.assigned_to != user.id:
        raise HTTPException(403, 'Only the assigned rep can manage this move')

    access = lead_customer_page(db, lead)
    if access is None:
        raise HTTPException(400, 'Create a job for this lead before generating a customer page')
    db.commit()
    return {'url': public_url(access), 'lead_id': lead.id, 'job_id': access.job_id}


def lead_customer_page(db, lead):
    """The lead's customer page: the one it has, or a new one on its first job. None when the lead has no job. Does not
    commit."""
    db.query(Lead).filter(Lead.id == lead.id).with_for_update().one()
    access = db.query(PublicMoveAccess).filter_by(lead_id=lead.id).with_for_update().first()
    if access:
        return access
    job = db.query(LeadJob).filter_by(lead_id=lead.id).order_by(LeadJob.job_order.asc()).first()
    if not job:
        return None
    return create_customer_page_access(db, lead, job, secret_digest(f'generated:{lead.id}:{job.id}'),
                                       digest(f'generated:{lead.id}:{job.id}'))


@router.post('/api/leads/{lead_id}/customer-page/sms')
def send_customer_link(lead_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    lead, access = staff_access(lead_id, user, db)
    return deliver_customer_link_sms(lead, access, db)


@router.post('/api/leads/{lead_id}/customer-page/email')
def email_customer_link(lead_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    lead, access = staff_access(lead_id, user, db)
    if access.revoked or access.expires_at < NOW(): raise HTTPException(400, 'Customer link is inactive')
    if not (lead.email or '').strip(): raise HTTPException(400, 'This lead has no email address')
    return deliver_customer_link_email(lead, access, db)


def customer_link_sms_notice(access):
    if not access.link_sms_sent_at:
        return None
    return {'sent_at': access.link_sms_sent_at.isoformat() + 'Z',
            'phone_last4': access.link_sms_phone_last4 or ''}


def customer_link_email_notice(access):
    if not access.link_email_sent_at:
        return None
    return {'sent_at': access.link_email_sent_at.isoformat() + 'Z', 'email_hint': access.link_email_hint or ''}


def customer_link_message(access):
    """The text sent with the customer page's link (its short link): what the customer can do there."""
    url = short_customer_url(access)
    if CUSTOMER_CAN_EDIT:
        return f'View your move, upload files, add an item list, or request a virtual estimate: {url}'
    return f'View your move and your estimate, and sign online: {url}'


def deliver_customer_link_sms(lead, access, db):
    if access.revoked or access.expires_at < NOW(): raise HTTPException(400, 'Customer link is inactive')
    if not lead.phone: raise HTTPException(400, 'This lead has no phone number')
    company = _company_for(lead, db)
    number = (company.aircall_number_id or '') if company else ''
    if not number and company and company.phone: number = find_number_id(company.phone)
    if not number: raise HTTPException(400, 'Configure an Aircall number for the sending company')
    result = send_sms(to=lead.phone, text=customer_link_message(access), number_id=number, sensitive=True)
    if not result.get('ok'): raise HTTPException(502, 'Could not send SMS. Please retry.')
    access.link_sms_sent_at = NOW()
    access.link_sms_phone_last4 = re.sub(r'\D', '', lead.phone)[-4:]
    db.commit()
    return {'ok': True}


def deliver_customer_link_email(lead, access, db):
    if not lead.email or not lead.email.strip():
        return {'ok': True, 'skipped': True}
    # From the company's own address, the way the verification codes are sent.
    from customer_email_auth import send_company_email
    send_company_email(lead.email, 'Your moving estimate', customer_link_message(access), _company_for(lead, db), lead=lead)
    local, _, domain = lead.email.strip().partition('@')
    access.link_email_sent_at = NOW()
    access.link_email_hint = local[:1] + '***@' + domain
    db.commit()
    return {'ok': True}


class SendCustomerLinkRequest(BaseModel):
    dry_run: bool = False


@router.post('/api/leads/{lead_id}/customer-page/send-link')
def send_customer_page_link(lead_id: str, body: SendCustomerLinkRequest,
                           user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    lead, access = staff_access(lead_id, user, db)
    if access.revoked or access.expires_at < NOW():
        raise HTTPException(400, 'Customer link is inactive')
    message = customer_link_message(access)
    db.commit()  # The short link's code, so the link in the message opens, previewed or sent.
    deliveries = []
    for channel, recipient in [('sms', lead.phone), ('email', lead.email)]:
        if recipient and recipient.strip():
            deliveries.append({'channel': channel, 'recipient': recipient.strip(), 'status': 'preview'})
    if not deliveries:
        raise HTTPException(400, 'This customer has no phone number or email address')
    configured_dry_run = (setting('PUBLIC_MOVE_LINK_DRY_RUN') or 'true').strip().lower() != 'false'
    if configured_dry_run or body.dry_run:
        return {'ok': True, 'dry_run': True, 'message': message, 'deliveries': deliveries}
    for delivery in deliveries:
        try:
            if delivery['channel'] == 'sms':
                send_customer_link(lead_id, user, db)
            else:
                deliver_customer_link_email(lead, access, db)
            delivery['status'] = 'sent'
        except HTTPException as exc:
            delivery.update(status='failed', error=str(exc.detail))
        except Exception:
            delivery.update(status='failed', error='The message provider could not send this message.')
    return {'ok': all(row['status'] == 'sent' for row in deliveries), 'dry_run': False, 'deliveries': deliveries}


class StaffPagePatch(BaseModel):
    company_id: str | None = None
    price: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    cuft: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    publish: bool = False
    revoke: bool | None = None


@router.patch('/api/leads/{lead_id}/customer-page')
def update_page(lead_id: str, body: StaffPagePatch, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from math import ceil
    lead, access = staff_access(lead_id, user, db)
    job = db.get(LeadJob, access.job_id)
    if body.company_id is not None:
        if user.role != 'admin': raise HTTPException(403, 'Only administrators can connect a company')
        if body.company_id not in _get_user_company_ids(user, db): raise HTTPException(403, 'Company not available')
        lead.company_id = body.company_id; job.company_id = body.company_id
    if body.price is not None: job.price = body.price
    if body.cuft is not None: lead.volume = Decimal(ceil(body.cuft))
    if body.publish:
        if job.price is None or lead.volume is None or lead.volume <= 0: raise HTTPException(400, 'Enter price and cubic feet before publishing')
        access.published_price = job.price; access.published_cuft = lead.volume; access.published_at = NOW()
    if body.revoke is not None:
        access.revoked = body.revoke
        db.query(PublicMoveSession).filter_by(access_id=access.id).delete()
        access.otp_hash = None
        rep_verification = db.get(PublicMoveRepVerification, access.id)
        if rep_verification:
            rep_verification.otp_hash = None
    db.commit()
    return {'ok': True}


@router.get('/api/walkthrough-requests')
def staff_requests(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    companies = _get_user_company_ids(user, db)
    # One query: the leads that have meetings (the page lists no other), each with its customer page's job, company
    # and its meetings' reps, newest lead first and each lead's newest meeting first.
    found = (db.query(WalkthroughRequest, Lead, PublicMoveAccess.job_id, LeadJob, Company.name, User.name)
             .join(Lead, Lead.id == WalkthroughRequest.lead_id)
             .join(PublicMoveAccess, PublicMoveAccess.lead_id == Lead.id)
             .outerjoin(LeadJob, LeadJob.id == PublicMoveAccess.job_id)
             .outerjoin(Company, Company.id == Lead.company_id)
             .outerjoin(User, User.id == WalkthroughRequest.assigned_to)
             .filter(or_(Lead.company_id.in_(companies), Lead.company_id.is_(None)))
             .order_by(Lead.created_at.desc(), Lead.id, WalkthroughRequest.created_at.desc())
             .all())
    by_lead = {}
    for meeting, lead, job_id, job, company_name, rep_name in found:
        row = by_lead.get(lead.id)
        if row is None:
            row = by_lead[lead.id] = {
                'lead_id': lead.id, 'name': lead.full_name, 'company_id': lead.company_id or '',
                'phone': lead.phone or '', 'pickup': job.pickup_zip if job else lead.pickup_zip,
                'delivery': job.delivery_zip if job else lead.delivery_zip, 'move_date': job.move_date if job else lead.move_date,
                'company': company_name or 'Unassigned', 'job_id': job_id, 'requests': []}
        row['requests'].append({**meeting_dict(meeting), 'rep_name': rep_name or ''})
    rows = list(by_lead.values())
    return {'items': rows,'companies': [{'id': c.id, 'name': c.name} for c in db.query(Company).filter(Company.id.in_(companies)).all()],
            'reps': [{'id': u.id, 'name': u.name} for u in db.query(User).filter(User.role.in_(['admin', 'sales_rep'])).all()]}


def requested_meeting_count(user, db):
    """The meetings still Requested among the ones the Meetings page shows this user (its companies' leads): the
    number on the side menu's Meetings."""
    companies = _get_user_company_ids(user, db)
    return db.query(func.count(WalkthroughRequest.id)).join(Lead, Lead.id == WalkthroughRequest.lead_id).filter(
        WalkthroughRequest.status == 'requested', or_(Lead.company_id.in_(companies), Lead.company_id.is_(None))).scalar()


def window_count(db, start, exclude=None):
    query = db.query(WalkthroughRequest).filter(
        WalkthroughRequest.status == 'scheduled',
        WalkthroughRequest.scheduled_at > start-timedelta(hours=2),
        WalkthroughRequest.scheduled_at < start+timedelta(hours=2))
    if exclude: query = query.filter(WalkthroughRequest.id != exclude)
    return query.count()


class AvailabilityBody(BaseModel):
    starts: list[datetime] = Field(max_length=60)


@router.post('/api/public-moves/{access_id}/availability')
def meeting_availability(body: AvailabilityBody, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    results = []
    for start in body.starts:
        if start.tzinfo is None: raise HTTPException(400, 'Timezone required')
        utc = start.astimezone(timezone.utc).replace(tzinfo=None)
        results.append(utc > NOW() and window_count(db, utc) < 4)
    return {'available': results}


class ScheduleBody(BaseModel):
    status: Literal['requested', 'scheduled', 'completed', 'cancelled'] | None = None
    assigned_to: str | None = None
    scheduled_at: datetime | None = None


@router.patch('/api/walkthrough-requests/{request_id}')
def schedule(request_id: str, body: ScheduleBody, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    row = db.get(WalkthroughRequest, request_id)
    if not row: raise HTTPException(404, 'Request not found')
    staff_access(row.lead_id, user, db)
    if 'assigned_to' in body.model_fields_set:
        if body.assigned_to:
            rep = db.get(User, body.assigned_to)
            if not rep or rep.role not in ('admin', 'sales_rep'): raise HTTPException(400, 'Choose a valid rep')
            row.assigned_to = rep.id
        else:
            row.assigned_to = None
    if body.scheduled_at:
        if body.scheduled_at.tzinfo is None: raise HTTPException(400, 'Scheduled time must include a timezone')
        row.scheduled_at = body.scheduled_at.astimezone(timezone.utc).replace(tzinfo=None)
    elif not row.scheduled_at:
        stamps = _parse_availability_stamps(row.availability)
        if stamps:
            row.scheduled_at = stamps[0]

    target_status = body.status if body.status is not None else row.status
    if target_status == 'scheduled' and not row.assigned_to:
        raise HTTPException(400, 'Choose a rep before approving')
    if target_status == 'scheduled' and not row.scheduled_at:
        raise HTTPException(400, 'No appointment time available to approve')

    if row.scheduled_at is not None:
        job = db.get(LeadJob, row.job_id)
        _assert_meeting_before_move_date(job, [row.scheduled_at], label='Appointment')

    if target_status in ('requested', 'scheduled'):
        db.query(LeadJob).filter_by(id=row.job_id).with_for_update().one()
        duplicate = db.query(WalkthroughRequest).filter(WalkthroughRequest.job_id == row.job_id, WalkthroughRequest.id != row.id, WalkthroughRequest.status.in_(['requested','scheduled'])).first()
        if duplicate: raise HTTPException(409, 'This job already has an active request')

    if target_status == 'scheduled' and row.status != 'scheduled':
        from routes.liveswitch import ensure_conversation
        conversation = ensure_conversation(row.lead_id, user, db)
        if not conversation.get('participantJoinUrl'):
            raise HTTPException(502, 'LiveSwitch did not return a participant link. Please retry approval.')
        # Serialize capacity checks after LiveSwitch's transaction has completed.
        db.execute(text('SELECT pg_advisory_xact_lock(784321901)'))
        if window_count(db, row.scheduled_at, row.id) >= 4:
            raise HTTPException(409, 'This time window is full. Choose another appointment time.')

    status_changed = row.status != target_status
    row.status = target_status
    db.commit()
    if status_changed:
        # The side menu's Requested count follows.
        from realtime import publish_realtime_event
        publish_realtime_event({'type': 'meetings_changed'})
    return meeting_dict(row)


@router.delete('/api/leads/{lead_id}/customer-page/files/{attachment_id}')
def delete_staff_report_file(lead_id: str, attachment_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _, access = staff_access(lead_id, user, db)
    row = db.query(LeadAttachment).filter_by(id=attachment_id, lead_id=lead_id).with_for_update().first()
    if not row:
        raise HTTPException(404, 'File not found on this lead.')
    row.liveswitch_panel_visible = False
    saved = db.query(LeadLiveSwitch).filter_by(lead_id=lead_id).with_for_update().first()
    if saved:
        details = json.loads(saved.details or '{}')
        if archive_report_for_new_media(details, report_inventory(lead_job_id(lead_id, db), details, db)):
            saved.details = json.dumps(details)
    db.commit()
    return {'ok': True}


class ImportLeadFiles(BaseModel):
    file_ids: list[str] = Field(min_length=1, max_length=1000)


@router.get('/api/leads/{lead_id}/customer-page/importable-files')
def importable_lead_files(lead_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    staff_access(lead_id, user, db)
    rows = db.query(LeadAttachment).filter_by(lead_id=lead_id, liveswitch_panel_visible=False).all()
    return {'files': file_list(rows)}


@router.post('/api/leads/{lead_id}/customer-page/import-files')
def import_lead_files(lead_id: str, body: ImportLeadFiles, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from report_files import validate_report_media
    staff_access(lead_id, user, db)
    rows = db.query(LeadAttachment).filter(LeadAttachment.lead_id == lead_id, LeadAttachment.id.in_(body.file_ids)).with_for_update().all()
    if {row.id for row in rows} != set(body.file_ids):
        raise HTTPException(404, 'Some selected files are no longer on this lead.')
    for row in rows:
        validate_report_media(row)
    for row in rows:
        row.liveswitch_panel_visible = True
        row.report_deleted_at = None
    saved = db.query(LeadLiveSwitch).filter_by(lead_id=lead_id).with_for_update().first()
    if saved:
        details = json.loads(saved.details or '{}')
        if archive_report_for_new_media(details, report_inventory(lead_job_id(lead_id, db), details, db)): saved.details = json.dumps(details)
    db.commit()
    return {'files': file_list(rows)}


@router.get('/api/leads/{lead_id}/customer-page/file-preview/{attachment_id}')
def staff_file_preview(lead_id: str, attachment_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _, access = staff_access(lead_id, user, db)
    return preview_report_file(access, attachment_id, db, all_lead=True, include_removed=True)


@router.get('/api/leads/{lead_id}/customer-page/file-download/{attachment_id}')
def staff_file_download(lead_id: str, attachment_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _, access = staff_access(lead_id, user, db)
    return preview_report_file(access, attachment_id, db, download=True, all_lead=True, include_removed=True)


class ImportChatFilesRequest(BaseModel):
    conversation: int = Field(default=0, ge=0)
    cursor: dict | None = None
    links: list[str] | None = None  # Only the chat's files with these links (chat_report); without it, all of them.


@router.post('/api/leads/{lead_id}/customer-page/import-chat-files')
def import_chat_files(lead_id: str, body: ImportChatFilesRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from db import conversations_table
    from boto3.dynamodb.conditions import Key
    from meta_attachment_archiver import MAX_IMPORT_BYTES, _attachment_url, archive_meta_attachments
    lead, access = staff_access(lead_id, user, db)
    # The lead's chats: its ids (facebook_user_id, instagram_user_id), each one's Messenger and Instagram messages.
    conversations = set()
    if lead.company and lead.company.facebook_page_id:
        for meta_id in {lead.facebook_user_id, lead.instagram_user_id} - {None, ''}:
            for channel in ('messenger', 'instagram'):
                conversations.add((channel, meta_id, lead.company.facebook_page_id))
    conversations = sorted(conversations)
    if body.conversation >= len(conversations):
        return {'done': True, 'imported': 0, 'failed': 0}
    channel, client, page = conversations[body.conversation]
    params = {'KeyConditionExpression': Key('user_id').eq(client), 'Limit': 1}
    if body.cursor:
        if body.cursor.get('user_id') != client:
            raise HTTPException(400, 'Invalid chat cursor')
        params['ExclusiveStartKey'] = body.cursor
    response = conversations_table.query(**params)
    imported = failed = 0
    files = {}  # Each imported file's link and id.
    for message in response.get('Items', []):
        if str(message.get('page_id', '')) != page or message.get('platform', 'messenger') != channel:
            continue
        message_id = str(message.get('message_id') or '')
        attachments = message.get('attachments') or []
        if not message_id or not isinstance(attachments, list):
            continue
        if body.links is not None:  # A file not asked for keeps its place: a file's id has its place in the message.
            attachments = [item if _attachment_url(item) in body.links else {} for item in attachments]
        existing = db.query(LeadAttachment).filter_by(lead_id=lead_id, external_source='meta_s3').all()
        expected = sum(1 for index, item in enumerate(attachments) if _attachment_url(item)  # Not a shared location: no file.
                       and not any(row.source_external_id == f'{message_id}:{index}' for row in existing))
        imported += archive_meta_attachments(db, lead_id, channel, message_id, attachments, max_bytes=MAX_IMPORT_BYTES)
        db.flush()
        links = {f'{message_id}:{index}': _attachment_url(item) for index, item in enumerate(attachments) if _attachment_url(item)}
        for row in db.query(LeadAttachment).filter(LeadAttachment.lead_id == lead_id, LeadAttachment.external_source == 'meta_s3', LeadAttachment.source_external_id.in_(list(links))).all():
            row.liveswitch_panel_visible = True
            files[links[row.source_external_id]] = row.id
        if imported:
            saved = db.query(LeadLiveSwitch).filter_by(lead_id=lead_id).with_for_update().first()
            if saved:
                details = json.loads(saved.details or '{}')
                if archive_report_for_new_media(details, report_inventory(lead_job_id(lead_id, db), details, db)): saved.details = json.dumps(details)
        db.commit()
        failed += max(0, expected - imported)
    cursor = response.get('LastEvaluatedKey')
    next_conversation = body.conversation if cursor else body.conversation + 1
    return {'done': next_conversation >= len(conversations), 'conversation': next_conversation,
            'cursor': cursor, 'imported': imported, 'failed': failed, 'files': files}


class ChatReportRequest(BaseModel):
    """files: the links of the chat's files to make the report of, as they came with the customer's messages. All of the
    report's files each time, not only the new ones. The limits keep the queued message under SQS's 256 KB."""
    files: list[Annotated[str, Field(min_length=1, max_length=1200)]] | None = Field(default=None, min_length=1, max_length=200)


@router.post('/api/leads/{lead_id}/customer-page/chat-report', status_code=202)
def chat_report(lead_id: str, body: ChatReportRequest | None = None, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """For the chat, when the customer has sent all their files: Import from chat, then the inventory report, both in the
    background worker (public_move_sync_handler), so the caller waits for nothing: it gets an id to ask chat_report_status
    with. With files, only those of the chat's files are imported and in the report; without, all of them.
    Not for a booked or signed lead: a new report changes its price."""
    from models import ChatReport
    from price_validity import is_booked
    from routes.leads import _has_signed_estimate
    lead = _get_visible_lead_or_404(lead_id, user, db)
    if is_booked(lead.status) or _has_signed_estimate(lead.id, db):
        raise HTTPException(409, 'This lead is booked or has a signed estimate, so no new report is made.')
    queue_url = os.getenv('PUBLIC_MOVE_SYNC_QUEUE_URL', '').strip()
    if not queue_url:
        raise HTTPException(503, 'Report worker is not configured.')
    generate_customer_page(lead.id, user, db)
    run = ChatReport(lead_id=lead.id)
    db.add(run)
    db.commit()
    boto3.client('sqs').send_message(QueueUrl=queue_url, MessageBody=json.dumps(
        {'chat_report': lead.id, 'actor_id': user.id, 'run_id': run.id, 'files': body.files if body else None}))
    return {'id': run.id, 'status': 'running'}


@router.get('/api/leads/{lead_id}/customer-page/chat-report/{run_id}')
def chat_report_status(lead_id: str, run_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Whether the chat's report is done: running, completed (its items are in the CRM), or failed, with why.
    missing_files: how many of the chat's files could not be imported; the report is made of the others."""
    from models import ChatReport
    lead = _get_visible_lead_or_404(lead_id, user, db)
    run = db.query(ChatReport).filter_by(id=run_id, lead_id=lead.id).first()
    if not run:
        raise HTTPException(404, 'Report not found')
    saved = db.get(LeadLiveSwitch, lead.id) if run.step == 'report' else None
    report = json.loads(saved.details or '{}') if saved else {}
    report_id = report.get('last_spark_id')
    error = ''
    if report_id and report.get('spark_extracted_id') == report_id:
        return {'id': run.id, 'status': 'completed', 'error': '', 'missing_files': run.missing_files}
    if run.step == 'no_files':
        error = "The chat's files could not be imported." if run.missing_files else 'The chat has no files.'
    elif run.step == 'report' and not report_id:
        error = "The lead's files changed after this call, so its report was stopped."
    elif run.step == 'failed' or report.get('last_spark_status') in ('failed', 'cancelled'):
        error = 'The report could not be made.'
    elif report.get('report_check_timed_out') or run.created_at < datetime.utcnow() - timedelta(hours=1):
        error = 'The report took too long.'
    return {'id': run.id, 'status': 'failed' if error else 'running', 'error': error, 'missing_files': run.missing_files}


@router.get('/api/leads/{lead_id}/customer-page/media')
def staff_media(lead_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _, access = staff_access(lead_id, user, db)
    return {'files': file_list(active_report_files(access, db))}


@router.get('/api/leads/{lead_id}/customer-page/sync-status')
def file_sync_status(lead_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _, access = staff_access(lead_id, user, db)
    result = sync_status(access.id, db)
    rows = move_files(access, db, all_lead=True, include_removed=True)
    result['editable_files'] = file_list(active_report_files(access, db))
    removed_ids = {row.id for row in rows if row.report_deleted_at is not None}
    conversation = db.get(LeadLiveSwitch, lead_id)
    details = json.loads(conversation.details or '{}') if conversation else {}
    result['report_file_ids'] = [file['id'] for file in details.get('report_files', []) if file['id'] not in removed_ids]
    return result


@router.post('/api/leads/{lead_id}/customer-page/sync-files', status_code=202)
def sync_files(lead_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    lead, access = staff_access(lead_id, user, db)
    return queue_files(access.id, db, actor_id=user.id)


@router.post('/api/leads/{lead_id}/customer-page/liveswitch-files')
def list_missing_liveswitch_files(lead_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    staff_access(lead_id, user, db)
    saved = db.get(LeadLiveSwitch, lead_id)
    conversation_id = json.loads(saved.details or '{}').get('id') if saved else None
    if not conversation_id:
        raise HTTPException(409, 'Open a LiveSwitch conversation first.')
    from liveswitch_manual_import import missing_recordings
    return missing_recordings(lead_id, conversation_id, db)




@router.get('/api/leads/{lead_id}/jobs/{job_id}/stop-types')
def get_stop_types(lead_id: str, job_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from routes.leads import _get_job_or_404
    job = _get_job_or_404(lead_id, job_id, user, db)
    _, stops, _ = _read_job_route(db, job)
    existing = json.loads(job.stop_types or '[]')
    return {'stops': [{'address': address, 'type': existing[i].get('type') if i < len(existing) and existing[i].get('address') == address else None} for i,address in enumerate(stops)]}


class StopTypesBody(BaseModel):
    stops: list[Stop] = Field(max_length=20)


@router.put('/api/leads/{lead_id}/jobs/{job_id}/stop-types')
def save_stop_types(lead_id: str, job_id: str, body: StopTypesBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from routes.leads import _get_job_or_404, _ensure_not_dispatch_write
    _ensure_not_dispatch_write(user)
    job = _get_job_or_404(lead_id, job_id, user, db)
    _, stops, _ = _read_job_route(db, job)
    if [stop.address for stop in body.stops] != stops: raise HTTPException(409, 'Save the job addresses first, then reload the stop types.')
    job.stop_types = json.dumps([stop.model_dump() for stop in body.stops])
    from extra_stops import sync_charges as sync_extra_stops
    from pricing_save import attempt_pricing
    lead = db.get(Lead,lead_id)
    pricing_error = attempt_pricing(lead,job,db,lambda: sync_extra_stops(lead,job,db))
    db.commit()
    return {'ok': True, 'pricing_error': pricing_error}

class PrepareUpload(BaseModel):
    request_id: str = Field(min_length=8, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    size: int = Field(gt=0)
    content_type: str = Field(default='application/octet-stream', max_length=120)


@router.post('/api/public-moves/{access_id}/prepare-upload')
def prepare_upload(body: PrepareUpload, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    db.query(PublicMoveAccess).filter_by(id=access.id).with_for_update().one()
    completed = db.query(PublicMoveUpload).filter_by(access_id=access.id, request_id=body.request_id).first()
    if completed: return {'completed': True, 'id': completed.attachment_id}
    pending = db.query(PublicMovePendingUpload).filter_by(access_id=access.id, request_id=body.request_id).first()
    count, size = db.query(func.count(LeadAttachment.id), func.coalesce(func.sum(LeadAttachment.file_size), 0)).join(PublicMoveUpload, LeadAttachment.id == PublicMoveUpload.attachment_id).filter(PublicMoveUpload.access_id == access.id).one()
    pending_count, pending_size = db.query(func.count(PublicMovePendingUpload.id), func.coalesce(func.sum(PublicMovePendingUpload.file_size), 0)).filter(PublicMovePendingUpload.access_id == access.id, PublicMovePendingUpload.expires_at > NOW(), PublicMovePendingUpload.request_id != body.request_id).one()
    if count+pending_count >= 200: raise HTTPException(400, 'The upload limit for this move has been reached.')
    if pending and (pending.file_size != body.size or pending.content_type != body.content_type or pending.file_name != _safe_attachment_name(body.name)):
        raise HTTPException(409, 'Upload ID was already used for a different file')
    if not pending:
        pending = PublicMovePendingUpload(access_id=access.id,request_id=body.request_id,object_key=f'public-pending/{access.id}/{uuid4()}',file_name=_safe_attachment_name(body.name),content_type=body.content_type,file_size=body.size)
        db.add(pending)
    pending.expires_at = NOW()+timedelta(minutes=15)
    bucket = os.getenv('ATTACHMENTS_BUCKET', '')
    if not bucket: raise HTTPException(503, 'Upload storage is unavailable')
    signed = boto3.client('s3').generate_presigned_post(Bucket=bucket,Key=pending.object_key,Fields={'Content-Type':body.content_type},
        Conditions=[{'Content-Type':body.content_type},['content-length-range',1,body.size]],ExpiresIn=600)
    db.commit()
    return {'completed':False,'upload':signed}


class FinishUpload(BaseModel):
    request_id: str = Field(min_length=8,max_length=64)


@router.post('/api/public-moves/{access_id}/finish-upload')
def finish_upload(body: FinishUpload, background_tasks: BackgroundTasks, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    db.query(PublicMoveAccess).filter_by(id=access.id).with_for_update().one()
    done = db.query(PublicMoveUpload).filter_by(access_id=access.id,request_id=body.request_id).first()
    if done: return {'id':done.attachment_id}
    pending = db.query(PublicMovePendingUpload).filter_by(access_id=access.id,request_id=body.request_id).first()
    if not pending or pending.expires_at < NOW(): raise HTTPException(400,'Upload expired. Please try again.')
    bucket = os.getenv('ATTACHMENTS_BUCKET',''); s3=boto3.client('s3')
    try:
        obj=s3.head_object(Bucket=bucket,Key=pending.object_key)
        if obj['ContentLength'] != pending.file_size: raise ValueError('size')
    except ValueError as exc:
        s3.delete_object(Bucket=bucket,Key=pending.object_key)
        raise HTTPException(400,'File content does not match its expected size.') from exc
    except Exception as exc:
        raise HTTPException(502,'The uploaded file could not be verified. Please retry.') from exc
    destination=f'leads/{access.lead_id}/jobs/{access.job_id}/public_move/{uuid4()}/{pending.file_name}'
    s3.copy({'Bucket':bucket,'Key':pending.object_key},bucket,destination,ExtraArgs={'ServerSideEncryption':'AES256'})
    stored=f's3://{bucket}/{destination}'
    row=LeadAttachment(lead_id=access.lead_id,job_id=access.job_id,file_name=pending.file_name,content_type=pending.content_type,file_size=pending.file_size,file_blob=b'',external_url=stored,is_external_link=True,external_source='public_move_s3',uploaded_by=None)
    row.liveswitch_panel_visible = True
    temporary_key=pending.object_key
    try:
        db.add(row);db.flush();db.add(PublicMoveUpload(attachment_id=row.id,access_id=access.id,request_id=body.request_id));db.delete(pending)
        saved = db.query(LeadLiveSwitch).filter_by(lead_id=access.lead_id).with_for_update().first()
        if saved:
            details = json.loads(saved.details or '{}')
            if archive_report_for_new_media(details, report_inventory(lead_job_id(access.lead_id, db), details, db)): saved.details = json.dumps(details)
        db.commit()
    except Exception:
        db.rollback();_delete_s3_url(stored);raise
    try: s3.delete_object(Bucket=bucket,Key=temporary_key)
    except Exception: pass  # Bucket lifecycle removes abandoned staging objects.
    return {'id':row.id}


class QuestionImagesRequest(BaseModel):
    # Match the inventory row limit so opening a large list needs one lookup.
    names: list[str] = Field(max_length=60000)


@router.post('/api/public-moves/{access_id}/question-images')
def customer_question_images(body: QuestionImagesRequest, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db)):
    from report_question_images import question_images
    lead_id = access.lead_id
    conversation = db.query(LeadLiveSwitch).filter_by(lead_id=lead_id).first()
    if not conversation:
        return {'images': {}}
    original = conversation.details
    details = json.loads(original or '{}')
    if details.get('last_spark_status') != 'completed':
        return {'images': {}}
    # Return the connection before waiting on LiveSwitch. Photos must not lock
    # inventory edits or hold a database connection during the network request.
    db.rollback()
    try:
        images = question_images(details, body.names)
    except Exception as exc:
        db.rollback()
        raise HTTPException(502, 'Reference photos are temporarily unavailable. You can still answer the question.') from exc
    # Cache only if nothing changed while fetching; never overwrite newer
    # inventory answers or a newly selected report with our old snapshot.
    db.query(LeadLiveSwitch).filter(
        LeadLiveSwitch.lead_id == lead_id,
        LeadLiveSwitch.details == original,
    ).update({'details': json.dumps(details)}, synchronize_session=False)
    db.commit()
    return {'images': images}


class ItemAnswerInput(BaseModel):
    report_id: str
    question_id: str
    answer_id: str
    acknowledged: bool = False
    pending: bool = False
    selected_items: list[str] = Field(default_factory=list, max_length=10000)


@router.post('/api/public-moves/{access_id}/item-answer')
def save_item_answer(body: ItemAnswerInput, access: PublicMoveAccess = Depends(verified), db: Session = Depends(get_db), compact: bool = False, request: Request = None):
    from inventory_questions import questions
    from routes.liveswitch import apply_spark_results_to_lead
    saved = db.query(LeadLiveSwitch).filter_by(lead_id=access.lead_id).with_for_update().first()
    state = json.loads(saved.details or '{}') if saved else {}
    if state.get('last_spark_id') != body.report_id or state.get('last_spark_status') != 'completed':
        raise HTTPException(409, 'Your inventory report changed. Refresh before answering.')
    lead = db.get(Lead, access.lead_id)
    company = _company_for(lead, db)
    current_questions = questions(company, state, db, _inventory_rows(access.job_id, db))
    question = next((q for q in current_questions if q['id'] == body.question_id), None)
    if not question: raise HTTPException(409, 'This question changed. Refresh before answering.')
    option = next((a for a in question['answers'] if a['id'] == body.answer_id), None)
    if not option: raise HTTPException(400, 'Choose an available answer')
    selected_items = []
    if question.get('all_items') and option['action'] != 'none':
        available = {item['id'] for item in question['items']}
        selected_items = list(dict.fromkeys(body.selected_items))
        if not set(selected_items).issubset(available):
            raise HTTPException(400, 'Select items from your current inventory')
        if not selected_items and not body.pending:
            raise HTTPException(400, 'Select the items this answer applies to')
    if option.get('acknowledge') and not body.acknowledged and not body.pending: raise HTTPException(400, 'Please acknowledge the item instructions')
    pending = bool((option.get('acknowledge') and not body.acknowledged)
                   or (question.get('all_items') and option['action'] != 'none' and not selected_items))
    # Expand legacy group answers before saving an individual unit.
    state['report_question_answers'] = {q['id']: q['saved'] for q in current_questions if q.get('saved')}
    valid_ids = {q['id'] for q in current_questions}
    state['report_question_answers'] = {k: v for k, v in state.get('report_question_answers', {}).items() if k in valid_ids}
    state['report_question_answers'][question['id']] = {'answer_id': option['id'],
        'name': question['name'], 'room': question['room'], 'question': question['question'], 'answer': option['label'],
        'acknowledged': body.acknowledged, 'pending': pending, 'action': 'pending' if pending else option['action'], 'notice': option['notice'],
        'answered_at': NOW().isoformat() + 'Z'}
    if question.get('all_items'):
        state['report_question_answers'][question['id']]['selected_items'] = selected_items
        state['report_question_answers'][question['id']]['selected_item_labels'] = [
            f"{item['label']} - {item['room']}" if item['room'] else item['label']
            for item in question['items'] if item['id'] in selected_items]
    # Only recalculate the volume and price if what ships actually changes; the units an answer takes off are
    # recorded on the inventory rows. Pending acknowledgments and informational answers still save immediately.
    from inventory_questions import apply_answers
    inventory_changed = apply_answers(company, state, access.job_id, db)
    saved.details = json.dumps(state)
    db.commit()
    if not inventory_changed:
        # The customer page updates itself from this response; staff report views still hear about it.
        from realtime import publish_report_update
        publish_report_update(lead.id)
        return _item_answer_delta(access, lead, company, db, False, is_rep_request(access, request)) if compact else details(access, db)
    result = apply_spark_results_to_lead(lead.id, state.get('last_spark_share_url', ''), db,
        expected_report_id=body.report_id, use_snapshot=True)
    if not result.get('ok'): raise HTTPException(502, result.get('detail', 'Could not update the estimate'))
    return _item_answer_delta(access, lead, company, db, True, is_rep_request(access, request)) if compact else details(access, db)
