"""The Inbox for a sales rep: only conversations and calls on leads assigned to them; conversations on no lead and on
other reps' leads are neither listed nor readable. Admins keep the whole inbox."""
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


@pytest.fixture
def db():
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import Session
    from models import Base, Company, Lead, LeadContact, PublicMoveAccess, User
    engine = create_engine('sqlite://')

    @event.listens_for(engine, 'connect')
    def _postgres_functions(connection, _record):
        connection.create_function('regexp_replace', 4, lambda value, pattern, new, _flags: re.sub(r'\D', new, value or ''))
        connection.create_function('right', 2, lambda value, count: (value or '')[-count:])

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Company(id='c1', name='Gorilla Haulers', phone='5550009999', aircall_number_id='n1'))
        session.add_all([User(id=user_id, name=user_id, email=f'{user_id}@example.com', role=role, password_hash='x',
                              aircall_number_id=f'r-{user_id}' if role == 'sales_rep' else None,
                              phone={'eli': '5557770001', 'avi': '5557770002'}.get(user_id))
                         for user_id, role in (('admin', 'admin'), ('eli', 'sales_rep'), ('avi', 'sales_rep'), ('crew', 'dispatch'))])
        session.add_all([
            Lead(id='mine', full_name='Mine', phone='5550001111', facebook_user_id='fb-mine', company_id='c1', assigned_to='eli'),
            Lead(id='theirs', full_name='Theirs', phone='5550002222', facebook_user_id='fb-theirs', company_id='c1', assigned_to='avi'),
        ])
        session.flush()
        session.add(LeadContact(lead_id='mine', kind='phone', value='5550003333', normalized='5550003333'))
        expires = datetime.now() + timedelta(days=1)
        session.add_all([PublicMoveAccess(id=f'acc-{lead_id}', lead_id=lead_id, job_id='job', key_hash=f'k-{lead_id}',
                                          request_hash='r', token_hash=f't-{lead_id}', expires_at=expires)
                         for lead_id in ('mine', 'theirs')])
        session.commit()
        yield session
    engine.dispose()


def _texts(*phones, number='n1'):
    return [{'phone_number': phone, 'number_id': number, 'company_number': '5550009999', 'text': 'hi',
             'timestamp': index + 1, 'message_id': f'{number}-m{index}'} for index, phone in enumerate(phones)]


def _leads_of(result):
    return sorted(item['lead_id'] for item in result['items'])


def test_a_rep_lists_only_their_own_leads_conversations_and_calls(db, monkeypatch):
    from models import User
    from routes import chats
    admin, eli = db.get(User, 'admin'), db.get(User, 'eli')
    texts = _texts('5550001111', '5550002222', '5554440000')
    monkeypatch.setattr(chats, '_query_sms_page', lambda start, limit: (texts, None))
    monkeypatch.setattr(chats, '_query_meta_page', lambda start, limit: ([
        {'platform': 'messenger', 'user_id': user_id, 'text': 'hi', 'timestamp': 1, 'message_id': user_id}
        for user_id in ('fb-mine', 'fb-theirs', 'fb-nobody')], None))
    calls = MagicMock()
    calls.query.return_value = {'Items': [{'phone_number': phone, 'company_number': number, 'message_id': f'call-{phone}-{number}',
                                           'direction': 'inbound', 'timestamp': 1}
                                          for phone in ('5550001111', '5550002222', '5554440000')
                                          for number in ('5550009999', '5557770001')]}
    monkeypatch.setattr(chats, 'calls_table', calls)

    assert _leads_of(chats.get_all_chats(cursor='', limit=20, source='sms', user=admin, db=db)) == ['', 'mine', 'theirs']
    # A rep sees only the texts on their own number, never the company number's.
    assert _leads_of(chats.get_all_chats(cursor='', limit=20, source='sms', user=eli, db=db)) == []
    texts.extend(_texts('5550001111', '5550002222', number='r-eli'))
    assert _leads_of(chats.get_all_chats(cursor='', limit=20, source='sms', user=eli, db=db)) == ['mine']
    assert _leads_of(chats.get_all_chats(cursor='', limit=20, source='meta', user=eli, db=db)) == ['mine']
    assert _leads_of(chats.get_latest_calls(cursor='', limit=50, user=admin, db=db)) == ['', '', '', 'mine', 'mine', 'theirs']
    # A rep sees only the calls on their own number, never the company number's.
    assert [item['call_id'] for item in chats.get_latest_calls(cursor='', limit=50, user=eli, db=db)['items']] == ['call-5550001111-5557770001']
    with pytest.raises(HTTPException) as refused:
        chats.get_all_chats(cursor='', limit=20, source='sms', user=db.get(User, 'crew'), db=db)
    assert refused.value.status_code == 403


