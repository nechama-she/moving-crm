"""The Messenger chat switches above the lead's: system and unassigned leads (admins), each user's own, each company's."""
import ast
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

BACKEND = Path(__file__).resolve().parents[2] / 'backend'
sys.path.insert(0, str(BACKEND))
from models import AppSetting, Base, Company, User


def load_functions(path, names, namespace):
    """Load route functions without their decorators, dependencies or the app's database and AWS setup."""
    tree = ast.parse((BACKEND / path).read_text(encoding='utf-8'))
    body = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, 'id', '') == 'ADMIN_SETTINGS' for t in node.targets):
            body.append(node)
        if isinstance(node, ast.FunctionDef) and node.name in names:
            node.decorator_list = []
            node.args.defaults = []
            for arg in node.args.args:
                arg.annotation = None
            node.returns = None
            body.append(node)
    exec(compile(ast.Module(body=body, type_ignores=[]), path, 'exec'), namespace)
    return namespace


@pytest.fixture
def db():
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def switches(**fields):
    return SimpleNamespace(**{'enabled': None, 'system': None, 'unassigned': None, **fields})


def test_messenger_chat_switches_start_on_and_save(db):
    db.add_all([User(id='admin', email='admin@example.com', password_hash='x', name='Admin', role='admin'),
                User(id='rep', email='rep@example.com', password_hash='x', name='Rep', role='sales_rep')])
    db.commit()
    routes = load_functions('routes/messenger_chat.py', {'_admin_rows', '_switches', 'get_switches', 'set_switches'},
                            dict(AppSetting=AppSetting, HTTPException=HTTPException))
    admin, rep = db.get(User, 'admin'), db.get(User, 'rep')
    # Every user sees their own switch; only admins see the system's and the unassigned leads' switches.
    assert routes['get_switches'](admin, db) == {'enabled': True, 'system': True, 'unassigned': True}
    assert routes['get_switches'](rep, db) == {'enabled': True}

    assert routes['set_switches'](switches(unassigned=False), admin, db) ==         {'enabled': True, 'system': True, 'unassigned': False}
    assert db.get(AppSetting, 'messenger_chat.unassigned').value == 'false'
    assert db.get(AppSetting, 'messenger_chat.system') is None
    assert routes['set_switches'](switches(system=False, unassigned=True), admin, db) ==         {'enabled': True, 'system': False, 'unassigned': True}

    # Each user sets only their own switch.
    assert routes['set_switches'](switches(enabled=False), rep, db) == {'enabled': False}
    db.expire_all()
    assert db.get(User, 'rep').messenger_chat_enabled is False
    assert db.get(User, 'admin').messenger_chat_enabled is True

    # A rep cannot set the admins' switches.
    with pytest.raises(HTTPException) as denied:
        routes['set_switches'](switches(system=True), db.get(User, 'rep'), db)
    assert denied.value.status_code == 403
    db.rollback()
    assert db.get(AppSetting, 'messenger_chat.system').value == 'false'


def test_company_switch_starts_on_and_saves(db):
    db.add_all([Company(id='gorilla', name='Gorilla'), Company(id='wilson', name='Wilson')])
    db.commit()
    routes = load_functions('routes/companies.py', {'set_company_messenger_chat'},
                            dict(Company=Company, HTTPException=HTTPException))
    assert db.get(Company, 'gorilla').to_dict()['messenger_chat_enabled'] is True

    result = routes['set_company_messenger_chat']('gorilla', SimpleNamespace(enabled=False), None, db)
    assert result == {'messenger_chat_enabled': False}
    db.expire_all()
    assert db.get(Company, 'gorilla').messenger_chat_enabled is False
    assert db.get(Company, 'wilson').messenger_chat_enabled is True

    with pytest.raises(HTTPException) as missing:
        routes['set_company_messenger_chat']('nope', SimpleNamespace(enabled=False), None, db)
    assert missing.value.status_code == 404
