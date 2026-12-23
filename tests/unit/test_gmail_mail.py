"""A company on Google sends the CRM's emails through its Gmail; the others through SES, as before."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


def test_a_google_company_sends_through_gmail(monkeypatch):
    import customer_email_auth
    import gmail_mail
    sent = []
    monkeypatch.setattr(gmail_mail, 'send', lambda company, to, subject, text, html, lead=None: sent.append((company.sender_email, to, subject)))
    monkeypatch.setattr(customer_email_auth, 'ses_client', lambda: (_ for _ in ()).throw(AssertionError('SES used')))
    company = SimpleNamespace(name='Gorilla Haulers', sender_email='sales@gorillahaulers.com', mail_provider='google')
    customer_email_auth.send_company_email('josie@example.com', 'Welcome', 'Hello', company)
    assert sent == [('sales@gorillahaulers.com', 'josie@example.com', 'Welcome')]


def test_other_companies_still_send_through_ses(monkeypatch):
    import customer_email_auth
    calls = []
    monkeypatch.setattr(customer_email_auth, 'ses_client', lambda: SimpleNamespace(send_email=lambda **kwargs: calls.append(kwargs) or {'MessageId': 'ses-1'}))
    company = SimpleNamespace(name='Movers 95', sender_email='sales@movers95.com', mail_provider='')
    assert customer_email_auth.send_company_email('josie@example.com', 'Welcome', 'Hello', company) == 'ses-1'
    assert len(calls) == 1


def test_new_mail_goes_on_each_lead_once_and_a_crm_thread_stays_with_its_lead(monkeypatch):
    import base64
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    import gmail_mail
    from models import Base, Company, Email, EmailLead, Lead
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    db = Session(engine)
    db.add(Company(id='c1', name='Gorilla Haulers', sender_email='sales@gorillahaulers.com', mail_provider='google'))
    db.add_all([Lead(id='l1', number=1, full_name='Josie', company_id='c1', email='josie@example.com'),
                Lead(id='l2', number=2, full_name='Josie again', company_id='c1', email='Josie@Example.com')])
    db.add(Email(id='e0', company_id='c1', gmail_message_id='g0', thread_id='crm-thread', direction='out', sent_by_crm=True,
                 sent_at=__import__('datetime').datetime(2026, 12, 1)))
    db.add(EmailLead(email_id='e0', lead_id='l1'))
    db.commit()

    def message(message_id, thread_id):
        text = base64.urlsafe_b64encode(b'Hi').decode()
        return {'id': message_id, 'threadId': thread_id, 'labelIds': ['INBOX'], 'internalDate': '1764770000000',
                'payload': {'mimeType': 'text/plain', 'headers': [{'name': 'From', 'value': 'Josie <josie@example.com>'},
                                                                   {'name': 'Subject', 'value': 'Hi'}], 'body': {'data': text}}}
    messages = {'m1': message('m1', 'new-thread'), 'm2': message('m2', 'crm-thread')}
    monkeypatch.setattr(gmail_mail, '_get', lambda company, path, **params: SimpleNamespace(
        status_code=200, raise_for_status=lambda: None, json=lambda: messages[path.split('/')[2]]))
    company = db.get(Company, 'c1')
    assert gmail_mail._save_message(db, company, 'm1') and gmail_mail._save_message(db, company, 'm2')
    assert not gmail_mail._save_message(db, company, 'm1')
    db.commit()
    links = {(row.email_id, row.lead_id) for row in db.query(EmailLead)}
    m1 = db.query(Email).filter_by(gmail_message_id='m1').one().id
    m2 = db.query(Email).filter_by(gmail_message_id='m2').one().id
    assert {lead for email, lead in links if email == m1} == {'l1', 'l2'}
    assert {lead for email, lead in links if email == m2} == {'l1'}
    assert db.query(Email).filter_by(gmail_message_id='m1').count() == 1


def test_a_customer_email_waits_until_someone_replies():
    from datetime import datetime
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    import gmail_mail
    from models import Base, Company, Email, EmailState
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    db = Session(engine)
    db.add(Company(id='c1', name='Gorilla Haulers'))
    incoming = Email(id='e1', company_id='c1', gmail_message_id='g1', thread_id='t', direction='in', sent_at=datetime(2026, 12, 3, 10))
    db.add(incoming)
    db.flush()
    gmail_mail.update_email_state(db, incoming)
    db.commit()
    assert db.get(EmailState, ('c1', 't')).email_id == 'e1'
    reply = Email(id='e2', company_id='c1', gmail_message_id='g2', thread_id='t', direction='out', sent_at=datetime(2026, 12, 3, 11))
    db.add(reply)
    db.flush()
    gmail_mail.update_email_state(db, reply)
    db.commit()
    assert db.get(EmailState, ('c1', 't')) is None


def test_a_new_customer_email_is_a_notice_for_admins_and_for_each_leads_rep(monkeypatch):
    import base64
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    import gmail_mail
    import realtime
    from models import Base, Company, Lead, User
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    db = Session(engine)
    db.add(Company(id='c1', name='Gorilla Haulers', sender_email='sales@gorillahaulers.com', mail_provider='google',
                   gmail_history_id='1'))
    db.add_all([User(id='eli', name='Eli', email='eli@example.com', password_hash='x', role='sales_rep'),
                User(id='avi', name='Avi', email='avi@example.com', password_hash='x', role='sales_rep')])
    db.add_all([Lead(id='l1', number=1, full_name='Josie', company_id='c1', email='josie@example.com', assigned_to='eli'),
                Lead(id='l2', number=2, full_name='Pat', company_id='c1', email='pat@example.com', assigned_to='avi')])
    db.commit()

    def message(message_id, sender):
        text = base64.urlsafe_b64encode(b'Hi').decode()
        return {'id': message_id, 'threadId': f't-{message_id}', 'labelIds': ['INBOX'], 'internalDate': '1764770000000',
                'payload': {'mimeType': 'text/plain', 'headers': [{'name': 'From', 'value': sender},
                                                                   {'name': 'Subject', 'value': f'About {message_id}'}],
                            'body': {'data': text}}}
    messages = {'m1': message('m1', 'Josie <josie@example.com>'), 'm2': message('m2', 'Pat <pat@example.com>')}

    def get(company, path, **params):
        if path == '/history':
            return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: {
                'historyId': '2', 'history': [{'messagesAdded': [{'message': {'id': 'm1'}}, {'message': {'id': 'm2'}}]}]})
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: messages[path.split('/')[2]])
    monkeypatch.setattr(gmail_mail, '_get', get)
    published = []
    monkeypatch.setattr(realtime, 'publish_realtime_event', published.append)

    assert gmail_mail.sync_mailbox(db, db.get(Company, 'c1'), 2) == 2

    admins = [event for event in published if 'user_ids' not in event]
    assert [(notice['client'], notice['subject']) for notice in admins[0]['emails']] == [('Josie', 'About m1'), ('Pat', 'About m2')]
    reps = {event['user_ids'][0]: event for event in published if 'user_ids' in event}
    # Each rep: only the email on their own lead, and the count of their own unanswered emails.
    assert {rep: ([notice['client'] for notice in event['emails']], event['unanswered']) for rep, event in reps.items()} == {
        'eli': (['Josie'], 1), 'avi': (['Pat'], 1)}

    # A reply to Josie: Eli's count goes down with it (no new notice), and Avi gets nothing.
    reply = message('m3', 'Gorilla Haulers <sales@gorillahaulers.com>')
    reply.update(threadId='t-m1', labelIds=['SENT'])
    reply['payload']['headers'].append({'name': 'To', 'value': 'josie@example.com'})
    messages['m3'] = reply
    published.clear()

    def get_reply(company, path, **params):
        if path == '/history':
            return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: {
                'historyId': '3', 'history': [{'messagesAdded': [{'message': {'id': 'm3'}}]}]})
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: messages[path.split('/')[2]])
    monkeypatch.setattr(gmail_mail, '_get', get_reply)
    assert gmail_mail.sync_mailbox(db, db.get(Company, 'c1'), 3) == 1
    assert [(event['user_ids'], event['unanswered'], event['emails']) for event in published if 'user_ids' in event] == [(['eli'], 0, [])]

    # Josie's lead is an admin's now: they get her email in the admins' event only, not a second time.
    db.get(User, 'eli').role = 'admin'
    db.commit()
    messages['m4'] = {**message('m4', 'Josie <josie@example.com>')}
    published.clear()

    def get_next(company, path, **params):
        if path == '/history':
            return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: {
                'historyId': '4', 'history': [{'messagesAdded': [{'message': {'id': 'm4'}}]}]})
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: messages[path.split('/')[2]])
    monkeypatch.setattr(gmail_mail, '_get', get_next)
    assert gmail_mail.sync_mailbox(db, db.get(Company, 'c1'), 4) == 1
    [event] = published
    assert 'user_ids' not in event and event['emails'][0]['rep_ids'] == ['eli']
