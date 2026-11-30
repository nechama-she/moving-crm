"""The leads search finds a lead by any of its ids, pasted whole: the lead's own, its Facebook id, and its jobs'."""
import os
import sys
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
    from models import Base, Company, Lead, LeadJob
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Company(id='c', name='Gorilla Haulers'))
        session.add_all([
            Lead(id='lead-1', full_name='Josie Green', company_id='c', smartmoving_id='sm-1', facebook_user_id='fb-1'),
            Lead(id='lead-2', full_name='Other Person', company_id='c'),
        ])
        session.add(LeadJob(id='job-1', lead_id='lead-1', company_id='c', smartmoving_job_id='smjob-1'))
        session.commit()
        yield session
    engine.dispose()


def found(db, text):
    from routes.leads import get_leads
    admin = SimpleNamespace(id='admin', role='admin')
    result = get_leads(overview_month='', limit=50, offset=0, search=text, status='', company_id='', assigned_to='',
                       sort_by='created_time', sort_dir='desc', user=admin, db=db)
    return [item['id'] for item in result['items']]


@pytest.mark.parametrize('text', ['lead-1', 'fb-1', 'job-1', '  job-1  '])
def test_any_id_finds_its_lead(db, text):
    assert found(db, text) == ['lead-1']


def test_a_part_of_an_id_does_not_match(db):
    assert found(db, 'job') == []
