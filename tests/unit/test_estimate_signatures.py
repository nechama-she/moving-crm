import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from test_public_moves import portal
import estimate_approval  # noqa: F401  The approval check, loaded as the app loads it.


def approve(db, access, version):
    """The rep approves this estimate version: only then can the customer sign it."""
    from models import LeadJob
    db.get(LeadJob, access.job_id).estimate_approved_id = version
    db.commit()


def test_signature_preserves_reviewed_version_and_cannot_be_overwritten(portal, monkeypatch):
    import estimate_pdf
    from models import EstimateSignature
    mod, db, lead, access = portal
    data = {'estimate': {'price': 100, 'charges': []}, 'name': 'Jane',
            'documents': [{'title': 'Terms', 'body_html': '<p>Original wording</p>', 'revision': 1}]}
    monkeypatch.setattr(mod, '_estimate_document', lambda *args: (data, []))
    monkeypatch.setattr(estimate_pdf, 'build_estimate_pdf', lambda snapshot, rows: json.dumps(snapshot).encode())
    version = mod.prepare_estimate_signature(access, db)['id']
    approve(db, access, version)
    body = mod.SigningInput(name='Jane', consent=True, strokes=[[(.1, .2), (.3, .4)]])
    mod.sign_estimate(version, body, access, db)
    assert mod.prepare_estimate_signature(access, db)['id'] == version
    data['estimate']['price'] = 999
    data['documents'][0]['body_html'] = '<p>Later wording</p>'
    record = db.get(EstimateSignature, version)
    saved_pdf = record.pdf
    assert json.loads(saved_pdf)['estimate']['price'] == 100
    assert json.loads(saved_pdf)['documents'][0]['body_html'] == '<p>Original wording</p>'
    assert json.loads(saved_pdf)['signature']['name'] == 'Jane'
    mod.sign_estimate(version, body.model_copy(update={'name': 'Changed'}), access, db)
    assert record.pdf == saved_pdf
    assert record.signer_name == 'Jane'
    # A saved change to the estimate clears the approval (estimate_approval); here the data changed in memory only.
    approve(db, access, None)
    updated = mod.prepare_estimate_signature(access, db)
    assert updated['id'] != version
    assert updated['signed'] is False
    assert mod.list_estimate_signatures(access, db)['items'][0]['id'] == version
    for other in [SimpleNamespace(lead_id='another', job_id=access.job_id),
                  SimpleNamespace(lead_id=access.lead_id, job_id='another')]:
        with pytest.raises(HTTPException) as error:
            mod.signature_pdf(version, other, db)
        assert error.value.status_code == 404


def test_resign_removes_signature_from_saved_pdf(portal, monkeypatch):
    from models import LeadJob
    import estimate_pdf
    from models import EstimateSignature
    mod, db, lead, access = portal
    data = {'estimate': {'price': 100, 'charges': []}}
    monkeypatch.setattr(mod, '_estimate_document', lambda *args: (data, []))
    monkeypatch.setattr(estimate_pdf, 'build_estimate_pdf', lambda snapshot, rows: json.dumps(snapshot).encode())
    version = mod.prepare_estimate_signature(access, db)['id']
    approve(db, access, version)
    body = mod.SigningInput(name='Jane', consent=True, strokes=[[(.1, .2), (.3, .4)]])
    mod.sign_estimate(version, body, access, db)
    response = mod.clear_estimate_signature(version, access, db)
    record = db.get(EstimateSignature, version)
    assert response['removed_id'] == version
    assert record.signed_at is None and record.signer_name is None and record.signature is None
    assert 'signature' not in json.loads(record.pdf)
    # Removing the signature clears the rep's approval: the customer signs again only after the rep approves again.
    assert db.get(LeadJob, access.job_id).estimate_approved_id is None
    with pytest.raises(HTTPException):
        mod.sign_estimate(version, body.model_copy(update={'name': 'Jane New'}), access, db)
    db.rollback()
    approve(db, access, version)
    mod.sign_estimate(version, body.model_copy(update={'name': 'Jane New'}), access, db)
    assert record.signer_name == 'Jane New'


def test_cannot_sign_estimate_changed_since_opening(portal, monkeypatch):
    import estimate_pdf
    from models import EstimateSignature
    mod, db, lead, access = portal
    data = {'estimate': {'price': 100, 'charges': []}, 'pickup': 'Original pickup'}
    monkeypatch.setattr(mod, '_estimate_document', lambda *args: (data, []))
    monkeypatch.setattr(estimate_pdf, 'build_estimate_pdf', lambda *args: b'pdf')
    version = mod.prepare_estimate_signature(access, db)['id']
    data['pickup'] = 'Changed through API'
    with pytest.raises(HTTPException) as error:
        mod.sign_estimate(version, mod.SigningInput(name='Jane', consent=True, strokes=[[(.1, .2), (.3, .4)]]), access, db)
    assert error.value.status_code == 409
    assert db.get(EstimateSignature, version).signed_at is None


