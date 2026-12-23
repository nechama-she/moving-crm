"""Every notice is saved, at publish_realtime_event, as a new row, never changed after."""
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


def saved(db, **only):
    from models import Notice
    db.expire_all()
    return db.query(Notice).filter_by(**only).all()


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
    rows = {row.kind: row for row in saved(db)}
    assert len(saved(db)) == 8 and set(rows) == {'activity', 'customer_page', 'meeting', 'lead', 'assigned', 'email', 'message'}
    assert rows['activity'].activity_id == 'a1'
    assert (rows['customer_page'].lead_id, rows['customer_page'].job_id, rows['customer_page'].detail) == ('l1', 'j1', 'opened')
    assert (rows['meeting'].meeting_id, rows['meeting'].detail) == ('m1', 'rescheduled')
    assert (rows['lead'].lead_id, rows['lead'].rep_id) == ('l1', None)
    assert (rows['assigned'].lead_id, rows['assigned'].rep_id) == ('l1', 'eli')
    assert {row.email_id for row in saved(db, kind='email')} == {'e1', 'e2'}
    assert (rows['message'].channel, rows['message'].text, rows['message'].rep_id) == ('sms', 'Hi', 'eli')


def test_a_new_notice_never_changes_one_before_it(db):
    from realtime import publish_realtime_event
    publish_realtime_event(MESSAGE)
    # The lead goes to Avi: his notice is new, and Eli's stays as it was.
    publish_realtime_event({**MESSAGE, 'rep_ids': ['avi'], 'message': {'text': 'Later'}})
    publish_realtime_event({**MESSAGE, 'rep_ids': ['avi'], 'message': {'text': 'Later'}})
    assert sorted((row.rep_id, row.text) for row in saved(db)) == [('avi', 'Later'), ('avi', 'Later'), ('eli', 'Hi')]


def test_a_notice_on_several_leads_is_saved_once_for_each_ones_rep(db):
    from models import EmailLead, Lead
    from realtime import publish_realtime_event
    db.add_all([Lead(id='l1', full_name='Ann', assigned_to='eli'), Lead(id='l2', full_name='Ann', assigned_to='eli'),
                Lead(id='l3', full_name='Ann', assigned_to='avi'), Lead(id='l4', full_name='Ann'),
                *(EmailLead(email_id=email, lead_id=lead) for email, lead in
                  (('e1', 'l1'), ('e1', 'l2'), ('e1', 'l3'), ('e2', 'l1'), ('e2', 'l4')))])
    db.commit()
    # The admins' event, then the rep's own one, which adds nothing.
    publish_realtime_event({'type': 'email_state_changed', 'emails': [{'id': 'e1'}, {'id': 'e2'}, {'id': 'e3'}]})
    publish_realtime_event({'type': 'email_state_changed', 'emails': [{'id': 'e1'}, {'id': 'e2'}], 'user_ids': ['eli']})
    assert sorted((row.email_id, row.rep_id or '') for row in saved(db)) == [('e1', 'avi'), ('e1', 'eli'), ('e2', ''), ('e2', 'eli'), ('e3', '')]
    # A text on Eli's lead and an unassigned one.
    publish_realtime_event({**MESSAGE, 'rep_ids': []})
    assert {row.rep_id for row in saved(db, kind='message')} == {None, 'eli'}


def test_events_that_are_no_notice_save_nothing(db):
    from realtime import publish_realtime_event
    for event in ({'type': 'followup_tasks_changed'}, {**MESSAGE, 'notify': False}, {'type': 'email_state_changed', 'emails': []},
                  {'type': 'customer_page_state_changed', 'row': None, 'lead_ids': ['l1']}):
        publish_realtime_event(event)
    assert saved(db) == []


def test_notices_older_than_30_days_go(db):
    from models import Notice
    from realtime import publish_realtime_event
    db.add_all([Notice(kind='lead', text='old', created_at=datetime.utcnow() - timedelta(days=31)),
                Notice(kind='lead', text='kept', created_at=datetime.utcnow() - timedelta(days=29))])
    db.commit()
    publish_realtime_event(MESSAGE)
    assert {row.text for row in saved(db)} == {'kept', 'Hi'}


def test_a_failed_save_never_stops_the_event(db, monkeypatch):
    import database
    import realtime
    monkeypatch.setattr(database, 'SessionLocal', MagicMock(side_effect=RuntimeError('database down')))
    realtime.publish_realtime_event(MESSAGE)
    realtime.boto3.client.return_value.invoke.assert_called_once()
