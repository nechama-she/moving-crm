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
    monkeypatch.setattr(gmail_mail, 'send', lambda company, to, subject, text, html: sent.append((company.sender_email, to, subject)))
    monkeypatch.setattr(customer_email_auth, 'ses_client', lambda: (_ for _ in ()).throw(AssertionError('SES used')))
    company = SimpleNamespace(name='Gorilla Haulers', sender_email='sales@gorillahaulers.com', mail_provider='google')
    customer_email_auth.send_company_email('josie@example.com', 'Welcome', 'Hello', company)
    assert sent == [('sales@gorillahaulers.com', 'josie@example.com', 'Welcome')]


def test_other_companies_still_send_through_ses(monkeypatch):
    import customer_email_auth
    calls = []
    monkeypatch.setattr(customer_email_auth, 'ses_client', lambda: SimpleNamespace(send_email=lambda **kwargs: calls.append(kwargs)))
    company = SimpleNamespace(name='Movers 95', sender_email='sales@movers95.com', mail_provider='')
    customer_email_auth.send_company_email('josie@example.com', 'Welcome', 'Hello', company)
    assert len(calls) == 1
