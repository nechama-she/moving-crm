"""A broker's areas: per area the move type, pickup states/ZIP codes and the movers its leads go to."""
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
    from models import Base, Company
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all([Company(id='broker', name='Household Goods', company_type='broker'),
                         Company(id='m1', name='Mover One'), Company(id='m2', name='Mover Two')])
        session.commit()
        yield session
    engine.dispose()


def companies(monkeypatch):
    for name in list(sys.modules):
        if name in ('database', 'routes.companies'):
            monkeypatch.delitem(sys.modules, name)
    import importlib
    return importlib.import_module('routes.companies')


def body(module, *routes):
    return module.BrokerRoutesInput(routes=[module.BrokerRouteInput(**route) for route in routes])


def test_saves_and_edits_only_what_changed(db, monkeypatch):
    module = companies(monkeypatch)
    saved = module.save_broker_routes('broker', body(module,
        {'move_type': 'Local', 'areas': [{'state': 'MD', 'zip_codes': ['20850', '20852']}], 'mover_ids': ['m1', 'm2']},
        {'move_type': 'Long Distance', 'areas': [{'state': 'VA'}], 'mover_ids': ['m2']}), None, db)
    assert saved[0]['areas'] == [{'state': 'MD', 'zip_codes': ['20850', '20852']}]
    assert saved[0]['mover_ids'] == ['m1', 'm2']
    assert saved[1] == {'id': saved[1]['id'], 'move_type': 'Long Distance', 'areas': [{'state': 'VA', 'zip_codes': []}], 'mover_ids': ['m2']}

    first = saved[0]['id']
    again = module.save_broker_routes('broker', body(module,
        {'id': first, 'move_type': 'All', 'areas': [{'state': 'MD', 'zip_codes': ['20850']}], 'mover_ids': ['m1']}), None, db)
    assert again == [{'id': first, 'move_type': 'All', 'areas': [{'state': 'MD', 'zip_codes': ['20850']}], 'mover_ids': ['m1']}]
    assert module.broker_routes('broker', None, db) == again


def test_movers_must_be_mover_companies(db, monkeypatch):
    from fastapi import HTTPException
    module = companies(monkeypatch)
    with pytest.raises(HTTPException) as error:
        module.save_broker_routes('broker', body(module, {'move_type': 'Local', 'areas': [{'state': 'MD'}], 'mover_ids': ['broker']}), None, db)
    assert error.value.status_code == 400
    with pytest.raises(HTTPException) as error:
        module.broker_routes('m1', None, db)
    assert error.value.status_code == 409