@pytest.mark.parametrize('strokes', [[], [[]], [[(.1, .1)]], [[(.1, .1), (.1, .1)]],
                                    [[(-1, 0), (1, 1)]], [[(float('nan'), 0), (1, 1)]]])
def test_signature_rejects_blank_or_invalid_drawing(portal, strokes):
    mod, *_ = portal
    with pytest.raises(ValidationError):
        mod.SigningInput(name='Jane', consent=True, strokes=strokes)


def test_pending_estimate_cannot_be_prepared_for_signing(portal, monkeypatch):
    mod, db, _, access = portal
    monkeypatch.setattr(mod, '_estimate_document', lambda *args: ({'estimate': {'charges': [{'pending': True}]}}, []))
    with pytest.raises(HTTPException) as error:
        mod.prepare_estimate_signature(access, db)
    assert error.value.status_code == 409

def test_signature_records_report_and_appears_on_that_report_row(portal, monkeypatch):
    import estimate_pdf
    from datetime import datetime
    from models import EstimateSignature
    from estimate_signature_history import attach_signatures, signed_estimates
    mod, db, lead, access = portal
    data = {'estimate': {'price': 100, 'charges': []}, 'spark': {'id': 'report-2', 'status': 'completed'}}
    monkeypatch.setattr(mod, '_estimate_document', lambda *args: (data, []))
    monkeypatch.setattr(estimate_pdf, 'build_estimate_pdf', lambda snapshot, rows: b'pdf')
    version = mod.prepare_estimate_signature(access, db)['id']
    assert db.get(EstimateSignature, version).report_id == 'report-2'
    # Unsigned versions are not listed.
    assert signed_estimates(db, lead.id) == []
    approve(db, access, version)
    mod.sign_estimate(version, mod.SigningInput(name='Jane', consent=True, strokes=[[(.1, .2), (.3, .4)]]), access, db)
    # A signature saved before report_id existed is matched through its snapshot.
    legacy = EstimateSignature(id='legacy', lead_id=lead.id, job_id=access.job_id, pdf=b'old', signer_name='Jane',
                               snapshot=json.dumps({'data': {'spark': {'id': 'report-1'}}, 'rows': []}),
                               signed_at=datetime(2026, 1, 1))
    unreadable = EstimateSignature(id='unreadable', lead_id=lead.id, job_id=access.job_id, pdf=b'old', signer_name='Jane',
                                   snapshot='not json', signed_at=datetime(2025, 1, 1))
    db.add_all([legacy, unreadable]); db.commit()
    signatures = signed_estimates(db, lead.id, access.job_id)
    assert [(row['id'], row['report_id']) for row in signatures] == [(version, 'report-2'), ('legacy', 'report-1'), ('unreadable', None)]
    assert signed_estimates(db, lead.id, 'another-job') == []
    reports = attach_signatures([{'id': 'report-2'}, {'id': 'report-1'}, {'id': 'report-0'}], signatures)
    assert [row['id'] for row in reports[0]['signatures']] == [version]
    assert reports[1]['signatures'] == [{'id': 'legacy', 'name': 'Jane', 'signed_at': '2026-01-01T00:00:00Z', 'bills_of_lading': []}]
    assert reports[2]['signatures'] == []
    assert mod.list_estimate_signatures(access, db)['items'][0]['report_id'] == 'report-2'

@pytest.mark.parametrize('field', [
    'estimate', 'storage', 'stairs', 'elevator', 'long_carry', 'shuttle',
    'extra_stops', 'packing_package', 'packing_items', 'item_questions',
    'name', 'phone', 'email', 'move_date', 'pickup', 'delivery', 'stops',
    'company_details', 'item_services', 'documents',
])
def test_signed_estimate_changes_require_new_signature(portal, field):
    from datetime import datetime
    from models import EstimateSignature
    from estimate_signature_history import estimate_requires_signature
    _, db, lead, access = portal
    data = {'spark': {'id': 'report-1'}, field: 'original'}
    db.add(EstimateSignature(id='comparison', lead_id=lead.id, job_id=access.job_id,
                            report_id='report-1', pdf=b'original', signer_name='Jane',
                            snapshot=json.dumps({'data': data, 'rows': []}), signed_at=datetime(2026, 10, 21)))
    db.commit()
    assert not estimate_requires_signature(db, lead.id, access.job_id, 'report-1', data, [])
    assert estimate_requires_signature(db, lead.id, access.job_id, 'report-1', {**data, field: 'changed'}, [])
    assert db.get(EstimateSignature, 'comparison').pdf == b'original'


