"""Every notice is saved, at publish_realtime_event, as one row per subject and rep."""
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


@pytest.fixture
def db(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    import database
    import realtime
    from models import Base
    engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine)
    monkeypatch.setattr(database, 'SessionLocal', maker)
    monkeypatch.setenv('REALTIME_FUNCTION_NAME', 'realtime')
    monkeypatch.setattr(realtime.boto3, 'client', MagicMock())
    with maker() as session:
        yield session
    engine.dispose()


def saved(db):
    from models import Notice
    db.expire_all()
    return {row.key: row for row in db.query(Notice)}


MESSAGE = {'type': 'lead_message', 'user_ids': ['admin'], 'rep_ids': ['eli'], 'lead_id': 'l1', 'client': 'Ann',
           'channel': 'sms', 'notify': True, 'message': {'text': 'Hi', 'timestamp': 1}}
PAGE = {'type': 'customer_page_state_changed', 'row': {'lead_id': 'l1', 'job_id': 'j1', 'state': 'opened', 'code_channel': ''}}


def test_each_kind_is_saved_with_what_it_is_about(db):
    from realtime import publish_realtime_event
    for event in (
        {'type': 'customer_activity', 'lead_id': 'l1', 'activity': {'id': 'a1', 'lead_id': 'l1'}, 'rep_ids': []},
        {'type': 'sales_work_queue_batch', 'events': [PAGE, {'type': 'first_contact_ignored'}]},
        {'type': 'meeting_requested', 'meeting': {'id': 'm1', 'rescheduled': True}, 'rep_ids': []},
        {'type': 'lead_activity_changed', 'action': 'created', 'lead_id': 'l1', 'full_name': 'Ann'},
        {'type': 'lead_assigned', 'lead_id': 'l1', 'full_name': 'Ann', 'user_ids': ['eli']},
        {'type': 'email_state_changed', 'unanswered': 2, 'emails': [{'id': 'e1'}, {'id': 'e2'}]},
        MESSAGE,
    ):
        publish_realtime_event(event)
    rows = saved(db)
    assert set(rows) == {'activity:a1:', 'customer_page:l1:', 'meeting:m1:', 'lead:l1:', 'assigned:l1:eli', 'email:e1:', 'email:e2:',
                         'message:l1:sms:eli'}
    assert rows['activity:a1:'].activity_id == 'a1'
    page = rows['customer_page:l1:']
    assert (page.lead_id, page.job_id, page.detail) == ('l1', 'j1', 'opened')
    assert (rows['meeting:m1:'].meeting_id, rows['meeting:m1:'].detail) == ('m1', 'rescheduled')
    assert rows['lead:l1:'].lead_id == 'l1' and rows['lead:l1:'].rep_id is None
    assert rows['assigned:l1:eli'].rep_id == 'eli'
    assert rows['email:e2:'].email_id == 'e2'
    assert (rows['message:l1:sms:eli'].channel, rows['message:l1:sms:eli'].text, rows['message:l1:sms:eli'].rep_id) == ('sms', 'Hi', 'eli')


def test_the_newest_replaces_the_one_before_it(db):
    from realtime import publish_realtime_event
    publish_realtime_event(PAGE)
    first = saved(db)['customer_page:l1:']
    first_id, first_at = first.id, first.created_at
    publish_realtime_event({**PAGE, 'row': {**PAGE['row'], 'state': 'code_requested', 'code_channel': 'sms'}})
    rows = saved(db)
    assert list(rows) == ['customer_page:l1:']
    row = rows['customer_page:l1:']
    assert (row.id, row.detail, row.channel) == (first_id, 'code_requested', 'sms')
    assert row.created_at >= first_at


def test_the_rep_is_whoever_had_the_lead_when_the_notice_came(db):
    from realtime import publish_realtime_event
    publish_realtime_event(MESSAGE)
    # The lead goes to Avi: his notice is new, and Eli's stays as it was.
    publish_realtime_event({**MESSAGE, 'rep_ids': ['avi'], 'message': {'text': 'Later'}})
    assert {row.rep_id: row.text for row in saved(db).values()} == {'eli': 'Hi', 'avi': 'Later'}


def test_a_notice_on_several_leads_is_saved_for_each_ones_rep(db):
    from models import Lead
    from realtime import publish_realtime_event
    # The admins' event, then the rep's own one: the second email is also on an unassigned lead.
    publish_realtime_event({'type': 'email_state_changed', 'emails': [{'id': 'e1', 'rep_ids': ['eli', 'avi']}, {'id': 'e2', 'rep_ids': []}]})
    publish_realtime_event({'type': 'email_state_changed', 'emails': [{'id': 'e1'}, {'id': 'e2'}], 'user_ids': ['eli']})
    assert set(saved(db)) == {'email:e1:eli', 'email:e1:avi', 'email:e2:', 'email:e2:eli'}
    # A text on Eli's lead and an unassigned one.
    db.add(Lead(id='l1', full_name='Ann', assigned_to='eli'))
    db.commit()
    publish_realtime_event({**MESSAGE, 'rep_ids': []})
    assert {key for key in saved(db) if key.startswith('message')} == {'message:l1:sms:', 'message:l1:sms:eli'}


def test_events_that_are_no_notice_save_nothing(db):
    from realtime import publish_realtime_event
    for event in ({'type': 'followup_tasks_changed'}, {**MESSAGE, 'notify': False}, {'type': 'email_state_changed', 'emails': []},
                  {'type': 'customer_page_state_changed', 'row': None, 'lead_ids': ['l1']}):
        publish_realtime_event(event)
    assert saved(db) == {}


def test_notices_older_than_30_days_go(db):
    from models import Notice
    from realtime import publish_realtime_event
    db.add_all([Notice(key='lead:old', kind='lead', created_at=datetime.utcnow() - timedelta(days=31)),
                Notice(key='lead:kept', kind='lead', created_at=datetime.utcnow() - timedelta(days=29))])
    db.commit()
    publish_realtime_event(MESSAGE)
    assert set(saved(db)) == {'lead:kept', 'message:l1:sms:eli'}


def test_a_failed_save_never_stops_the_event(db, monkeypatch):
    import database
    import realtime
    monkeypatch.setattr(database, 'SessionLocal', MagicMock(side_effect=RuntimeError('database down')))
    realtime.publish_realtime_event(MESSAGE)
    realtime.boto3.client.return_value.invoke.assert_called_once()
