"""The welcome Messenger/Instagram message: to a new lead that came from Meta, from the company's page, from the
company's template (else the system default), never partly filled, not sent on a dry run, and recorded either way as
a welcome_meta outreach event with the message it sends or would send."""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


@pytest.fixture
def db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from models import AppSetting, Base, Company, Lead
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Company(id='c', name='Gorilla Haulers', phone='202-937-2625', facebook_page_id='page-1'))
        session.add(AppSetting(key='meta_system_default.welcome_meta', value='Hi {first_name}, thanks for reaching out to {company_name}.'))
        session.add(Lead(id='lead', full_name='Chaim Gluckowsky', company_id='c', facebook_user_id='psid-1', smartmoving_id='sm-1'))
        session.commit()
        yield session
    engine.dispose()


@pytest.fixture
def sent(monkeypatch):
    import routes.meta.messenger as messenger
    messages = []
    monkeypatch.setattr(messenger, 'send_meta_message', lambda user_id, text, page_id: messages.append((user_id, text, page_id)))
    monkeypatch.setenv('WELCOME_META_DRY_RUN', 'false')
    return messages


def event(db):
    from models import Company, Lead
    from routes.leads import _welcome_meta_event
    from routes.templates import META, company_templates
    return _welcome_meta_event(db.get(Lead, 'lead'), db.get(Company, 'c'), db, company_templates(db, 'c', META)['welcome_meta'])


def test_the_welcome_message_is_filled_sent_and_recorded(db, sent):
    recorded = event(db)
    assert sent == [('psid-1', 'Hi Chaim, thanks for reaching out to Gorilla Haulers.', 'page-1')]
    assert (recorded.outreach_type, recorded.qualification_reason, recorded.dry_run, recorded.lead_id) == ('welcome_meta', 'ok', False, 'lead')
    assert recorded.message == 'Hi Chaim, thanks for reaching out to Gorilla Haulers.' and recorded.messenger


def test_a_dry_run_sends_nothing_and_records_what_would_go(db, sent, monkeypatch):
    monkeypatch.delenv('WELCOME_META_DRY_RUN')  # Dry run unless turned off.
    recorded = event(db)
    assert sent == []
    assert recorded.dry_run and recorded.message == 'Hi Chaim, thanks for reaching out to Gorilla Haulers.'


def test_a_dry_run_fills_the_real_customer_link_as_live(db, sent, monkeypatch):
    import importlib
    from models import AppSetting
    # The module the welcome code reads (sys.modules), even when an earlier test loaded it again.
    leads = importlib.import_module('routes.leads')
    monkeypatch.setenv('WELCOME_META_DRY_RUN', 'true')
    monkeypatch.setattr(leads, '_customer_link_value', lambda *args: {'customer_link': 'https://example.com/m/abc'})
    db.get(AppSetting, 'meta_system_default.welcome_meta').value = 'Your page: {customer_link}'
    db.commit()
    assert event(db).message == 'Your page: https://example.com/m/abc' and sent == []


def test_a_companys_own_message_is_used_before_the_system_default(db, sent):
    from models import CompanyMessageTemplate
    db.add(CompanyMessageTemplate(company_id='c', welcome_meta='Welcome, {first_name}'))
    db.commit()
    assert event(db).message == 'Welcome, Chaim'


def test_no_event_for_a_lead_not_from_meta(db, sent):
    from models import Lead
    db.get(Lead, 'lead').facebook_user_id = None
    assert event(db) is None and sent == []


@pytest.mark.parametrize('change, reason', [
    (lambda db, Company, AppSetting: setattr(db.get(Company, 'c'), 'facebook_page_id', None), 'no_facebook_page'),
    (lambda db, Company, AppSetting: db.delete(db.get(AppSetting, 'meta_system_default.welcome_meta')), 'no_template'),
    (lambda db, Company, AppSetting: setattr(db.get(Company, 'c'), 'name', ''), 'no value for company_name'),
])
def test_not_sent_and_recorded_why(db, sent, change, reason):
    from models import AppSetting, Company
    change(db, Company, AppSetting)
    db.commit()
    recorded = event(db)
    assert sent == [] and recorded.qualification_reason == reason and recorded.message == '' and not recorded.qualified


def test_a_failed_send_is_recorded_and_does_not_stop_the_lead(db, monkeypatch):
    import routes.meta.messenger as messenger
    monkeypatch.setenv('WELCOME_META_DRY_RUN', 'false')
    def fail(*args):
        raise RuntimeError('Meta is down')
    monkeypatch.setattr(messenger, 'send_meta_message', fail)
    assert event(db).qualification_reason == 'send_failed'


def connect_welcome(db, user_id='chat-1'):
    from models import Lead
    from routes.leads import send_welcome_meta_on_connect
    send_welcome_meta_on_connect(db.get(Lead, 'lead'), user_id, db)


def test_a_connected_chat_gets_the_welcome_message(db, sent):
    from models import Lead, OutreachEvent
    db.get(Lead, 'lead').facebook_user_id = None  # Connected from the chat, not from the ad.
    db.commit()
    connect_welcome(db)
    assert sent == [('chat-1', 'Hi Chaim, thanks for reaching out to Gorilla Haulers.', 'page-1')]
    assert db.query(OutreachEvent).one().outreach_type == 'welcome_meta'