def test_signature_detects_inventory_edits_and_new_reports_without_price_change(portal):
    from datetime import datetime
    from models import EstimateSignature
    from estimate_signature_history import estimate_requires_signature
    _, db, lead, access = portal
    data = {'spark': {'id': 'report-1'}, 'estimate': {'price': '100'}}
    rows = [{'name': 'Chair', 'amount': 1, 'cuft': 10}]
    db.add(EstimateSignature(id='comparison', lead_id=lead.id, job_id=access.job_id,
                            report_id='report-1', pdf=b'original', signer_name='Jane',
                            snapshot=json.dumps({'data': data, 'rows': rows}), signed_at=datetime(2026, 10, 21)))
    db.commit()
    check = lambda report, inventory, pending=False: estimate_requires_signature(
        db, lead.id, access.job_id, report, data, inventory, pending)
    assert not check('report-1', [{'name': 'Chair', 'amount': 1.0, 'cuft': 10.0}])
    assert check('report-1', [{'name': 'Table', 'amount': 1, 'cuft': 10}])
    assert check('report-1', rows, True)
    # Regenerating identical contents does not invalidate a signature.
    assert not check('report-2', rows)


def test_staff_report_history_lists_signatures_and_serves_only_signed_pdfs(portal):
    import ast
    from datetime import datetime
    from pathlib import Path
    from unittest.mock import MagicMock
    from fastapi import Response
    from models import EstimateSignature, LeadLiveSwitch
    from spark_history import report_history
    from estimate_signature_history import attach_signatures, signed_estimates
    _, db, lead, access = portal
    source = Path(__file__).resolve().parents[2] / 'backend/routes/liveswitch.py'
    names = {'get_report_history', 'get_signed_estimate_pdf'}
    functions = [n for n in ast.parse(source.read_text(encoding='utf-8')).body if isinstance(n, ast.FunctionDef) and n.name in names]
    for node in functions:
        node.decorator_list = []
        node.returns = None
        node.args.defaults = []
        for arg in node.args.args:
            arg.annotation = None
    visible = MagicMock(return_value=lead)
    scope = {'json': json, 'HTTPException': HTTPException, 'Response': Response, 'LeadLiveSwitch': LeadLiveSwitch,
             '_get_visible_lead_or_404': visible, 'report_history': report_history,
             'attach_signatures': attach_signatures, 'signed_estimates': signed_estimates,
             'report_inventory': __import__('inventory_edits').report_inventory, 'lead_job_id': __import__('inventory_edits').lead_job_id}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(source), 'exec'), scope)
    db.add(LeadLiveSwitch(lead_id=lead.id, details=json.dumps({'last_spark_id': 'report-1', 'last_spark_status': 'completed', 'last_spark_at': 1})))
    db.add_all([EstimateSignature(id='signed', lead_id=lead.id, job_id=access.job_id, report_id='report-1', pdf=b'signed-pdf',
                                  snapshot='{}', signer_name='Jane', signed_at=datetime(2026, 10, 21)),
                EstimateSignature(id='draft', lead_id=lead.id, job_id=access.job_id, report_id='report-1', pdf=b'draft', snapshot='{}')])
    db.commit()
    reports = scope['get_report_history'](lead.id, None, db)['reports']
    assert [row['id'] for row in reports[0]['signatures']] == ['signed']
    assert scope['get_signed_estimate_pdf'](lead.id, 'signed', None, db).body == b'signed-pdf'
    for signature_id in ['draft', 'missing']:
        with pytest.raises(HTTPException) as error:
            scope['get_signed_estimate_pdf'](lead.id, signature_id, None, db)
        assert error.value.status_code == 404
    visible.side_effect = HTTPException(404, 'Lead not found')
    with pytest.raises(HTTPException):
        scope['get_signed_estimate_pdf'](lead.id, 'signed', None, db)



def test_removing_a_signature_restarts_the_kept_price_sheet_days(portal, monkeypatch):
    """Signed long ago on a sheet: removing the signature keeps that sheet for its valid days from the removal."""
    from datetime import datetime, timedelta
    from types import SimpleNamespace
    import estimate_pdf
    from models import LeadJob
    from pricing_books import job_keeps_book
    mod, db, lead, access = portal
    data = {'estimate': {'price': 100, 'charges': []}}
    monkeypatch.setattr(mod, '_estimate_document', lambda *args: (data, []))
    monkeypatch.setattr(estimate_pdf, 'build_estimate_pdf', lambda snapshot, rows: json.dumps(snapshot).encode())
    version = mod.prepare_estimate_signature(access, db)['id']
    job = db.get(LeadJob, access.job_id)
    job.estimate_approved_id = version  # Approved by the rep.
    db.commit()
    mod.sign_estimate(version, mod.SigningInput(name='Jane', consent=True, strokes=[[(.1, .2), (.3, .4)]]), access, db)
    job.pricing_plan_at = datetime.utcnow() - timedelta(days=30)  # Got the sheet a month ago.
    db.commit()
    sheet = SimpleNamespace(price_valid_days=7)
    import boto3
    from unittest.mock import Mock
    monkeypatch.setenv('ATTACHMENTS_BUCKET', 'bucket')
    monkeypatch.setattr(boto3, 'client', lambda name: Mock())  # The signed copy is archived before removal.
    mod.clear_estimate_signature(version, access, db)
    db.refresh(job)
    assert job_keeps_book(job, sheet, db)
    assert job_keeps_book(job, sheet, db, now=datetime.utcnow() + timedelta(days=6))
    assert not job_keeps_book(job, sheet, db, now=datetime.utcnow() + timedelta(days=8))
