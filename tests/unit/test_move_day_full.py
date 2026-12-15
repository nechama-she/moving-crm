"""Sign estimate asks whether the job's move day is marked Full on the dispatch calendar of the company doing the job."""
import os
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


def test_move_day_full():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from models import Base, Company, DispatchCalendarDay, Lead, LeadJob, User
    from routes.public_moves import move_day_full
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all([Company(id='co', name='Movers 95'), Company(id='sub', name='Sub'),
                    User(id='admin', name='A', email='a@example.com', password_hash='x', role='admin')])
        db.flush()
        db.add(Lead(id='lead', full_name='A', company_id='co'))
        db.flush()
        db.add(LeadJob(id='job', lead_id='lead', job_order=1, company_id='co', move_date='2026-12-22'))
        db.add(DispatchCalendarDay(company_id='co', day_date=date(2026, 12, 22), is_full=True, updated_by='admin'))
        db.add(DispatchCalendarDay(company_id='co', day_date=date(2026, 12, 23), is_full=False, note='Half', updated_by='admin'))
        db.commit()
        access = SimpleNamespace(job_id='job')
        assert move_day_full(access, db) == {'full': True, 'day': 'Tue, Dec 22, 2026', 'company': 'Movers 95'}
        job = db.get(LeadJob, 'job')
        job.move_date = '2026-12-23'  # a note only, not Full
        assert move_day_full(access, db)['full'] is False
        job.move_date, job.dispatch_company_id = '2026-12-22', 'sub'  # done by another company: its calendar
        assert move_day_full(access, db)['full'] is False
        job.move_date, job.dispatch_company_id = '', None
        assert move_day_full(access, db) == {'full': False, 'day': '', 'company': ''}
    engine.dispose()
