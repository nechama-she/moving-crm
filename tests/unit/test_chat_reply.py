"""The chat's (AI) reply to a Messenger or Instagram message, handed over by meta-webhook: sent from the page when
every chat switch is on, saved either way with whether it was sent and why not, and answered once per message."""
import os
import sys
import urllib.error
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


@pytest.fixture
def db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from models import Base, Company, Lead, User
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Company(id='c', name='Gorilla Haulers', facebook_page_id='page-1'))
        session.add(User(id='rep', name='Devin K', email='devin@example.com', password_hash='x', role='sales_rep'))
        session.add(Lead(id='lead', full_name='Marlene Corum', company_id='c', facebook_user_id='psid-1',
                         created_at=datetime(2026, 12, 18, tzinfo=timezone.utc)))
        session.commit()
        yield session
    engine.dispose()


@pytest.fixture
def meta(monkeypatch):
    """Facebook and DynamoDB stood in for: what was sent, what was saved, and the once-per-message claims."""
    import routes.meta.messenger as messenger
    from botocore.exceptions import ClientError
    state = {'sent': [], 'saved': [], 'claims': set(), 'fail': None}

    def send(user_id, text, page_id):
        if state['fail']:
            raise state['fail']
        state['sent'].append((user_id, text, page_id))
        return 'm-out'

    class Cache:
        def put_item(self, Item, ConditionExpression):
            if Item['cache_key'] in state['claims']:
                raise ClientError({'Error': {'Code': 'ConditionalCheckFailedException'}}, 'PutItem')
            state['claims'].add(Item['cache_key'])

    class Conversations:
        def put_item(self, Item):
            state['saved'].append(Item)

    monkeypatch.setenv('CHAT_REPLY_DRY_RUN', 'false')
    monkeypatch.setattr(messenger, 'send_meta_message', send)
    monkeypatch.setattr(messenger, '_cache_table', Cache())
    monkeypatch.setattr(messenger, 'conversations_table', Conversations())
    return messenger, state


def reply(db, messenger, reply_to='m-in', platform='messenger'):
    body = messenger.ChatReply(lead_id='lead', platform=platform, user_id='psid-1', page_id='page-1',
                               text='What size is the unit?', reply_to=reply_to, timestamp=1000)
    return messenger.send_chat_reply(body, None, db)


@pytest.mark.parametrize('setting', ['true', None, ''])
def test_dev_never_sends_to_the_customer(db, meta, monkeypatch, setting):
    messenger, state = meta
    if setting is None:
        monkeypatch.delenv('CHAT_REPLY_DRY_RUN')
    else:
        monkeypatch.setenv('CHAT_REPLY_DRY_RUN', setting)
    assert reply(db, messenger)['status'] == 'not_sent'
    assert state['sent'] == []
    assert (state['saved'][0]['text'], state['saved'][0]['send_error']) == \
        ('What size is the unit?', 'Dev does not send messages to customers')


def test_only_prod_sends_the_chats_replies():
    template = (ROOT / 'infra' / 'template.yaml').read_text(encoding='utf-8')
    assert template.count('CHAT_REPLY_DRY_RUN: !If [IsProd, "false", "true"]') == 1


def test_every_switch_on_sends_and_saves_it_as_sent(db, meta):
    messenger, state = meta
    assert reply(db, messenger) == {'status': 'sent', 'message_id': 'm-out', 'reason': None}
    assert state['sent'] == [('psid-1', 'What size is the unit?', 'page-1')]
    saved = state['saved'][0]
    assert (saved['message_id'], saved['role'], saved['send_status'], saved['timestamp'], saved['lead_id']) == \
        ('m-out', 'assistant', 'sent', 1001, 'lead')
    assert 'send_error' not in saved


@pytest.mark.parametrize('switch, reason', [
    ('system', 'The chat is off for all messages (Settings > Messenger & Instagram chat)'),
    ('company', 'The chat is off for Gorilla Haulers (Companies page)'),
    ('rep', "The chat is off for Devin K's leads (their own switch)"),
    ('unassigned', 'The chat is off for leads with no rep'),
    ('lead', 'The chat is off for this lead'),
    ('old', 'The lead is from before the chat started (Dec 11, 2026)'),
])
def test_a_switch_off_saves_it_not_sent_with_the_reason(db, meta, switch, reason):
    from models import AppSetting, Company, Lead, User
    messenger, state = meta
    lead = db.get(Lead, 'lead')
    if switch in ('system', 'unassigned'):
        db.add(AppSetting(key=f'messenger_chat.{switch}', value='false'))
    elif switch == 'company':
        db.get(Company, 'c').messenger_chat_enabled = False
    elif switch == 'rep':
        lead.assigned_to = 'rep'
        db.get(User, 'rep').messenger_chat_enabled = False
    elif switch == 'lead':
        lead.messenger_chat_enabled = False
    else:
        lead.created_at = datetime(2026, 12, 1, tzinfo=timezone.utc)
    db.commit()
    assert reply(db, messenger)['status'] == 'not_sent'
    assert state['sent'] == []
    saved = state['saved'][0]
    assert (saved['send_status'], saved['send_error'], saved['role']) == ('not_sent', reason, 'assistant')
    assert saved['message_id'].startswith('ai-')


