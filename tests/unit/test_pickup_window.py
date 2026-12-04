"""The pickup window: its end is set on the job, and any change of the move date clears it back to the default."""
import os
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


@pytest.fixture
def db():
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import Session
    from models import Base, Lead, LeadJob
    import estimate_approval
    hook = estimate_approval._clear_changed_approvals
    hooked = event.contains(Session, 'before_flush', hook)
    if hooked:
        event.remove(Session, 'before_flush', hook)
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Lead(id='l1', number=1, full_name='Leah', status='quoted'))
        session.flush()
        session.add(LeadJob(id='j1', lead_id='l1', job_order=1, move_date='2027-01-15', pickup_window_end=date(2027, 1, 18)))
        session.commit()
        yield session
    engine.dispose()
    if hooked:
        event.listen(Session, 'before_flush', hook)


def test_a_new_move_date_clears_the_end(db):
    from models import LeadJob
    job = db.get(LeadJob, 'j1')
    job.move_date = '2027-01-15'
    db.commit()
    assert db.get(LeadJob, 'j1').pickup_window_end == date(2027, 1, 18)
    job = db.get(LeadJob, 'j1')
    job.move_date = '2027-01-20'
    db.commit()
    assert db.get(LeadJob, 'j1').pickup_window_end is None


def test_the_end_is_checked_against_the_move_date():
    from fastapi import HTTPException
    from routes.leads import pickup_window_end
    assert pickup_window_end('2027-01-15', '2027-01-18') == date(2027, 1, 18)
    assert pickup_window_end('2027-01-15', '') is None
    with pytest.raises(HTTPException):
        pickup_window_end('2027-01-15', '2027-01-14')
    with pytest.raises(HTTPException):
        pickup_window_end('', '2027-01-14')
