"""Deleting leads, one or several: everything under them goes, in one statement; other leads and signed ones stay."""
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')

NOW = datetime(2026, 12, 31, 12)
ADMIN = SimpleNamespace(id='admin', name='Admin', role='admin')
SIGNED_TABLES = {'estimate_signatures', 'bill_of_lading_signatures', 'signed_pdf_archive'}


def statement_parts(sql):
    """The named parts of a WITH statement, and its final SELECT."""
    parts, at = [], sql.index('WITH ') + 5
    while match := re.compile(r'\s*(\w+) AS \(').match(sql, at):
        depth, end = 1, match.end()
        while depth:
            depth += {'(': 1, ')': -1}.get(sql[end], 0)
            end += 1
        parts.append((match[1], sql[match.end():end - 1]))
        at = end + 1 if sql[end] == ',' else end
    return parts, sql[at:]


def run_on_sqlite(db, sql, params):
    """SQLite cannot delete inside WITH. Its parts run one by one, with the links between tables checked at the end, as
    Postgres checks them at the end of the one statement."""
    from sqlalchemy import text
    from sqlalchemy.orm import Session
    run = lambda part: Session.execute(db, text(part), params if ':' in part else {})
    sql = sql.replace('= ANY(:lead_ids)', 'IN (SELECT value FROM json_each(:lead_ids))')
    sql = re.sub(r'= ANY\(ARRAY(\(SELECT [^()]+\))\)', r'IN \1', sql)  # SQLite has no arrays.
    params = {**params, 'lead_ids': json.dumps(params['lead_ids'])}
    parts, select = statement_parts(sql)
    if not db.connection().connection.driver_connection.in_transaction:
        run('BEGIN')
    run('PRAGMA defer_foreign_keys = ON')
    for name, part in parts:
        if name in ('allowed', 'target'):  # Read at the start, as in Postgres: later parts see the leads as they were.
            run(f'DROP TABLE IF EXISTS temp.{name}')
            run(f'CREATE TEMP TABLE {name} AS ' + part)
            continue
        if name == 'charges':  # SQLite has no DELETE ... USING.
            table, where = re.fullmatch(r'DELETE FROM (\w+) USING lead_jobs\s+WHERE (.+)', part, re.S).groups()
            part = f'DELETE FROM {table} WHERE EXISTS (SELECT 1 FROM lead_jobs WHERE {where})'
        result = run(part)
        if 'RETURNING ' in part:
            columns = part.split('RETURNING ')[1].split(', ')
            rows = [row._asdict() for row in result]
            run(f'DROP TABLE IF EXISTS temp.{name}')
            run(f'CREATE TEMP TABLE {name} ({", ".join(columns)})')
            for row in rows:
                Session.execute(db, text(f'INSERT INTO {name} VALUES ({", ".join(":" + column for column in columns)})'), row)
    return run(select)


@pytest.fixture
def leads(monkeypatch):
    from botocore.exceptions import ClientError

    def no_aws(*args, **kwargs):  # Nothing here may even try to reach AWS.
        raise ClientError({}, 'blocked')
    monkeypatch.setattr('boto3.client', no_aws)
    import importlib
    for name in list(sys.modules):
        if name in ('config', 'database', 'routes.leads', 'libs') or name.startswith('libs.'):
            monkeypatch.delitem(sys.modules, name)
    module = importlib.import_module('routes.leads')
    module.deleted_files = []
    monkeypatch.setattr(module, '_delete_s3_urls', module.deleted_files.extend)
    return module


@pytest.fixture
def db(leads):
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import Session
    from models import Base, Company, User, UserCompany

    class CountingSession(Session):
        queries = 0

        def execute(self, statement, params=None, **kwargs):
            self.queries += 1
            if statement is leads.DELETE_LEADS_SQL:
                return run_on_sqlite(self, statement.text, params)
            return super().execute(statement, params, **kwargs)

    engine = create_engine('sqlite://')
    event.listen(engine, 'connect', lambda connection, _: (
        connection.execute('PRAGMA foreign_keys = ON'),
        connection.create_function('right', 2, lambda value, size: None if value is None else value[-size:])))
    Base.metadata.create_all(engine)
    with CountingSession(engine) as session:
        session.add_all([Company(id='co', name='Movers'), Company(id='other', name='Not theirs'),
                         User(id='admin', name='Admin', email='admin@example.com', password_hash='x', role='admin')])
        session.flush()
        session.add(UserCompany(user_id='admin', company_id='co'))
        session.commit()
        yield session
    engine.dispose()


