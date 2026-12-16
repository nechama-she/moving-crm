"""The rep page estimate's alert when the move day is marked Full on the dispatch calendar of the company doing the job."""
import ast
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')
BACKEND = Path(__file__).resolve().parents[2] / 'backend'
ACCESS = str(uuid4())
PATH = f'/api/public-moves/{ACCESS}/estimate-signatures'


@pytest.fixture
def page(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool
    from models import Base, Company, DispatchCalendarDay, Lead, LeadJob, PublicMoveAccess, PublicMoveSession, User
    from public_move_security import contact_fingerprint, digest, link_token
    from routes import public_moves as mod
    # The estimate itself is built as always; here only what comes with it.
    monkeypatch.setattr(mod, '_prepared_estimate', lambda access, db, body, job: {'id': 'estimate', 'signed': False, 'approved': False})
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = Session(engine)
    db.add_all([Company(id='co', name='Gorilla Haulers'), Company(id='sub', name='Sub Movers'),
                User(id='admin', name='A', email='a@example.com', password_hash='x', role='admin')])
    db.add(Lead(id='lead', full_name='Dana K', phone='+12405707987', company_id='co'))
    db.flush()
    db.add(LeadJob(id='job', lead_id='lead', job_order=1, company_id='co', move_date='2026-12-22'))
    db.add(DispatchCalendarDay(company_id='co', day_date=date(2026, 12, 22), is_full=True, updated_by='admin'))
    db.add(DispatchCalendarDay(company_id='co', day_date=date(2026, 12, 23), is_full=False, note='Half', updated_by='admin'))
    db.flush()
    access = PublicMoveAccess(id=ACCESS, lead_id='lead', job_id='job', key_hash='k', request_hash='r',
                              token_hash=digest(link_token(ACCESS)), expires_at=datetime.utcnow() + timedelta(days=1))
    db.add(access)
    db.commit()
    pages = {}
    for rep in (False, True):
        token = str(uuid4())
        fingerprint = mod.rep_contacts(access, db)[1] if rep else contact_fingerprint(db.get(Lead, 'lead'))
        db.add(PublicMoveSession(token_hash=digest(token), access_id=ACCESS, expires_at=datetime.utcnow() + timedelta(hours=1),
                                 contact_hash=fingerprint))
        pages[rep] = {'x-public-link': mod.rep_link_token(access) if rep else link_token(ACCESS), 'x-public-session': token}
    db.commit()
    # The app's own login check in front of the routes, as main.py has it.
    source = ast.parse((BACKEND / 'main.py').read_text(encoding='utf-8'))
    auth = next(node for node in source.body if getattr(node, 'name', '') == 'enforce_authentication')
    scope = {'Request': Request, 're': re, 'HTTPException': HTTPException, 'PUBLIC_PATHS': set()}
    exec(compile(ast.Module(body=[auth], type_ignores=[]), '<global-auth>', 'exec'), scope)
    app = FastAPI(dependencies=[Depends(scope['enforce_authentication'])])
    app.include_router(mod.router)
    app.dependency_overrides[mod.get_db] = lambda: db
    with TestClient(app) as client:
        yield client, db, pages
    db.close()
    engine.dispose()


def test_the_estimate_opens_with_its_full_move_day_on_the_rep_page_only(page):
    client, db, pages = page
    from models import LeadJob
    customer, rep = pages[False], pages[True]
    estimate = {'id': 'estimate', 'signed': False, 'approved': False}
    full = {**estimate, 'full_day': {'day': 'Tue, Dec 22, 2026', 'company': 'Gorilla Haulers'}}
    assert client.post(PATH, headers=rep, json={}).json() == full
    # The customer isn't told anything.
    assert client.post(PATH, headers=customer, json={}).json() == estimate
    job = db.get(LeadJob, 'job')
    job.move_date = '2026-12-23'  # a note only, not Full
    db.commit()
    assert client.post(PATH, headers=rep, json={}).json() == estimate
    job.move_date, job.dispatch_company_id = '2026-12-22', 'sub'  # done by another company: its calendar
    db.commit()
    assert client.post(PATH, headers=rep, json={}).json() == estimate
    db.add(__import__('models').DispatchCalendarDay(company_id='sub', day_date=date(2026, 12, 22), is_full=True, updated_by='admin'))
    db.commit()
    assert client.post(PATH, headers=rep, json={}).json() == {**estimate, 'full_day': {'day': 'Tue, Dec 22, 2026', 'company': 'Sub Movers'}}
    job.move_date = ''
    db.commit()
    assert client.post(PATH, headers=rep, json={}).json() == estimate
