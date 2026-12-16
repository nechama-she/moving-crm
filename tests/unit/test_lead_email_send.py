"""An email to the lead from its Email tab: from the company's address (its Gmail, else SES), only to one of the lead's
addresses, saved on the lead; a reply goes in the answered email's thread."""
import base64
import email as email_parser
import os
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


@pytest.fixture
def lead_db(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from models import Base, Company, Email, EmailLead, Lead, LeadContact, contact_key
    from routes import system
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    db = Session(engine)
    db.add(Company(id='c1', name='Gorilla Haulers', sender_email='sales@gorillahaulers.com', mail_provider='google'))
    db.add_all([Lead(id='l1', number=1, full_name='Josie', company_id='c1', email='Josie@Example.com'),
                Lead(id='l2', number=2, full_name='Other', company_id='c1', email='other@example.com')])
    db.flush()
    db.add(LeadContact(lead_id='l1', kind='email', value='josie.work@example.com', normalized=contact_key('email', 'josie.work@example.com')))
    db.add(Email(id='in1', company_id='c1', gmail_message_id='g-in', thread_id='t-1', direction='in', from_address='josie@example.com',
                 subject='Moving quote', body_text='Hi', sent_at=datetime(2026, 12, 1)))
    db.add(Email(id='other1', company_id='c1', gmail_message_id='g-other', thread_id='t-2', direction='in', from_address='other@example.com',
                 subject='Hello', body_text='Hi', sent_at=datetime(2026, 12, 1)))
    db.flush()
    db.add_all([EmailLead(email_id='in1', lead_id='l1'), EmailLead(email_id='other1', lead_id='l2')])
    db.commit()
    monkeypatch.setattr('routes.leads._get_visible_lead_or_404', lambda lead_id, user, db: db.get(Lead, lead_id))
    yield db, system
    db.close()
    engine.dispose()


def gmail(monkeypatch):
    """Google's answers: the answered email's Message-ID, and each send (its request kept)."""
    import gmail_mail
    sent = []
    monkeypatch.setattr(gmail_mail, '_token', lambda company: 'token')
    monkeypatch.setattr(gmail_mail, '_get', lambda company, path, **params: SimpleNamespace(
        status_code=200, json=lambda: {'payload': {'headers': [{'name': 'Message-ID', 'value': '<answered@mail.gmail.com>'}]}}))

    def post(url, headers, json, timeout):
        sent.append(json)
        return SimpleNamespace(status_code=200, json=lambda: {'id': f'g-sent-{len(sent)}', 'threadId': json.get('threadId', f'new-{len(sent)}')})
    monkeypatch.setattr(gmail_mail.httpx, 'post', post)
    return sent


def test_a_new_email_and_a_reply_in_its_thread_through_gmail(lead_db, monkeypatch):
    db, system = lead_db
    from models import Email, EmailLead
    sent = gmail(monkeypatch)
    user = SimpleNamespace(id='u1', role='sales_rep')
    new = system.send_lead_email('l1', system.LeadEmail(to='josie@example.com', subject='Your estimate', html='<p>Hello <b>Josie</b></p>'), user, db)
    assert (new['role'], new['subject'], new['text']) == ('agent', 'Your estimate', 'Your estimate\n\nHello Josie')
    assert 'threadId' not in sent[0]
    raw = email_parser.message_from_bytes(base64.urlsafe_b64decode(sent[0]['raw']))
    assert (raw['From'], raw['To'], raw['Subject']) == ('Gorilla Haulers <sales@gorillahaulers.com>', 'josie@example.com', 'Your estimate')
    saved = db.get(Email, new['message_id'])
    assert (saved.sent_by_crm, saved.direction, saved.thread_id) == (True, 'out', 'new-1')
    assert db.query(EmailLead).filter_by(email_id=saved.id).one().lead_id == 'l1'
    # A reply to the client's email: in its thread, answering its Message-ID; to their extra address too.
    system.send_lead_email('l1', system.LeadEmail(to='Josie.Work@example.com', subject='Re: Moving quote', html='<p>Sure</p>', reply_to='in1'), user, db)
    assert sent[1]['threadId'] == 't-1'
    raw = email_parser.message_from_bytes(base64.urlsafe_b64decode(sent[1]['raw']))
    assert raw['In-Reply-To'] == raw['References'] == '<answered@mail.gmail.com>'
    assert db.query(Email).filter_by(gmail_message_id='g-sent-2').one().thread_id == 't-1'
    # The tab lists them with the client's email.
    listed = system.lead_emails('l1', user, db)['messages']
    assert [row['message_id'] for row in listed][0] == 'in1' and len(listed) == 3


def test_only_to_the_leads_addresses_and_only_replies_to_its_own_emails(lead_db, monkeypatch):
    db, system = lead_db
    sent = gmail(monkeypatch)
    user = SimpleNamespace(id='u1', role='sales_rep')
    for to in ('other@example.com', 'josie'):
        with pytest.raises(HTTPException) as refused:
            system.send_lead_email('l1', system.LeadEmail(to=to, subject='Hi', html='<p>Hi</p>'), user, db)
        assert refused.value.status_code == 400
    with pytest.raises(HTTPException) as refused:
        system.send_lead_email('l1', system.LeadEmail(to='josie@example.com', subject='Hi', html='<p>Hi</p>', reply_to='other1'), user, db)
    assert refused.value.status_code == 404
    assert sent == []


def test_a_company_without_gmail_sends_by_ses_and_the_email_is_saved_on_the_lead(lead_db, monkeypatch):
    db, system = lead_db
    import customer_email_auth
    from models import Company, Email
    db.get(Company, 'c1').mail_provider = ''
    db.commit()
    calls = []
    monkeypatch.setattr(customer_email_auth, 'ses_client', lambda: SimpleNamespace(send_email=lambda **kwargs: calls.append(kwargs) or {'MessageId': 'ses-1'}))
    user = SimpleNamespace(id='u1', role='sales_rep')
    sent = system.send_lead_email('l1', system.LeadEmail(to='josie@example.com', subject='Your estimate', html='<p>Hello</p>'), user, db)
    assert calls[0]['Destination'] == {'ToAddresses': ['josie@example.com']}
    assert calls[0]['Content']['Simple']['Body']['Html']['Data'] == '<p>Hello</p>'
    saved = db.get(Email, sent['message_id'])
    assert (saved.gmail_message_id, saved.thread_id, saved.direction) == ('ses:ses-1', 'ses:ses-1', 'out')
    # No sender email: nothing is sent.
    db.get(Company, 'c1').sender_email = ''
    db.commit()
    with pytest.raises(HTTPException) as refused:
        system.send_lead_email('l1', system.LeadEmail(to='josie@example.com', subject='Hi', html='<p>Hi</p>'), user, db)
    assert refused.value.status_code == 400 and len(calls) == 1
