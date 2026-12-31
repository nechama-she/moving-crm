"""A request reads its user once: the logs, the global check and the route share it."""
import importlib
import os
import sys
from pathlib import Path

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')
LEAD = '11111111-1111-1111-1111-111111111111'


@pytest.fixture
def crm(monkeypatch):
    """The real app from main.py on a database in memory, with AWS blocked."""
    from botocore.exceptions import ClientError
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    def no_aws(*args, **kwargs):  # Nothing here may even try to reach AWS.
        raise ClientError({}, 'blocked')
    monkeypatch.setattr('boto3.client', no_aws)
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    saved = dict(sys.modules)
    backend = {path.stem for path in (ROOT / 'backend').glob('*.py')} | {'routes', 'libs'}
    for name in list(sys.modules):
        if name.split('.')[0] in backend:
            del sys.modules[name]
    try:
        database = importlib.import_module('database')
        database.engine, database.SessionLocal = engine, sessionmaker(bind=engine)
        main = importlib.import_module('main')
        models = sys.modules['models']
        models.Base.metadata.create_all(engine)
        with database.SessionLocal() as db:
            db.add(models.Company(id='co', name='Movers'))
            for role in ('admin', 'sales_rep', 'foreman'):
                db.add(models.User(id=role, name=role, email=f'{role}@example.com', password_hash='x', role=role))
            db.flush()
            db.add(models.UserCompany(user_id='admin', company_id='co'))
            db.commit()

        @main.app.delete('/api/leads/{lead_id}/one-lookup')
        def who(lead_id: str, user=Depends(main.get_current_user), db=Depends(database.get_db)):
            companies = [row.company_id for row in user.companies]
            user.phone = '555'  # A route may change and save its user.
            db.commit()
            return {'id': user.id, 'role': user.role, 'companies': companies}

        lookups = []
        event.listen(engine, 'before_cursor_execute', lambda conn, cursor, sql, *rest: (
            lookups.append(sql) if 'FROM users' in sql and 'users.password_hash' in sql else None))
        with TestClient(main.app) as client:
            def call(user_id):
                lookups.clear()
                token = sys.modules['auth'].create_access_token(user_id, 'admin')
                return client.delete(f'/api/leads/{LEAD}/one-lookup', headers={'Authorization': f'Bearer {token}'})
            yield call, lookups, database, models, client
    finally:
        for name in list(sys.modules):
            if name.split('.')[0] in backend:
                del sys.modules[name]
        sys.modules.update({name: module for name, module in saved.items() if name.split('.')[0] in backend})
        engine.dispose()


def test_changing_a_lead_reads_the_user_once(crm):
    call, lookups, database, models, _ = crm
    response = call('admin')
    assert response.json() == {'id': 'admin', 'role': 'admin', 'companies': ['co']}
    # The one after the save is the route reading back what it saved.
    before_save = [sql for sql in lookups if 'LIMIT' in sql]
    assert len(before_save) == 1
    with database.SessionLocal() as db:
        assert db.get(models.User, 'admin').phone == '555'
        entry = db.query(models.AccessAuditLog).one()
        assert (entry.user_id, entry.user_name, entry.user_email, entry.user_role) == ('admin', 'admin', 'admin@example.com', 'admin')


def test_each_request_reads_its_own_user(crm):
    call, _, database, models, client = crm
    assert call('admin').json()['id'] == 'admin'
    assert call('sales_rep').json()['id'] == 'sales_rep'
    with database.SessionLocal() as db:  # A role changed since the last request counts at once.
        db.get(models.User, 'sales_rep').role = 'foreman'
        db.commit()
    assert call('sales_rep').status_code == 403


def test_who_is_refused_stays_the_same(crm):
    call, _, _, _, client = crm
    assert (call('foreman').status_code, call('foreman').json()['detail']) == (403, 'Foreman users are read-only')
    assert (call('removed').status_code, call('removed').json()['detail']) == (401, 'User not found')
    path = f'/api/leads/{LEAD}/one-lookup'
    assert client.delete(path).status_code == 401
    assert client.delete(path, headers={'Authorization': 'Bearer made-up'}).status_code == 401
