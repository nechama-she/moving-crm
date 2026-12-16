"""The Inbox's emails: one row per lead with emails, newest first, showing its latest email; paged by cursor."""
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


@pytest.fixture
def db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from models import Base, Company, Email, EmailLead, Lead, User
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Company(id='c1', name='Gorilla Haulers'))
        session.add_all([User(id=user_id, name=user_id, email=f'{user_id}@example.com', role=role, password_hash='x')
                         for user_id, role in (('admin', 'admin'), ('eli', 'sales_rep'), ('crew', 'dispatch'))])
        session.add_all([Lead(id='one', full_name='One', company_id='c1', assigned_to='eli'),
                         Lead(id='two', full_name='Two', company_id='c1')])
        session.flush()
        start = datetime(2026, 12, 1, 9)
        for index, (lead_id, direction, subject) in enumerate([('one', 'in', 'Old question'), ('two', 'in', 'Their move'),
                                                               ('one', 'out', 'Your estimate')]):
            session.add(Email(id=f'e{index}', company_id='c1', gmail_message_id=f'g{index}', thread_id='t', direction=direction,
                              subject=subject, body_text='body', sent_at=start + timedelta(hours=index)))
            session.flush()
            session.add(EmailLead(email_id=f'e{index}', lead_id=lead_id))
        session.commit()
        yield session
    engine.dispose()


def test_one_row_per_lead_newest_first_with_its_latest_email_paged(db):
    from models import User
    from routes import chats
    admin = db.get(User, 'admin')

    rows = chats.get_latest_emails(cursor='', limit=20, user=admin, db=db)['items']
    assert [(row['lead_id'], row['client'], row['rep'], row['company'], row['message'], row['direction'], row['platform'])
            for row in rows] == [('one', 'One', 'eli', 'Gorilla Haulers', 'Your estimate', 'outbound', 'email'),
                                 ('two', 'Two', '', 'Gorilla Haulers', 'Their move', 'inbound', 'email')]
    first = chats.get_latest_emails(cursor='', limit=1, user=admin, db=db)
    second = chats.get_latest_emails(cursor=first['next_cursor'], limit=1, user=admin, db=db)
    assert [row['lead_id'] for row in first['items'] + second['items']] == ['one', 'two']
    assert (first['has_more'], second['has_more'], second['next_cursor']) == (True, False, '')

    # A rep: their own leads only.
    assert [row['lead_id'] for row in chats.get_latest_emails(cursor='', limit=20, user=db.get(User, 'eli'), db=db)['items']] == ['one']
    with pytest.raises(HTTPException) as refused:
        chats.get_latest_emails(cursor='', limit=20, user=db.get(User, 'crew'), db=db)
    assert refused.value.status_code == 403