def test_a_reps_page_reads_on_until_it_holds_their_conversations(db, monkeypatch):
    from models import User
    from routes import chats
    pages = iter([(_texts('5550002222', '5554440000', number='r-eli'), {'k': 1}), (_texts('5550001111', number='r-eli'), None)])
    monkeypatch.setattr(chats, '_query_sms_page', lambda start, limit: next(pages))

    result = chats.get_all_chats(cursor='', limit=2, source='sms', user=db.get(User, 'eli'), db=db)

    assert _leads_of(result) == ['mine']
    assert result['has_more'] is False


def test_a_rep_opens_only_their_own_leads_conversations(db, monkeypatch):
    from models import User
    from routes import chats, sms
    from routes.meta import messenger
    eli = db.get(User, 'eli')
    table = MagicMock()
    table.query.return_value = {'Items': []}
    monkeypatch.setattr(sms, 'sms_messages_table', table)
    monkeypatch.setattr(messenger, 'conversations_table', table)
    monkeypatch.setattr(chats, 'conversations_table', table)
    monkeypatch.setattr(chats, 'calls_table', table)

    def refused(call):
        with pytest.raises(HTTPException) as error:
            call()
        return error.value.status_code == 403

    # Texts: his lead's phones (main and extra) on his own number; not the company number, not another rep's lead,
    # not another number.
    assert sms.get_sms_messages('+1 (555) 000-1111', aircall_number_id='r-eli', user=eli, db=db) == {'messages': []}
    assert sms.get_sms_messages('5550003333', aircall_number_id='r-eli', user=eli, db=db) == {'messages': []}
    assert refused(lambda: sms.get_sms_messages('5550001111', aircall_number_id='n1', user=eli, db=db))
    assert refused(lambda: sms.get_sms_messages('5550002222', aircall_number_id='r-eli', user=eli, db=db))
    assert refused(lambda: sms.send_sms('5550001111', sms.SmsSendRequest(message='hi', aircall_number_id='n1'), user=eli, db=db))
    assert refused(lambda: sms.get_sms_messages('5550001111', aircall_number_id='other', user=eli, db=db))
    assert refused(lambda: sms.get_sms_messages('5550001111', user=eli, db=db))
    assert sms.get_sms_messages('5550002222', aircall_number_id='n1', user=db.get(User, 'admin'), db=db) == {'messages': []}

    assert messenger.get_messenger_messages('fb-mine', user=eli, db=db) == {'messages': []}
    assert refused(lambda: messenger.get_messenger_messages('fb-theirs', user=eli, db=db))
    # The lead page asks for the Messenger and the Instagram messages of each of the lead's ids: neither is refused.
    from models import Lead
    from routes.meta import instagram
    monkeypatch.setattr(instagram, 'conversations_table', table)
    db.get(Lead, 'mine').instagram_user_id = 'ig-mine'
    db.get(Lead, 'theirs').instagram_user_id = 'ig-theirs'
    db.commit()
    for read in (messenger.get_messenger_messages, instagram.get_instagram_messages):
        for meta_id in ('fb-mine', 'ig-mine'):
            assert read(meta_id, user=eli, db=db) == {'messages': []}
        for meta_id in ('fb-theirs', 'ig-theirs', 'fb-nobody'):
            assert refused(lambda: read(meta_id, user=eli, db=db))

    assert chats.get_customer_page_chat_messages('cp-rep-acc-mine', user=eli, db=db) == {'messages': []}
    assert refused(lambda: chats.get_customer_page_chat_messages('cp-acc-theirs', user=eli, db=db))

    table.query.return_value = {'Items': [{'lead_id': 'mine', 'text': 'hi'}]}
    assert chats.get_website_chat_messages('web-1', user=eli, db=db)['messages'] == [{'lead_id': 'mine', 'text': 'hi'}]
    table.query.return_value = {'Items': [{'lead_id': 'theirs', 'text': 'hi'}]}
    assert refused(lambda: chats.get_website_chat_messages('web-2', user=eli, db=db))

    table.query.return_value = {'Items': []}
    assert chats.get_call_history(phone='5550003333', company_number='5557770001', lead_id='mine', user=eli, db=db) == {'calls': []}
    assert refused(lambda: chats.get_call_history(phone='5550001111', company_number='5550009999', lead_id='mine', user=eli, db=db))
    assert refused(lambda: chats.get_call_history(phone='5550002222', company_number='5550009999', lead_id='theirs', user=eli, db=db))


