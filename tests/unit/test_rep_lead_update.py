"""A sales rep changes only the leads assigned to them: another rep's lead in the same company is not found."""
import importlib
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


def test_rep_updates_only_their_own_lead(monkeypatch):
    from fastapi import HTTPException
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from models import Base, Company, Lead, User, UserCompany
    for name in list(sys.modules):
        if name in ('database', 'routes.leads', 'libs') or name.startswith('libs.'):
            monkeypatch.delitem(sys.modules, name)
    leads = importlib.import_module('routes.leads')
    for hook in ('_sync_smartmoving_job_details', 'publish_realtime_event'):
        monkeypatch.setattr(leads, hook, lambda *args, **kwargs: None)
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Company(id='co', name='Movers 95', timezone='America/New_York'))
        for rep in ('rep', 'other'):
            db.add(User(id=rep, name=rep, email=f'{rep}@example.com', password_hash='x', role='sales_rep'))
        db.flush()
        for rep in ('rep', 'other'):
            db.add(UserCompany(user_id=rep, company_id='co'))
        db.add(Lead(id='mine', full_name='Mine', company_id='co', status='new', assigned_to='rep', smartmoving_id='sm-mine', leadgen_id='lg-mine'))
        db.add(Lead(id='theirs', full_name='Theirs', company_id='co', status='new', assigned_to='other', smartmoving_id='sm-theirs',
                    leadgen_id='lg-theirs'))
        db.commit()
        rep = db.get(User, 'rep')
        with pytest.raises(HTTPException) as error:
            leads._apply_lead_update('theirs', leads.LeadUpdate(full_name='Changed'), rep, db)
        assert error.value.status_code == 404
        assert db.get(Lead, 'theirs').full_name == 'Theirs'
        leads._apply_lead_update('mine', leads.LeadUpdate(full_name='Changed'), rep, db)
        db.expire_all()
        assert db.get(Lead, 'mine').full_name == 'Changed'
        # Found by its SmartMoving or Facebook form id: the rep's own lead only.
        assert leads.get_lead_by_smartmoving('sm-mine', rep, db)['id'] == 'mine'
        assert leads.get_lead_by_leadgen('lg-mine', rep, db)['id'] == 'mine'
        for lookup, key in ((leads.get_lead_by_smartmoving, 'sm-theirs'), (leads.get_lead_by_leadgen, 'lg-theirs')):
            with pytest.raises(HTTPException) as error:
                lookup(key, rep, db)
            assert error.value.status_code == 404


def test_rep_reaches_tasks_and_followups_only_on_their_own_lead():
    from types import SimpleNamespace
    from routes.tasks import _can_see_lead
    rep = SimpleNamespace(id='rep', role='sales_rep')
    assert _can_see_lead(rep, SimpleNamespace(assigned_to='other', company_id='co'), None) is False
    admin = SimpleNamespace(id='admin', role='admin')
    assert _can_see_lead(admin, SimpleNamespace(assigned_to='other', company_id='co'), None) is True


def test_the_new_owner_gets_a_notice_when_a_lead_is_assigned_to_them(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from models import Base, Company, Lead, User, UserCompany
    import realtime
    for name in list(sys.modules):
        if name in ('database', 'routes.leads', 'libs') or name.startswith('libs.'):
            monkeypatch.delitem(sys.modules, name)
    leads = importlib.import_module('routes.leads')
    published = []
    for hook in ('_sync_smartmoving_job_details', '_send_rep_assignment_sms'):
        monkeypatch.setattr(leads, hook, lambda *args, **kwargs: None)
    monkeypatch.setattr(leads, 'publish_realtime_event', lambda payload: None)
    monkeypatch.setattr(realtime, 'publish_realtime_event', published.append)
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Company(id='co', name='Movers 95', timezone='America/New_York'))
        db.add(User(id='admin', name='Admin', email='admin@example.com', password_hash='x', role='admin'))
        db.add(User(id='rep', name='Rep', email='rep@example.com', password_hash='x', role='sales_rep'))
        db.flush()
        db.add(UserCompany(user_id='rep', company_id='co'))
        db.add(Lead(id='lead', full_name='Josie', company_id='co', status='new'))
        db.commit()
        admin = db.get(User, 'admin')
        leads._apply_lead_update('lead', leads.LeadUpdate(assigned_to='rep'), admin, db)
        assert published == [{'type': 'lead_assigned', 'lead_id': 'lead', 'full_name': 'Josie', 'company_name': 'Movers 95',
                              'user_ids': ['rep']}]
        # Saved again with the same owner, unassigned, or taken by the admin themselves: no notice.
        published.clear()
        leads._apply_lead_update('lead', leads.LeadUpdate(assigned_to='rep', notes='x'), admin, db)
        leads._apply_lead_update('lead', leads.LeadUpdate(assigned_to=''), admin, db)
        leads._apply_lead_update('lead', leads.LeadUpdate(assigned_to='admin'), admin, db)
        assert published == []
