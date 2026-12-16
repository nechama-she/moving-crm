"""The Sales Work Queue for a sales rep: only the items of the leads assigned to them, counted, listed and acted on;
admins see every item; other roles none."""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


@pytest.fixture
def db(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from models import (Base, Company, Email, EmailLead, EmailState, FirstContactState, Lead, MessageState, MissedCallState,
                        User)
    import routes.unanswered_messages as queue
    monkeypatch.setattr(queue, 'publish_realtime_event', lambda event: None)
    monkeypatch.setattr(queue, '_exact_source_message', lambda channel, message_id: {})
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    now = datetime.now(timezone.utc)
    with Session(engine) as session:
        session.add(Company(id='c1', name='Gorilla Haulers'))
        session.add_all([User(id=user_id, name=user_id, email=f'{user_id}@example.com', role=role, password_hash='x')
                         for user_id, role in (('admin', 'admin'), ('eli', 'sales_rep'), ('avi', 'sales_rep'), ('crew', 'dispatch'))])
        session.add_all([Lead(id='mine', full_name='Mine', company_id='c1', assigned_to='eli'),
                         Lead(id='theirs', full_name='Theirs', company_id='c1', assigned_to='avi')])
        session.flush()
        for lead_id in ('mine', 'theirs'):
            session.add(MessageState(channel='sms', message_id='m-' + lead_id, lead_id=lead_id, client_identifier='1555000' + lead_id,
                                     company_identifier='15550009999', direction='inbound', occurred_at=now))
            session.add(MissedCallState(client_identifier='1555111' + lead_id, company_identifier='15550009999', call_id='call-' + lead_id,
                                        lead_id=lead_id, first_missed_at=now, latest_missed_at=now))
            session.add(FirstContactState(lead_id=lead_id, waiting_since=now - timedelta(hours=1)))
            session.add(Email(id='e-' + lead_id, company_id='c1', gmail_message_id='g-' + lead_id, thread_id='t-' + lead_id,
                              direction='in', from_address='client@example.com', subject='Hi', body_text='Hi', sent_at=now))
            session.flush()
            session.add(EmailLead(email_id='e-' + lead_id, lead_id=lead_id))
            session.add(EmailState(company_id='c1', thread_id='t-' + lead_id, email_id='e-' + lead_id, occurred_at=now))
        # A message from a number on no lead: no rep's.
        session.add(MessageState(channel='sms', message_id='m-unknown', client_identifier='15552223333',
                                 company_identifier='15550009999', direction='inbound', occurred_at=now))
        session.commit()
        yield session
    engine.dispose()


def test_a_rep_sees_and_works_only_their_own_leads_items(db):
    from models import MessageState, MissedCallState, User
    from routes.unanswered_messages import (EmailEndRequest, EndStateRequest, IgnoreMissedCallRequest, list_all_message_states,
                                            list_email_states, list_missed_calls, queue_summary, queue_user,
                                            ignore_missed_call, set_conversation_ended, set_email_ended)
    admin, eli = db.get(User, 'admin'), db.get(User, 'eli')
    # Only admins and reps work the queue.
    with pytest.raises(HTTPException) as refused:
        queue_user(db.get(User, 'crew'))
    assert refused.value.status_code == 403
    assert queue_user(eli) is eli

    everything, mine = queue_summary(admin, db), queue_summary(eli, db)
    assert (everything['messages']['unanswered'], everything['missed_calls'], everything['emails']['unanswered']) == (3, 2, 2)
    assert (mine['messages']['unanswered'], mine['missed_calls'], mine['emails']['unanswered']) == (1, 1, 1)
    assert (mine['first_contact']['overdue'], everything['first_contact']['overdue']) == (1, 2)
    assert [row['lead_id'] for row in list_missed_calls(limit=100, rep='', company='', user=eli, db=db)['items']] == ['mine']
    assert [row['lead_id'] for row in list_all_message_states(user=eli, db=db)['items']] == ['mine']
    assert [row['lead_id'] for row in list_email_states(ended=False, user=eli, db=db)['items']] == ['mine']
    # An email on his lead and another rep's: listed with his lead and him, never the other rep's lead.
    from models import EmailLead
    db.add(EmailLead(email_id='e-theirs', lead_id='mine'))
    db.commit()
    rows = list_email_states(ended=False, user=eli, db=db)['items']
    assert sorted((row['email_id'], row['lead_id'], row['rep']) for row in rows) == [('e-mine', 'mine', 'eli'), ('e-theirs', 'mine', 'eli')]
    db.query(EmailLead).filter_by(email_id='e-theirs', lead_id='mine').delete()
    db.commit()

    # Another rep's items (and items on no lead) are not his to act on: nothing changes.
    for message_id in ('m-theirs', 'm-unknown'):
        with pytest.raises(HTTPException) as refused:
            set_conversation_ended(EndStateRequest(channel='sms', message_id=message_id, ended=True), eli, db)
        assert refused.value.status_code == 404
    with pytest.raises(HTTPException) as refused:
        ignore_missed_call(IgnoreMissedCallRequest(client_identifier='1555111theirs', company_identifier='15550009999'), eli, db)
    assert refused.value.status_code == 404
    with pytest.raises(HTTPException) as refused:
        set_email_ended(EmailEndRequest(company_id='c1', thread_id='t-theirs', ended=True), eli, db)
    assert refused.value.status_code == 404
    assert not db.get(MessageState, ('sms', 'm-theirs')).conversation_ended
    assert db.query(MissedCallState).count() == 2

    # His own: done.
    set_conversation_ended(EndStateRequest(channel='sms', message_id='m-mine', ended=True), eli, db)
    ignore_missed_call(IgnoreMissedCallRequest(client_identifier='1555111mine', company_identifier='15550009999'), eli, db)
    assert set_email_ended(EmailEndRequest(company_id='c1', thread_id='t-mine', ended=True), eli, db) == {'ok': True}
    assert db.get(MessageState, ('sms', 'm-mine')).conversation_ended
    assert [state.lead_id for state in db.query(MissedCallState)] == ['theirs']
