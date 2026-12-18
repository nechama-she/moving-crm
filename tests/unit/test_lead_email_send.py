"""An email to the lead from its Email tab: from the company's address (its Gmail, else SES), only to one of the lead's
addresses, saved on the lead; a reply goes in the answered email's thread; files uploaded and the lead's files attached."""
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
    from sqlalchemy.pool import StaticPool
    from models import Base, Company, Email, EmailLead, Lead, LeadContact, contact_key
    from routes import system
    # One connection for every thread: the HTTP test's route runs in another.
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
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
    # The leads module in use (another test may load a second copy of it).
    import routes.leads  # noqa: F401
    monkeypatch.setattr(sys.modules['routes.leads'], '_get_visible_lead_or_404', lambda lead_id, user, db: db.get(Lead, lead_id))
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


def test_uploaded_files_and_the_leads_files_go_out_attached(lead_db, monkeypatch):
    db, system = lead_db
    import job_documents
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from auth import get_current_user
    from database import get_db
    from models import LeadAttachment, LeadJob
    sent = gmail(monkeypatch)
    db.add(LeadJob(id='j1', lead_id='l1', job_order=1))
    db.add_all([LeadAttachment(id='a1', lead_id='l1', file_name='Inventory.csv', content_type='text/csv', file_blob=b'sofa,1'),
                LeadAttachment(id='a2', lead_id='l2', file_name='Theirs.pdf', content_type='application/pdf', file_blob=b'%PDF'),
                LeadAttachment(id='a3', lead_id='l1', file_name='Video link', file_blob=b'', is_external_link=True,
                               external_url='https://example.com/video')])
    db.commit()
    monkeypatch.setattr(job_documents, 'job_document_items', lambda db, job, history=True: [{'id': 'estimate-e1', 'file_name': 'Signed estimate - Josie.pdf'}])
    monkeypatch.setattr(job_documents, 'job_document', lambda db, job, document_id: (b'%PDF-estimate', 'estimate-e1.pdf'))
    app = FastAPI()
    app.include_router(system.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id='u1', role='sales_rep')
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    form = {'to': 'josie@example.com', 'subject': 'Your files', 'html': '<p>Attached</p>', 'lead_files': ['attachment:a1', 'document:j1:estimate-e1']}
    response = client.post('/api/leads/l1/emails', data=form, files=[('files', ('Floor plan.png', b'PNG', 'image/png'))])
    assert response.status_code == 200, response.text
    raw = email_parser.message_from_bytes(base64.urlsafe_b64decode(sent[0]['raw']))
    attached = {part.get_filename(): (part.get_content_type(), part.get_payload(decode=True)) for part in raw.walk() if part.get_filename()}
    assert attached == {'Floor plan.png': ('image/png', b'PNG'), 'Inventory.csv': ('text/csv', b'sofa,1'),
                        'Signed estimate - Josie.pdf': ('application/pdf', b'%PDF-estimate')}
    # Another lead's file, a job document that isn't there, a link, over 25 MB: refused, nothing sent.
    for lead_files, status in ((['attachment:a2'], 404), (['document:j1:invoice'], 404), (['attachment:a3'], 400)):
        assert client.post('/api/leads/l1/emails', data={**form, 'lead_files': lead_files}).status_code == status
    monkeypatch.setattr(system, 'ATTACHMENTS_LIMIT', 5)
    refused = client.post('/api/leads/l1/emails', data={**form, 'lead_files': []}, files=[('files', ('big.bin', b'123456', 'application/octet-stream'))])
    assert refused.status_code == 400 and '25 MB' in refused.json()['detail']
    assert len(sent) == 1


def test_a_refused_email_shows_the_mail_services_own_error_whole(lead_db, monkeypatch):
    db, system = lead_db
    import gmail_mail
    from models import Company, Email
    monkeypatch.setattr(gmail_mail, '_token', lambda company: 'token')
    google = '{"error": {"code": 403, "message": "Request had insufficient authentication scopes.", "status": "PERMISSION_DENIED"}}'
    monkeypatch.setattr(gmail_mail.httpx, 'post', lambda url, headers, json, timeout: SimpleNamespace(status_code=403, text=google))
    user = SimpleNamespace(id='u1', role='sales_rep')
    with pytest.raises(HTTPException) as refused:
        system.send_lead_email('l1', system.LeadEmail(to='josie@example.com', subject='Hi', html='<p>Hi</p>'), user, db)
    assert refused.value.status_code == 502
    assert refused.value.detail == f'Could not send email. Please retry. Gmail error 403: {google}'
    assert db.query(Email).filter_by(direction='out').count() == 0
    # Elsewhere (a customer's code email) the short message alone.
    with pytest.raises(HTTPException) as refused:
        gmail_mail.send(db.get(Company, 'c1'), 'josie@example.com', 'Code', '123456')
    assert refused.value.detail == 'Could not send email. Please retry.'


def test_an_image_written_into_the_email_goes_inline_for_gmail(monkeypatch):
    import base64
    import email
    import gmail_mail
    sent = gmail(monkeypatch)
    png = base64.b64encode(b'logo-bytes').decode()
    company = SimpleNamespace(name='Gorilla', sender_email='sales@gorilla.com')
    html = f'<p><img src="data:image/png;base64,{png}" alt="Gorilla"></p><p>Hi</p><img src=\'data:image/png;base64,{png}\'>'
    gmail_mail.send(company, 'josie@example.com', 'Your estimate', 'Hi', html)
    message = email.message_from_bytes(base64.urlsafe_b64decode(sent[0]['raw']))
    [html_part] = [part for part in message.walk() if part.get_content_type() == 'text/html']
    [image] = [part for part in message.walk() if part.get_content_maintype() == 'image']
    cid = image['Content-ID'].strip('<>')
    body = html_part.get_payload(decode=True).decode()
    # Both copies point to the one inline image; no data: image is left.
    assert body.count(f'cid:{cid}') == 2 and 'data:image' not in body
    assert image.get_payload(decode=True) == b'logo-bytes'


def test_a_picture_sent_beside_the_email_goes_out_inline(lead_db, monkeypatch):
    # The page sends the logo as an image beside the HTML (cid:inline-1), never as a data: image the firewall blocks.
    db, system = lead_db
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from auth import get_current_user
    from database import get_db
    sent = gmail(monkeypatch)
    app = FastAPI()
    app.include_router(system.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id='u1', role='sales_rep')
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    form = {'to': 'josie@example.com', 'subject': 'Hello', 'html': '<p><img src="cid:inline-1" alt="Logo"></p><p>Hi</p>'}
    response = client.post('/api/leads/l1/emails', data=form, files=[('inline_images', ('inline-1', b'logo-bytes', 'image/png'))])
    assert response.status_code == 200, response.text
    raw = email_parser.message_from_bytes(base64.urlsafe_b64decode(sent[0]['raw']))
    [html_part] = [part for part in raw.walk() if part.get_content_type() == 'text/html']
    [image] = [part for part in raw.walk() if part.get_content_maintype() == 'image']
    assert f"cid:{image['Content-ID'].strip('<>')}" in html_part.get_payload(decode=True).decode()
    assert image.get_payload(decode=True) == b'logo-bytes' and not image.get_filename()
    # Anything else beside it is refused, and nothing is sent.
    for name, kind in (('evil', 'image/png'), ('inline-2', 'text/html')):
        assert client.post('/api/leads/l1/emails', data=form, files=[('inline_images', (name, b'x', kind))]).status_code == 400
    assert len(sent) == 1
