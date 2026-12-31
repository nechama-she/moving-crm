"""A rep's customer calls the company's main line: a call task on the lead, at priority 10 (Call Request)."""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')

MAIN, REP = '3015550000', '2405551111'
CALLED_AT = 1798747560  # Dec 31, 2026, 3:06 PM in New York


@pytest.fixture
def db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from models import Base, Company, Lead, Task, User
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all([
            Company(id='c1', name='Gorilla Haulers', phone='(301) 555-0000', timezone='America/New_York'),
            User(id='rep', name='Eli', email='eli@example.com', role='sales_rep', password_hash='x', phone='+12405551111'),
            Lead(id='l1', full_name='Ann', phone='7035550001', company_id='c1', assigned_to='rep', status='New', priority=0),
            Task(id='auto', lead_id='l1', title='Morning call', automatic_key='priority0:call:1', task_type='call'),
        ])
        session.commit()
        yield session
    engine.dispose()


def called(db, number=MAIN, at=CALLED_AT, answered=False, direction='inbound'):
    import message_stream_handler as stream
    item = {'message_id': str(at), 'timestamp': at, 'phone_number': '+17035550001', 'company_number': '+1' + number,
            'direction': direction, 'answered': answered, 'lead_id': 'l1'}
    stream._add_main_line_task(db, 'l1', number, item)
    db.commit()
    from models import Lead, Task
    tasks = db.query(Task).filter(Task.automatic_key.is_(None)).order_by(Task.due_at).all()
    return db.get(Lead, 'l1').priority, tasks, bool(db.info.pop('followup_tasks_changed', False))


def test_a_call_to_the_main_line_adds_one_task_at_call_request(db):
    from models import Task
    priority, tasks, changed = called(db)
    assert (priority, len(tasks), changed) == (10, 1, True)
    task = tasks[0]
    assert (task.title, task.task_type, task.status, task.due_date) == ('Client called the company main line', 'call', 'open', '2026-12-31')
    assert task.notes == 'Called Gorilla Haulers on Dec 31, 3:06 PM EST. Not answered.'
    assert db.get(Task, 'auto').status == 'done'  # Priority 0's own follow-ups close, as whenever a lead leaves it.
    # The same call sent again changes nothing; another call is added to the open task.
    assert called(db)[2] is False
    _, tasks, _ = called(db, at=CALLED_AT + 600, answered=True)
    assert len(tasks) == 1 and tasks[0].notes.splitlines()[1:] == ['Called Gorilla Haulers on Dec 31, 3:16 PM EST. Answered.']
    # Done, and the customer calls again: a new task.
    tasks[0].status = 'done'
    db.commit()
    assert [row.status for row in called(db, at=CALLED_AT + 3600)[1]] == ['done', 'open']


def test_booked_leads_too_but_not_the_reps_own_number_or_a_lead_without_a_rep(db):
    from models import Lead
    assert called(db, number=REP) == (0, [], False)
    lead = db.get(Lead, 'l1')
    lead.assigned_to = None
    db.commit()
    assert called(db) == (0, [], False)
    lead.assigned_to, lead.status, lead.company.timezone = 'rep', 'Booked', 'Not/AZone'
    db.commit()
    priority, tasks, _ = called(db)
    assert (priority, len(tasks), db.get(Lead, 'l1').status) == (10, 1, 'Booked')


@pytest.mark.parametrize('direction, answered, expected', [('inbound', True, 1), ('outbound', True, 0)])
def test_only_calls_from_the_customer(db, monkeypatch, direction, answered, expected):
    import message_stream_handler as stream
    added = []
    monkeypatch.setattr(stream, '_is_ignored', lambda *_: False)
    monkeypatch.setattr(stream, '_add_main_line_task', lambda _, lead_id, *rest: added.append(lead_id))
    monkeypatch.setattr(stream, '_log_sql', lambda *_: None)
    item = {'message_id': '1', 'timestamp': CALLED_AT, 'phone_number': '7035550001', 'company_number': MAIN,
            'direction': direction, 'answered': answered, 'lead_id': 'l1'}
    assert stream._process_call_record(db, {}, item, 'e')[0] is True
    assert added == ['l1'] * expected
