"""Message templates picked when writing to a lead: a default text for every company, a company's own text instead
where it has one, filled in with the lead's, company's and rep's details."""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


@pytest.fixture
def setup(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from models import Base, Company, Lead, LeadJob, User
    for name in list(sys.modules):
        if name in ('database', 'routes.leads', 'routes.message_templates', 'libs') or name.startswith('libs.'):
            monkeypatch.delitem(sys.modules, name)
    import importlib
    leads = importlib.import_module('routes.leads')
    templates = importlib.import_module('routes.message_templates')
    monkeypatch.setattr(leads, '_get_visible_lead_or_404', lambda lead_id, user, db: db.get(Lead, lead_id))
    monkeypatch.setattr(leads, '_read_job_route', lambda db, job: ('Norfolk, VA', [], 'Moyock, NC'))
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all([Company(id='movers95', name='Movers 95', phone='240-226-3174', website='https://www.movers95.com', sender_email='sales@movers95.com'), Company(id='gorilla', name='Gorilla Haulers', phone='555-0100'),
                    User(id='eli', name='Eli Jones', email='eli@example.com', phone='555-0199', password_hash='x', role='admin')])
        db.flush()
        db.add_all([Lead(id='a', full_name='Gabrielle Taylor', phone='5512752490', company_id='movers95', assigned_to='eli'),
                    Lead(id='b', full_name='Pat Mover', company_id='gorilla')])
        db.flush()
        db.add(LeadJob(id='j', lead_id='a', job_order=1, move_date='12/23/2026'))
        db.commit()
        yield templates, db, db.get(User, 'eli')
    engine.dispose()


def test_default_text_filled_in_and_a_companys_own_text(setup):
    templates, db, admin = setup
    created = templates.create_template(templates.TemplateInput(name='Follow up', body='Hi @FirstName, this is @RepName from @CompanyName (@CompanyPhone). Moving @Pickup to @Delivery on @MoveDate. Email us at office@movers95.com.'), admin, db)
    filled = templates.lead_templates('a', admin, db)['items']
    assert filled == [{'id': created['id'], 'name': 'Follow up',
                       'text': 'Hi Gabrielle, this is Eli Jones from Movers 95 ((240) 226-3174). Moving Norfolk, VA to Moyock, NC on 12/23/2026. Email us at office@movers95.com.'}]
    # Movers 95 gets its own text; Gorilla Haulers keeps the default.
    templates.save_company_text(created['id'], 'movers95', templates.OverrideInput(body='Movers 95 here, @FirstName!'), admin, db)
    assert templates.lead_templates('a', admin, db)['items'][0]['text'] == 'Movers 95 here, Gabrielle!'
    assert templates.lead_templates('b', admin, db)['items'][0]['text'].startswith('Hi Pat, this is  from Gorilla Haulers')
    listed = templates.list_templates('movers95', admin, db)['templates'][0]
    assert listed['override'] == 'Movers 95 here, @FirstName!' and listed['body'].startswith('Hi @FirstName')
    # Blank: Movers 95 uses the default again.
    templates.save_company_text(created['id'], 'movers95', templates.OverrideInput(body=''), admin, db)
    assert templates.lead_templates('a', admin, db)['items'][0]['text'].startswith('Hi Gabrielle')


def test_email_templates_have_a_subject_and_html_and_stay_apart_from_texts(setup):
    from pydantic import ValidationError
    templates, db, admin = setup
    text = templates.create_template(templates.TemplateInput(name='Text', body='Hi @FirstName'), admin, db)
    email = templates.create_template(templates.TemplateInput(
        channel='email', name='Estimate', subject='Your move on @MoveDate',
        body='<p>Hi <b>@FirstName</b>, write to office@movers95.com</p>'), admin, db)
    # Each list holds its own kind.
    assert [row['id'] for row in templates.lead_templates('a', admin, db)['items']] == [text['id']]
    assert [row['id'] for row in templates.list_templates('', admin, db, channel='email')['templates']] == [email['id']]
    filled = templates.lead_templates('a', admin, db, channel='email')['items']
    assert filled == [{'id': email['id'], 'name': 'Estimate', 'subject': 'Your move on 12/23/2026',
                       'text': '<p>Hi <b>Gabrielle</b>, write to office@movers95.com</p>'}]
    # A detail is escaped in the HTML, never read as HTML.
    from models import Lead
    db.get(Lead, 'a').full_name = '<i>Gabrielle</i> Taylor'
    db.commit()
    assert '&lt;i&gt;Gabrielle&lt;/i&gt;' in templates.lead_templates('a', admin, db, channel='email')['items'][0]['text']
    # A company's own subject and body; a blank subject keeps the default subject.
    templates.save_company_text(email['id'], 'movers95', templates.OverrideInput(subject='Movers 95: @FirstName', body='<p>Own</p>'), admin, db)
    # (The subject is plain text: not escaped.)
    assert templates.lead_templates('a', admin, db, channel='email')['items'][0]['subject'] == 'Movers 95: <i>Gabrielle</i>'
    templates.save_company_text(email['id'], 'movers95', templates.OverrideInput(body='<p>Own</p>'), admin, db)
    assert templates.lead_templates('a', admin, db, channel='email')['items'][0]['subject'].startswith('Your move on')
    # An email template needs a subject; a template stays a text or an email.
    with pytest.raises(ValidationError):
        templates.TemplateInput(channel='email', name='No subject', body='<p>x</p>')
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as refused:
        templates.update_template(text['id'], templates.TemplateInput(channel='email', name='Text', subject='s', body='x'), admin, db)
    assert refused.value.status_code == 400


def test_a_template_for_one_company_only(setup):
    from fastapi import HTTPException
    templates, db, admin = setup
    everyone = templates.create_template(templates.TemplateInput(name='Everyone', body='Hi @FirstName'), admin, db)
    own = templates.create_template(templates.TemplateInput(company_id='movers95', name='Movers 95 only', body='Hi from @CompanyName'), admin, db)
    own_email = templates.create_template(templates.TemplateInput(
        channel='email', company_id='movers95', name='Own email', subject='Hi @FirstName', body='<p>Movers 95</p>'), admin, db)
    assert own['company_id'] == 'movers95' and everyone['company_id'] is None
    # Listed for its company with the templates for every company; not in the default list nor another company's.
    assert [row['id'] for row in templates.list_templates('movers95', admin, db)['templates']] == [everyone['id'], own['id']]
    assert [row['id'] for row in templates.list_templates('', admin, db)['templates']] == [everyone['id']]
    assert [row['id'] for row in templates.list_templates('gorilla', admin, db)['templates']] == [everyone['id']]
    assert [row['id'] for row in templates.list_templates('movers95', admin, db, channel='email')['templates']] == [own_email['id']]
    # The company's leads get it, filled in; another company's leads do not.
    assert [row['text'] for row in templates.lead_templates('a', admin, db)['items']] == ['Hi Gabrielle', 'Hi from Movers 95']
    assert [row['id'] for row in templates.lead_templates('b', admin, db)['items']] == [everyone['id']]
    assert templates.lead_templates('a', admin, db, channel='email')['items'][0]['subject'] == 'Hi Gabrielle'
    # Edited as itself, keeping its company; it has no company version of its own.
    edited = templates.update_template(own['id'], templates.TemplateInput(name='Renamed', body='New text'), admin, db)
    assert (edited['name'], edited['body'], edited['company_id']) == ('Renamed', 'New text', 'movers95')
    with pytest.raises(HTTPException) as refused:
        templates.save_company_text(own['id'], 'movers95', templates.OverrideInput(body='x'), admin, db)
    assert refused.value.status_code == 400
    with pytest.raises(HTTPException) as missing:
        templates.create_template(templates.TemplateInput(company_id='nope', name='X', body='x'), admin, db)
    assert missing.value.status_code == 404
    templates.delete_template(own['id'], admin, db)
    assert [row['id'] for row in templates.list_templates('movers95', admin, db)['templates']] == [everyone['id']]


def test_the_company_logo_shows_in_an_email_and_is_left_out_of_a_text(setup):
    from models import Company
    templates, db, admin = setup
    logo = 'data:image/png;base64,iVBORw0KGgo='
    db.get(Company, 'movers95').logo = logo
    db.commit()
    templates.create_template(templates.TemplateInput(name='Text', body='Hi @FirstName @CompanyLogo'), admin, db)
    templates.create_template(templates.TemplateInput(channel='email', name='Email', subject='Hi @CompanyLogo',
                                                      body='<p>@CompanyLogo</p><p>Hi @FirstName</p>'), admin, db)
    email = templates.lead_templates('a', admin, db, channel='email')['items'][0]
    assert email['text'] == (f'<p><img src="{logo}" alt="Movers 95" style="max-height:64px;max-width:200px;height:auto;width:auto">'
                             '</p><p>Hi Gabrielle</p>')
    # Not in a subject or a text: those are plain text.
    assert email['subject'] == 'Hi '
    assert templates.lead_templates('a', admin, db)['items'][0]['text'] == 'Hi Gabrielle '
    # Offered in the @ list for emails only; a company with no logo: nothing.
    assert 'CompanyLogo' in [row['token'] for row in templates.list_templates('', admin, db, channel='email')['placeholders']]
    assert 'CompanyLogo' not in [row['token'] for row in templates.list_templates('', admin, db)['placeholders']]
    db.get(Company, 'movers95').logo = None
    db.commit()
    assert templates.lead_templates('a', admin, db, channel='email')['items'][0]['text'] == '<p></p><p>Hi Gabrielle</p>'


def test_deleting_a_template_removes_company_texts(setup):
    from models import MessageTemplateOverride
    templates, db, admin = setup
    created = templates.create_template(templates.TemplateInput(name='One', body='x'), admin, db)
    templates.save_company_text(created['id'], 'movers95', templates.OverrideInput(body='y'), admin, db)
    templates.delete_template(created['id'], admin, db)
    assert templates.lead_templates('a', admin, db)['items'] == []
    assert db.query(MessageTemplateOverride).count() == 0


def test_only_an_at_starting_a_word_is_a_field(setup):
    templates, _, _ = setup
    values = {'FirstName': 'Gabrielle', 'RepName': 'Eli Jones'}
    assert templates.fill('Hi @FirstName, (@RepName) sales@FirstName.com @Unknown', values) == 'Hi Gabrielle, (Eli Jones) sales@FirstName.com @Unknown'


def test_blank_name_or_text_is_refused(setup):
    import pydantic
    templates, _, _ = setup
    for name, body in (('   ', 'text'), ('Name', '  \n ')):
        with pytest.raises(pydantic.ValidationError):
            templates.TemplateInput(name=name, body=body)


def test_every_field_in_the_list_is_filled_in(setup):
    from models import Lead
    templates, db, admin = setup
    lead = db.get(Lead, 'a')
    lead.volume, lead.weight, lead.move_size, lead.move_type, lead.referral_source = 286, 2002.5, '2 bedroom', 'long_distance', 'Facebook'
    db.commit()
    from template_fields import fields
    tokens = [token for token, _, _ in fields()]
    body = ' | '.join('@' + token for token in tokens)
    templates.create_template(templates.TemplateInput(name='All', body=body), admin, db)
    text = templates.lead_templates('a', admin, db)['items'][0]['text']
    assert not any('@' + token in text for token in tokens)  # Every field was replaced.
    filled = dict(zip(tokens, text.split(' | ')))
    assert filled['FirstName'] == 'Gabrielle' and filled['LastName'] == 'Taylor'
    assert filled['LeadPhone'] == '(551) 275-2490' and filled['MoveType'] == 'Long Distance'
    assert filled['Volume'] == '286 cu ft' and filled['Weight'] == '2,002.50 lb' and filled['MoveSize'] == '2 bedroom'
    # Eli is an admin: his name, with the company's phone and email, not his profile's.
    assert filled['RepName'] == 'Eli Jones' and filled['RepPhone'] == '(240) 226-3174' and filled['RepEmail'] == 'sales@movers95.com'
    assert filled['JobNumber'].endswith('-1') and filled['ReferralSource'] == 'Facebook'
    assert filled['CompanyWebsite'] == 'https://www.movers95.com'


def test_a_sales_reps_own_phone_and_email(setup):
    from models import Lead, User
    templates, db, admin = setup
    db.add(User(id='sam', name='Sam Rep', email='sam@example.com', phone='2029372625', password_hash='x', role='sales_rep'))
    db.get(Lead, 'a').assigned_to = 'sam'
    db.commit()
    templates.create_template(templates.TemplateInput(name='Call', body='@RepName: @RepPhone, @RepEmail'), admin, db)
    assert templates.lead_templates('a', admin, db)['items'][0]['text'] == 'Sam Rep: (202) 937-2625, sam@example.com'


def test_a_new_column_is_offered_by_itself_and_internal_ones_never():
    from sqlalchemy import Column, String
    from models import Company
    from template_fields import fields
    offered = {token for token, _, _ in fields()}
    assert {'CompanyWebsite', 'CompanyOfficeAddress', 'MoveSize', 'CrewSize'} <= offered
    # (The logo is offered as an image for emails, built in: not its saved column.)
    for internal in ('CompanyColor', 'RepPasswordHash', 'RepRole', 'Notes', 'ForemanNotes', 'Source', 'CompanyAircallName'):
        assert internal not in offered
    # A column added later: offered with no code change; a secret one is not.
    table = Company.__table__
    added = [Column('yelp_link', String(255)), Column('api_secret', String(255))]
    for column in added:
        table.append_column(column)
    try:
        offered = {(token, label, group) for token, label, group in fields()}
        assert ('CompanyYelpLink', 'Yelp link', 'Company info') in offered
        assert not any(token == 'CompanyApiSecret' for token, _, _ in offered)
    finally:
        for column in added:
            table._columns.remove(column)


def test_the_at_list_offers_only_fields_turned_on(setup):
    from fastapi import HTTPException
    from models import MessageTemplateField
    from template_fields import BUILT_IN
    templates, db, admin = setup
    offered = lambda: [item['token'] for item in templates.list_templates('', admin, db)['placeholders']]
    # With nothing saved: the built-in fields are on, the columns (like one added later) are off.
    from template_fields import HTML_FIELDS
    # (A text's list: the built-in fields but the logo, which is for emails.)
    assert set(offered()) == {token for token, *_ in BUILT_IN} - HTML_FIELDS and 'CompanyWebsite' not in offered()
    templates.set_field('CompanyWebsite', templates.FieldInput(enabled=True), admin, db)
    assert 'CompanyWebsite' in offered()
    listed = {item['token']: item['enabled'] for item in templates.list_fields(admin, db)['fields']}
    assert listed['FirstName'] and listed['CompanyWebsite'] and not listed['CompanyOfficeAddress']
    # Off again: gone from the @ list, but a template using it still fills it in.
    templates.set_field('FirstName', templates.FieldInput(enabled=False), admin, db)
    assert 'FirstName' not in offered()
    templates.create_template(templates.TemplateInput(name='Hi', body='Hi @FirstName'), admin, db)
    assert templates.lead_templates('a', admin, db)['items'][0]['text'] == 'Hi Gabrielle'
    assert db.get(MessageTemplateField, 'FirstName').enabled is False
    with pytest.raises(HTTPException):
        templates.set_field('NoSuchField', templates.FieldInput(enabled=True), admin, db)


def test_customer_links_only_when_they_open(setup, monkeypatch):
    import json
    from datetime import datetime, timedelta
    from models import LeadLiveSwitch, PublicMoveAccess
    templates, db, admin = setup
    monkeypatch.setenv('PUBLIC_MOVE_ORIGIN', 'https://moves.example.com')
    templates.create_template(templates.TemplateInput(name='Links', body='Page: @CustomerLink | Video: @ParticipantLink'), admin, db)
    text = lambda: templates.lead_templates('a', admin, db)['items'][0]['text']
    # No customer page yet: a template using the link makes it, as the Estimate button does; no video call, no link.
    first = text()
    access = db.query(PublicMoveAccess).filter_by(lead_id='a').one()
    # The short link (/move/s/<code>), which opens the full one.
    short = f'https://moves.example.com/move/s/{access.short_code}'
    assert len(access.short_code) == 10 and first == f'Page: {short} | Video: '
    # The same page every time after.
    assert text() == first and db.query(PublicMoveAccess).filter_by(lead_id='a').count() == 1
    db.add(LeadLiveSwitch(lead_id='a', details=json.dumps({'participantJoinUrl': 'https://api.production.liveswitch.com/contact/s/3cjkh9py',
                                                            'hostJoinUrl': 'https://host.example/never-sent'})))
    db.commit()
    assert text() == f'Page: {short} | Video: https://api.production.liveswitch.com/contact/s/3cjkh9py'
    # Revoked or expired: the page would refuse it, so it is not sent, and no other page is made.
    access.revoked = True
    db.commit()
    assert text().startswith('Page:  | Video: https://api.production.liveswitch.com/')
    access.revoked, access.expires_at = False, datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    assert text().startswith('Page:  | Video:')
    assert db.query(PublicMoveAccess).filter_by(lead_id='a').count() == 1
    assert 'host.example' not in text()


def test_automatic_texts_get_the_customer_link_only_when_they_use_it(setup, monkeypatch):
    """{customer_link} in the welcome and rep assignment texts: the lead's customer page link, made when it has none;
    a text without it makes no page."""
    from models import Lead, PublicMoveAccess
    from routes.leads import _customer_link_value
    from routes.templates import render_template
    templates, db, admin = setup
    monkeypatch.setenv('PUBLIC_MOVE_ORIGIN', 'https://moves.example.com')
    lead = db.get(Lead, 'a')
    assert _customer_link_value('Hi {first_name}', lead, db) == {}
    assert db.query(PublicMoveAccess).filter_by(lead_id='a').count() == 0
    template = 'Hi {first_name}, start here: {customer_link}'
    text = render_template(template, first_name='Pat', **_customer_link_value(template, lead, db))
    access = db.query(PublicMoveAccess).filter_by(lead_id='a').one()
    short = f'https://moves.example.com/move/s/{access.short_code}'
    assert text == f'Hi Pat, start here: {short}'
    # Sent again: the same page and the same short link.
    assert _customer_link_value(template, lead, db) == {'customer_link': short}
    assert db.query(PublicMoveAccess).filter_by(lead_id='a').count() == 1


def test_an_automatic_text_is_sent_only_complete():
    """Every {placeholder} filled, or no message: never a partly filled text, and no stand-in value."""
    from routes.templates import complete_message
    template = 'Hi {first_name}, start here: {customer_link}. {company_name}'
    assert complete_message(template, first_name='Pat', customer_link='https://moves.example.com/move/1', company_name='Gorilla') == (
        'Hi Pat, start here: https://moves.example.com/move/1. Gorilla', [])
    # A lead without a SmartMoving id gets a text that does not use one...
    assert complete_message(template, first_name='Pat', customer_link='https://x', company_name='G', smartmoving_id='')[0] is not None
    # ...and no text that does, or any text with a value missing.
    assert complete_message('Inventory: https://portal.smartmoving.com/home/inventory/{smartmoving_id}/welcome', smartmoving_id='') == (None, ['smartmoving_id'])
    assert complete_message(template, first_name='', customer_link='', company_name='Gorilla') == (None, ['customer_link', 'first_name'])



def test_the_short_link_opens_the_full_link_while_the_page_opens(setup, monkeypatch):
    from datetime import datetime, timedelta
    from models import Lead, PublicMoveAccess
    from routes.public_moves import open_short_link, public_url
    from template_fields import customer_page_link
    templates, db, admin = setup
    monkeypatch.setenv('PUBLIC_MOVE_ORIGIN', 'https://moves.example.com')
    link = customer_page_link(db, db.get(Lead, 'a'))
    db.commit()
    access = db.query(PublicMoveAccess).filter_by(lead_id='a').one()
    assert link == f'https://moves.example.com/move/s/{access.short_code}'
    response = open_short_link(access.short_code, db)
    assert response.status_code == 302 and response.headers['location'] == public_url(access)
    # Revoked, expired, unknown or malformed: no page.
    access.revoked = True
    db.commit()
    assert open_short_link(access.short_code, db).status_code == 404
    access.revoked, access.expires_at = False, datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    assert open_short_link(access.short_code, db).status_code == 404
    assert open_short_link('AAAAAAAAAA', db).status_code == 404 and open_short_link("x' or 1=1", db).status_code == 404