def add_lead(db, lead_id, smartmoving_id=None, company_id='co'):
    """A lead with a row in every table the delete handles, and in some that go with the lead's own row."""
    import models as m
    db.add(m.Lead(id=lead_id, full_name=lead_id, company_id=company_id, smartmoving_id=smartmoving_id))
    db.flush()
    db.add(m.LeadJob(id=f'{lead_id}-job', lead_id=lead_id, job_order=1, company_id=company_id))
    db.flush()
    file = lambda name, source: m.LeadAttachment(
        id=f'{lead_id}-{name}', lead_id=lead_id, job_id=f'{lead_id}-job', file_name=name, file_blob=b'',
        external_url=f'https://files/{lead_id}/{name}', external_source=source)
    chat = dict(client_identifier=lead_id, company_identifier='page')
    db.add_all([
        file('photo', 'crm_s3'), file('chat', ' Meta_S3 '), file('link', 'smartmoving'), file('plain', None),
        m.LeadJobCharge(id=f'{lead_id}-charge', job_id=f'{lead_id}-job', name='Labor'),
        m.Task(id=f'{lead_id}-task', lead_id=lead_id, title='Call'),
        m.AutoAssignEvent(lead_id=lead_id, assignment_mode='auto'),
        m.OutreachEvent(lead_id=lead_id, smartmoving_id=smartmoving_id or '', outreach_type='due'),
        m.CommunicationAssociation(channel='sms', lead_id=lead_id, company_id=company_id, created_by='admin', **chat),
        m.Followup(note_id=f'{lead_id}-note', smartmoving_id=smartmoving_id or ''),
        m.SentMessage(smartmoving_id=smartmoving_id or '', message_type=f'day_2_{lead_id}', channel='aircall'),
        m.MessageState(channel='sms', message_id=lead_id, lead_id=lead_id, direction='inbound', occurred_at=NOW, **chat),
        m.MissedCallState(call_id=lead_id, lead_id=lead_id, first_missed_at=NOW, latest_missed_at=NOW, **chat),
        m.LeadContact(id=f'{lead_id}-contact', lead_id=lead_id, kind='phone', value='1', normalized='1'),
        m.LeadPayment(lead_id=lead_id, **required(m.LeadPayment)),
    ])
    db.commit()


def required(model):
    """A value for each required column that has no default."""
    values = {}
    for column in model.__table__.columns:
        if column.nullable or column.default or column.server_default or column.foreign_keys or column.primary_key:
            continue
        kind = column.type.python_type
        values[column.name] = {str: 'x', bytes: b'x', datetime: NOW}.get(kind, 0)
    return values


def everything(db):
    from sqlalchemy import select
    from models import Base
    return {table.name: sorted(map(repr, db.connection().execute(select(table)).all())) for table in Base.metadata.sorted_tables}


def test_everything_under_the_lead_goes_and_nothing_else(leads, db):
    add_lead(db, 'keep', 'sm-2')
    before = everything(db)
    add_lead(db, 'gone', 'sm-1')
    assert leads.delete_lead('gone', ADMIN, db) == {'ok': True, 'deleted_lead_id': 'gone'}
    after = everything(db)
    # The customer's messages and missed calls stay, no longer on a lead.
    for table in ('message_states', 'missed_call_states'):
        left = [row for row in after[table] if row not in before[table]]
        assert len(left) == 1 and len(after[table]) == 2
        before.pop(table), after.pop(table)
    from models import MessageState, MissedCallState
    for model in (MessageState, MissedCallState):
        assert {row.client_identifier: row.lead_id for row in db.query(model)} == {'gone': None, 'keep': 'keep'}
    assert after == before