def test_facebooks_refusal_is_the_reason(db, meta):
    messenger, state = meta
    error = '{"error": {"message": "This message is sent outside of allowed window."}}'
    state['fail'] = urllib.error.HTTPError('url', 400, 'Bad Request', {}, BytesIO(error.encode()))
    result = reply(db, messenger, platform='instagram')
    assert result['status'] == 'not_sent'
    saved = state['saved'][0]
    assert (saved['platform'], saved['send_error']) == ('instagram', 'Facebook: This message is sent outside of allowed window.')


def test_each_customer_message_is_answered_once(db, meta):
    messenger, state = meta
    reply(db, messenger)
    assert reply(db, messenger)['status'] == 'duplicate'
    assert len(state['sent']) == len(state['saved']) == 1


def test_a_chat_connected_to_a_lead_of_another_company_is_answered(db, meta):
    from models import Company
    messenger, state = meta
    db.add(Company(id='other', name='Movers 95', facebook_page_id='page-2'))
    db.commit()
    body = messenger.ChatReply(lead_id='lead', platform='messenger', user_id='psid-1', page_id='page-2',
                               text='Hi', reply_to='m-in', timestamp=1000)
    assert messenger.send_chat_reply(body, None, db)['status'] == 'sent'
    assert len(state['sent']) == len(state['saved']) == 1


def test_an_unknown_lead_is_saved_not_sent_with_why(db, meta):
    messenger, state = meta
    body = messenger.ChatReply(lead_id='nope', platform='messenger', user_id='psid-1', page_id='page-1',
                               text='Hi', reply_to='m-in', timestamp=1000)
    assert messenger.send_chat_reply(body, None, db)['status'] == 'not_sent'
    assert state['sent'] == []
    assert state['saved'][0]['send_error'] == "The chat's lead (nope) is not in the CRM"
    assert 'lead_id' not in state['saved'][0]


def test_a_chat_with_no_lead_is_saved_not_sent_with_why(db, meta):
    messenger, state = meta
    body = messenger.ChatReply(platform='messenger', user_id='psid-1', page_id='page-1', reply_to='m-in',
                               timestamp=1000)
    assert messenger.send_chat_reply(body, None, db)['status'] == 'not_sent'
    assert state['sent'] == []
    assert state['saved'][0]['send_error'] == 'No lead was found for this chat, so the AI did not answer'


def test_a_long_reply_or_error_is_never_refused(db, meta):
    messenger, state = meta
    for mid, extra in (('m-1', {'text': 'x' * 2500}), ('m-2', {'ai_error': 'e' * 5000})):
        body = messenger.ChatReply(lead_id='lead', platform='messenger', user_id='psid-1', page_id='page-1',
                                   reply_to=mid, timestamp=1000, **extra)
        messenger.send_chat_reply(body, None, db)
    assert len(state['saved']) == 2
    assert len(state['saved'][1]['send_error']) == len('The AI did not answer: ') + 1000


def test_the_ai_failing_is_never_sent_and_is_the_reason(db, meta):
    messenger, state = meta
    body = messenger.ChatReply(lead_id='lead', platform='messenger', user_id='psid-1', page_id='page-1', text='',
                               ai_error='CHAT_API_KEY is not configured', reply_to='m-in', timestamp=1000)
    assert messenger.send_chat_reply(body, None, db)['status'] == 'not_sent'
    assert state['sent'] == []
    assert state['saved'][0]['send_error'] == 'The AI did not answer: CHAT_API_KEY is not configured'


def test_meta_webhooks_own_failure_is_the_reason_also_with_no_lead(db, meta):
    messenger, state = meta
    body = messenger.ChatReply(platform='messenger', user_id='psid-1', page_id='page-1', reply_to='m-in', timestamp=1000,
                               ai_error='The customer sent only an attachment, which the AI does not read')
    assert messenger.send_chat_reply(body, None, db)['status'] == 'not_sent'
    assert state['saved'][0]['send_error'] == ('The AI did not answer: The customer sent only an attachment, which the AI '
                                               'does not read')