def test_a_rep_connects_and_disconnects_a_chat_only_on_their_own_lead(db, monkeypatch):
    from types import SimpleNamespace
    import db as dynamo
    from models import Company, Lead, User
    from routes import communication_associations as links
    from routes import leads
    monkeypatch.setattr(leads, 'send_welcome_meta_on_connect', lambda *args: None)
    monkeypatch.setattr(leads, '_get_user_company_ids', lambda user, db: ['c1'])
    monkeypatch.setattr(dynamo, 'conversations_table', MagicMock(query=MagicMock(return_value={'Items': []})), raising=False)
    db.get(Company, 'c1').facebook_page_id = 'page'
    db.commit()
    eli = db.get(User, 'eli')

    def refused(call):
        with pytest.raises(HTTPException) as error:
            call()
        return error.value.status_code

    def chat(lead_id, client, channel='messenger'):
        # only_if_unconnected False: a rep never takes another lead's chat, whatever is asked.
        return links.ConnectRequest(channel=channel, client_identifier=client, company_identifier='page', lead_id=lead_id)

    assert links.admin_or_rep(eli) is eli and refused(lambda: links.admin_or_rep(SimpleNamespace(role='dispatch'))) == 403
    assert links.connect(chat('mine', 'fb-new'), user=eli, db=db)['ok']
    assert db.get(Lead, 'mine').facebook_user_id == 'fb-new'
    assert refused(lambda: links.connect(chat('mine', 'fb-theirs'), user=eli, db=db)) == 409
    assert refused(lambda: links.connect(chat('theirs', 'fb-other'), user=eli, db=db)) == 400
    assert refused(lambda: links.connect(chat('mine', '5550001111', 'sms').model_copy(update={'company_identifier': '5550009999'}),
                                         user=eli, db=db)) == 403
    preview = lambda lead_id, client: links.meta_preview(lead_id, client, 'messenger', '', user=eli, db=db)
    assert preview('mine', 'fb-nobody') == {'messages': [], 'next_cursor': ''}
    assert refused(lambda: preview('mine', 'fb-theirs')) == 403
    assert refused(lambda: preview('theirs', 'fb-nobody')) == 404
    assert refused(lambda: links.unconnected_meta('theirs', 'messenger', '', '', user=eli, db=db)) == 404
    assert refused(lambda: links.disconnect(chat('theirs', 'fb-theirs'), user=eli, db=db)) == 404
    assert links.disconnect(chat('mine', 'fb-new'), user=eli, db=db) == {'ok': True}
    assert (db.get(Lead, 'mine').facebook_user_id, db.get(Lead, 'theirs').facebook_user_id) == (None, 'fb-theirs')