def test_only_our_stored_files_are_removed(leads, db):
    add_lead(db, 'gone')
    leads.delete_lead('gone', ADMIN, db)
    assert sorted(leads.deleted_files) == ['https://files/gone/chat', 'https://files/gone/photo']


def test_a_file_that_cannot_be_removed_does_not_stop_the_delete(leads, db, monkeypatch):
    from models import Lead
    tried = []

    def fail(urls):
        tried.extend(urls)
        raise RuntimeError('storage is down')
    monkeypatch.setattr(leads, '_delete_s3_urls', fail)
    add_lead(db, 'gone')
    assert leads.delete_lead('gone', ADMIN, db)['ok']
    assert len(tried) == 2 and db.get(Lead, 'gone') is None


@pytest.mark.parametrize('smartmoving_id', [None, '', '  '])
def test_a_lead_without_smartmoving_leaves_other_rows_without_it(leads, db, smartmoving_id):
    from models import Followup, OutreachEvent, SentMessage
    add_lead(db, 'keep')
    add_lead(db, 'gone', smartmoving_id)
    kept = [db.query(model).count() for model in (Followup, SentMessage)]
    leads.delete_lead('gone', ADMIN, db)
    assert [db.query(model).count() for model in (Followup, SentMessage)] == kept
    assert [row.lead_id for row in db.query(OutreachEvent)] == ['keep']


@pytest.mark.parametrize('model', ['EstimateSignature', 'SignedPdfArchive'])
def test_a_signed_lead_is_not_deleted(leads, db, model):
    import models
    add_lead(db, 'signed', 'sm-1')
    signature = getattr(models, model)
    db.add(signature(lead_id='signed', job_id='signed-job', **required(signature)))
    db.commit()
    before = everything(db)
    with pytest.raises(HTTPException) as error:
        leads.delete_lead('signed', ADMIN, db)
    assert error.value.status_code == 500
    assert everything(db) == before and leads.deleted_files == []


def test_only_an_admin_deletes_and_only_their_companies_leads(leads, db):
    add_lead(db, 'mine', 'sm-1')
    add_lead(db, 'theirs', 'sm-2', company_id='other')
    before = everything(db)
    rep = SimpleNamespace(id='admin', name='Rep', role='sales_rep')
    for call, status in ((lambda: leads.delete_lead('mine', rep, db), 403),
                         (lambda: leads.delete_lead_by_smartmoving('sm-1', rep, db), 403),
                         (lambda: delete_several(leads, db, 'mine', user=rep), 403),
                         (lambda: leads.delete_lead('theirs', ADMIN, db), 404),
                         (lambda: leads.delete_lead_by_smartmoving('sm-2', ADMIN, db), 404)):
        with pytest.raises(HTTPException) as error:
            call()
        assert error.value.status_code == status
    assert everything(db) == before


def test_delete_by_smartmoving_id(leads, db):
    from models import Lead
    add_lead(db, 'gone', 'sm-1')
    assert leads.delete_lead_by_smartmoving('sm-1', ADMIN, db) == {'ok': True, 'deleted_lead_id': 'gone'}
    assert db.query(Lead).count() == 0


def test_an_admin_of_no_company_deletes_any_lead_and_a_lead_of_no_company_is_deleted(leads, db):
    from models import Lead, UserCompany
    db.add(Lead(id='nobodys', full_name='No company'))
    add_lead(db, 'gone', company_id='other')
    leads.delete_lead('nobodys', ADMIN, db)
    db.query(UserCompany).delete()
    db.commit()
    leads.delete_lead('gone', ADMIN, db)
    assert db.query(Lead).count() == 0


def test_a_delete_takes_one_query(leads, db):
    """The login's own query is before it."""
    add_lead(db, 'gone', 'sm-1')
    db.queries = 0
    leads.delete_lead('gone', ADMIN, db)
    assert db.queries == 1


def delete_several(leads, db, *lead_ids, user=ADMIN):
    return leads.delete_leads(leads.DeleteLeadsRequest(lead_ids=list(lead_ids)), user, db)


