"""Duplication rules skip the lead priorities they exclude: checked when the copy is due, kept in Pending as skipped."""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
import models
from routes import duplication_rules, leads


@pytest.fixture
def db():
    engine = create_engine('sqlite://')
    models.Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all([models.Company(id='gorilla', name='Gorilla Haulers'), models.Company(id='top', name='Top Tier Van Lines'),
                         models.LeadPriority(number=1, label='Hot'), models.LeadPriority(number=2, label='Warm'),
                         models.Lead(id='lead', full_name='Customer', company_id='gorilla', referral_source='Facebook-Gorilla-HHG',
                                     status='new', priority=1)])
        session.commit()
        yield session
    engine.dispose()


def rule_body(**changes):
    return duplication_rules.RuleBody(**{'source_company_id': 'gorilla', 'source_referral_source': 'Facebook-Gorilla-HHG',
                                         'target_company_id': 'top', 'target_referral_source': 'Facebook-Top-HHG',
                                         'delay_minutes': 60, **changes})


def test_rule_saves_only_changed_excluded_priorities_and_rejects_unknown_ones(db):
    created = duplication_rules.create_rule(rule_body(excluded_priorities=[1]), None, db)
    assert created['excluded_priorities'] == [1]
    updated = duplication_rules.update_rule(created['id'], rule_body(excluded_priorities=[1, 2]), None, db)
    assert updated['excluded_priorities'] == [1, 2]
    assert duplication_rules.list_rules(None, db)['rules'][0]['excluded_priorities'] == [1, 2]
    assert duplication_rules.update_rule(created['id'], rule_body(excluded_priorities=[2]), None, db)['excluded_priorities'] == [2]
    with pytest.raises(HTTPException) as error:
        duplication_rules.update_rule(created['id'], rule_body(excluded_priorities=[7]), None, db)
    assert error.value.status_code == 400
    duplication_rules.delete_rule(created['id'], None, db)
    assert db.query(models.LeadDuplicationRuleExcludedPriority).count() == 0


@pytest.fixture
def copy(db, monkeypatch):
    copies = []
    monkeypatch.setattr(leads, '_get_visible_lead_or_404', lambda lead_id, user, session: session.get(models.Lead, lead_id))
    monkeypatch.setattr(leads, '_get_user_company_ids', lambda user, session: {'gorilla', 'top'})
    monkeypatch.setattr(leads, 'create_lead_through_copy_path', lambda **kwargs: copies.append(kwargs) or (SimpleNamespace(id='copy', to_dict=dict), {}))
    duplication_rules.create_rule(rule_body(excluded_priorities=[1]), None, db)
    admin = SimpleNamespace(id='admin', role='admin')

    def run(**body):
        return leads.copy_lead('lead', leads.CopyLeadRequest(company_id='top', referral_source='Facebook-Top-HHG', **body), admin, db)
    return run, copies


def test_scheduled_copy_skips_an_excluded_priority(copy):
    run, copies = copy
    assert run(skip_excluded_priority=True) == {'ok': True, 'skipped': 'Priority 1 (Hot) is excluded by the rule'}
    assert copies == []


def test_other_priority_and_admin_copy_still_duplicate(copy, db):
    run, copies = copy
    run()  # An admin's own copy (or Run now) copies whatever the priority.
    db.get(models.Lead, 'lead').priority = 2
    db.commit()
    run(skip_excluded_priority=True)
    assert len(copies) == 2


def load_handler(monkeypatch):
    monkeypatch.setitem(sys.modules, 'boto3', MagicMock())
    spec = importlib.util.spec_from_file_location('lead_duplicate_handler', ROOT / 'lead-duplicate' / 'handler.py')
    handler = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(handler)
    return handler


def test_skipped_copy_stays_in_pending_as_skipped(monkeypatch):
    handler = load_handler(monkeypatch)
    monkeypatch.setenv('API_URL', 'https://crm.example')
    monkeypatch.setattr(handler, '_login', lambda api_url: 'token')
    sent = {}

    def get(url, **kwargs):
        body = {'status': 'new'} if url.endswith('/api/leads/lead') else [{'id': 'top', 'name': 'Top Tier Van Lines'}]
        return SimpleNamespace(json=lambda: body, raise_for_status=lambda: None)

    def post(url, json=None, **kwargs):
        sent.update(json)
        return SimpleNamespace(is_success=True, json=lambda: {'ok': True, 'skipped': 'Priority 1 (Hot) is excluded by the rule'})
    monkeypatch.setattr(handler.httpx, 'get', get)
    monkeypatch.setattr(handler.httpx, 'post', post)
    scheduler = handler.boto3.client.return_value
    scheduler.get_schedule.return_value = {'ScheduleExpression': 'at(2026-12-17T10:00:00)', 'State': 'ENABLED',
                                           'Target': {'Arn': 'arn', 'Input': '{}'}}
    body = {'lead_id': 'lead', 'target_company_name': 'Top Tier Van Lines', 'target_referral_source': 'Facebook-Top-HHG',
            'schedule_name': 'lead-dup-x'}
    assert handler._run(body) == {'status': 'priority_excluded', 'reason': 'Priority 1 (Hot) is excluded by the rule'}
    assert sent['skip_excluded_priority'] is True
    scheduler.delete_schedule.assert_not_called()
    saved = scheduler.update_schedule.call_args.kwargs
    assert saved['State'] == 'DISABLED'
    assert saved['Description'] == 'Duplication skipped: Priority 1 (Hot) is excluded by the rule'
    assert json.loads(saved['Target']['Input'])['lead_id'] == 'lead'
    # Approved (Run now): the priority does not stop it.
    handler._process(dict(body, approved=True))
    assert sent['skip_excluded_priority'] is False
