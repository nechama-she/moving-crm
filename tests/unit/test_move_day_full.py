"""The move day marked Full on the dispatch calendar of the company doing the job: the estimate shows it each time it
opens, and booking on it needs an admin's, or the lead's dispatch user's, approval."""
import os
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


@pytest.fixture
def db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from models import Base, Company, DispatchCalendarDay, Lead, LeadJob, PublicMoveAccess, User, UserCompany
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    session = Session(engine)
    session.add_all([Company(id='co', name='Movers 95'), Company(id='sub', name='Sub')])
    for role, uid in (('admin', 'admin'), ('sales_rep', 'rep'), ('dispatch', 'wilson'), ('dispatch', 'other')):
        session.add(User(id=uid, name=uid, email=f'{uid}@example.com', password_hash='x', role=role))
    session.flush()
    for uid in ('admin', 'rep', 'wilson', 'other'):
        session.add(UserCompany(user_id=uid, company_id='co'))
    session.add(Lead(id='lead', full_name='A', company_id='co', assigned_to='wilson'))
    session.flush()
    session.add(LeadJob(id='job', lead_id='lead', job_order=1, company_id='co', move_date='2026-12-22'))
    session.add(DispatchCalendarDay(company_id='co', day_date=date(2026, 12, 22), is_full=True, updated_by='admin'))
    session.add(DispatchCalendarDay(company_id='co', day_date=date(2026, 12, 23), is_full=False, note='Half', updated_by='admin'))
    session.flush()
    session.add(PublicMoveAccess(id='access', lead_id='lead', job_id='job', key_hash='k', request_hash='r', token_hash='t',
                                 expires_at=__import__('datetime').datetime(2030, 1, 1)))
    session.commit()
    yield session
    session.close()
    engine.dispose()


def test_move_day_full(db):
    from models import LeadJob
    from routes.public_moves import move_day_full
    access = SimpleNamespace(job_id='job')
    assert move_day_full(access, db) == {'full': True, 'day': 'Tue, Dec 22, 2026', 'company': 'Movers 95', 'approved': False}
    job = db.get(LeadJob, 'job')
    job.move_date = '2026-12-23'  # a note only, not Full
    assert move_day_full(access, db)['full'] is False
    job.move_date, job.dispatch_company_id = '2026-12-22', 'sub'  # done by another company: its calendar
    assert move_day_full(access, db)['full'] is False
    job.move_date, job.dispatch_company_id = '', None
    assert move_day_full(access, db) == {'full': False, 'day': '', 'company': '', 'approved': False}


def test_who_can_approve_booking_on_a_full_day(db):
    from fastapi import HTTPException
    from models import LeadJob, User
    from routes.public_moves import approve_full_day, move_day_full, _full_day_blocks
    job = db.get(LeadJob, 'job')
    assert _full_day_blocks(job, db) == date(2026, 12, 22)
    # The rep can't; a dispatch user the lead isn't assigned to can't open it at all.
    db.get(User, 'rep')
    db.get(__import__('models').Lead, 'lead').assigned_to = 'rep'
    db.commit()
    with pytest.raises(HTTPException) as refused:
        approve_full_day('access', db.get(User, 'rep'), db)
    assert refused.value.status_code == 403
    db.rollback()
    with pytest.raises(HTTPException) as refused:
        approve_full_day('access', db.get(User, 'other'), db)
    assert refused.value.status_code == 403
    db.rollback()
    # The dispatch user the lead is assigned to can.
    db.get(__import__('models').Lead, 'lead').assigned_to = 'wilson'
    db.commit()
    assert approve_full_day('access', db.get(User, 'wilson'), db) == {'approved': True}
    assert _full_day_blocks(job, db) is None
    assert move_day_full(SimpleNamespace(job_id='job'), db)['approved'] is True
    assert job.full_day_approved_by == 'wilson'
    # A new move day needs a new approval.
    db.add(__import__('models').DispatchCalendarDay(company_id='co', day_date=date(2026, 12, 24), is_full=True, updated_by='admin'))
    job.move_date = '2026-12-24'
    db.commit()
    assert _full_day_blocks(job, db) == date(2026, 12, 24)
    # An admin can approve any lead.
    assert approve_full_day('access', db.get(User, 'admin'), db) == {'approved': True}
    assert _full_day_blocks(job, db) is None