def test_several_leads_go_together_and_nothing_else(leads, db):
    from models import EstimateSignature, LeadUpdateLog
    add_lead(db, 'keep', 'sm-1')
    add_lead(db, 'theirs', 'sm-2', company_id='other')
    add_lead(db, 'signed', 'sm-3')
    db.add(EstimateSignature(lead_id='signed', job_id='signed-job', **required(EstimateSignature)))
    db.commit()
    before = everything(db)
    for number in range(50):
        add_lead(db, f'gone{number}', f'sm-gone-{number}')
    gone = [f'gone{number}' for number in range(50)]
    db.queries = 0
    result = delete_several(leads, db, *gone, 'signed', 'theirs', 'deleted-before')
    assert db.queries == 2  # The delete, and the change log of all of them.
    assert sorted(result['deleted_lead_ids']) == sorted(gone) and result['signed_lead_ids'] == ['signed']
    # Each lead's own stored files, once.
    assert sorted(leads.deleted_files) == sorted(f'https://files/{lead}/{name}' for lead in gone for name in ('photo', 'chat'))
    logs = db.query(LeadUpdateLog).all()
    assert sorted(log.lead_id for log in logs) == sorted(gone)
    assert {(log.actor_user_id, log.actor_name, log.method, log.endpoint) for log in logs} == {('admin', 'Admin', 'POST', '/api/leads/delete')}
    after = everything(db)
    for table in ('message_states', 'missed_call_states', 'lead_update_logs'):
        before.pop(table), after.pop(table)
    assert after == before


@pytest.mark.parametrize('model', ['EstimateSignature', 'SignedPdfArchive', 'BillOfLadingSignature'])
def test_only_signed_leads_picked_deletes_nothing(leads, db, model):
    import models
    add_lead(db, 'signed')
    if model == 'BillOfLadingSignature':
        db.add(models.Lead(id='x', full_name='x'))
        db.flush()
        db.add(models.LeadJob(id='xj', lead_id='x', job_order=1))
        db.flush()
        db.add(models.EstimateSignature(id='e', lead_id='x', job_id='xj', **required(models.EstimateSignature)))
        db.flush()
    extra = {'estimate_signature_id': 'e'} if model == 'BillOfLadingSignature' else {}
    signature = getattr(models, model)
    db.add(signature(lead_id='signed', job_id='signed-job', **required(signature), **extra))
    db.commit()
    before = everything(db)
    assert delete_several(leads, db, 'signed') == {'ok': True, 'deleted_lead_ids': [], 'signed_lead_ids': ['signed']}
    assert everything(db) == before


def test_stored_files_are_removed_a_thousand_at_a_time(leads, monkeypatch):
    monkeypatch.undo()
    calls = []
    client = SimpleNamespace(delete_objects=lambda **sent: calls.append(sent) or {})
    monkeypatch.setattr('boto3.client', lambda name: client)
    monkeypatch.setenv('ATTACHMENTS_BUCKET', 'ours')
    leads._delete_s3_urls([f's3://ours/leads/{n}.jpg' for n in range(1001)] + ['s3://other/a.jpg', 'https://ours/b.jpg'])
    assert [(call['Bucket'], len(call['Delete']['Objects'])) for call in calls] == [('ours', 1000), ('ours', 1)]
    assert calls[0]['Delete']['Objects'][0] == {'Key': 'leads/0.jpg'}


def test_every_table_linked_to_a_lead_is_handled(leads):
    """A new table linked to a lead, its jobs or its files must go with it (ON DELETE CASCADE) or be in the statement:
    otherwise Postgres refuses to delete a lead that has a row in it."""
    from models import Base
    handled = set(re.findall(r'(?:DELETE FROM|UPDATE) (\w+)', leads.DELETE_LEADS_SQL.text))
    missing = {table.name for table in Base.metadata.tables.values() for key in table.foreign_keys
               if key.column.table.name in handled and key.ondelete not in ('CASCADE', 'SET NULL')} - handled
    assert missing == SIGNED_TABLES
