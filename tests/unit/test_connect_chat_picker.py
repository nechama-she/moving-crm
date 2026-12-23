import ast
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

BACKEND = Path(__file__).resolve().parents[2] / 'backend'
sys.path.insert(0, str(BACKEND))
from models import Base, Company, Lead, CommunicationAssociation


# A stand-in for routes.leads needs the setting keys the estimate approval check reads whenever a session flushes.
ROUTE_KEYS = dict(JOB_DELIVERIES_SETTING_PREFIX='lead_job_deliveries:', JOB_PICKUPS_SETTING_PREFIX='lead_job_pickups:',
                  JOB_STOPS_SETTING_PREFIX='lead_job_stops:')


def test_picker_searches_message_text_and_excludes_other_platforms_companies_and_links():
    tree = ast.parse((BACKEND / 'routes/communication_associations.py').read_text())
    node = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'unconnected_meta')
    node.decorator_list = []
    node.args.defaults = []
    for arg in node.args.args: arg.annotation = None
    from sqlalchemy import or_
    namespace = dict(Company=Company, Lead=Lead, CommunicationAssociation=CommunicationAssociation, or_=or_)
    exec(compile(ast.Module(body=[node], type_ignores=[]), '<picker>', 'exec'), namespace)
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        company = Company(id='company', name='Test', facebook_page_id='page')
        db.add(company)
        lead = Lead(id='target', full_name='Target', company_id='company')
        db.add_all([lead, Lead(id='linked', full_name='Linked', company_id='company', facebook_user_id='legacy')])
        # A chat is connected only by a lead's id (either field); a row in the old table connects nothing.
        db.add(Lead(id='connected-lead', full_name='Connected', company_id='company', instagram_user_id='connected'))
        db.add(CommunicationAssociation(channel='messenger', client_identifier='old', company_identifier='page', lead_id='linked', company_id='company', created_by='admin'))
        db.commit()
        rows = [dict(user_id=client, page_id=page, platform=platform, timestamp=stamp, text=text)
            for client, page, platform, stamp, text in [
                ('old', 'page', 'messenger', 10, 'looking for boxes'),
                ('new', 'page', 'messenger', 20, 'need boxes'),
                ('ig', 'page', 'instagram', 30, 'boxes'),
                ('wrong-page', 'other', 'messenger', 40, 'boxes'),
                ('legacy', 'page', 'messenger', 50, 'boxes'),
                ('connected', 'page', 'messenger', 60, 'boxes'),
                ('unmatched', 'page', 'messenger', 70, 'chairs'),
            ]]
        chats = SimpleNamespace(_query_meta_page=lambda start, limit: (rows, {'next': 1}),
            _decode_cursor=lambda value: (None, None), _encode_cursor=lambda *args: 'next-page', _timestamp=float)
        with patch.dict(sys.modules, {'routes.leads': SimpleNamespace(_get_visible_lead_or_404=lambda *args: lead, **ROUTE_KEYS), 'routes.chats': chats}):
            result = namespace['unconnected_meta']('target', 'messenger', 'BOXES', '', SimpleNamespace(id='admin', role='admin'), db)
        assert [row['client_identifier'] for row in result['items']] == ['new', 'old']
        assert result['next_cursor'] == 'next-page'
        assert result['has_more'] is True
    engine.dispose()


# Load the route logic without initializing database credentials or AWS clients.
def connection_functions():
    from datetime import datetime, timezone
    from fastapi import HTTPException
    from sqlalchemy import or_
    from sqlalchemy.dialects.postgresql import insert
    from communication_associations import normalized_key
    namespace = dict(Company=Company, Lead=Lead, CommunicationAssociation=CommunicationAssociation,
                     datetime=datetime, timezone=timezone, HTTPException=HTTPException, Session=Session,
                     insert=insert, normalized_key=normalized_key, or_=or_,
                     _destination_scope=lambda db, channel, page: ({'company'}, set(), 'Test'))
    tree = ast.parse((BACKEND / 'routes/communication_associations.py').read_text())
    for node in tree.body:
        names = [target.id for target in getattr(node, 'targets', []) if isinstance(target, ast.Name)]
        if isinstance(node, ast.FunctionDef) and node.name in ('connect', 'disconnect', '_leads_with_meta_id') or 'META_ID_FIELDS' in names:
            if isinstance(node, ast.FunctionDef):
                node.decorator_list = []
                node.args.defaults = []
                node.returns = None
                for arg in node.args.args:
                    arg.annotation = None
            exec(compile(ast.Module(body=[node], type_ignores=[]), '<connection>', 'exec'), namespace)
    return namespace


def test_connect_saves_the_id_on_the_lead_and_disconnect_clears_it():
    from datetime import datetime, timezone
    import pytest
    from fastapi import HTTPException
    from models import MessageState
    functions = connection_functions()
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        lead = Lead(id='target', full_name='Target', company_id='company', facebook_user_id='old-chat')
        other = Lead(id='other', full_name='Other', company_id='company')
        db.add_all([Company(id='company', name='Test', facebook_page_id='page'), lead, other])
        state = MessageState(channel='messenger', message_id='message', client_identifier='client',
                             company_identifier='page', direction='inbound', occurred_at=datetime.now(timezone.utc))
        db.add(state)
        db.commit()
        body = SimpleNamespace(channel='messenger', client_identifier='client', company_identifier='page',
                               lead_id='target', only_if_unconnected=True)
        admin = SimpleNamespace(id='admin', role='admin')
        welcomed = []
        leads_module = SimpleNamespace(send_welcome_meta_on_connect=lambda lead, user_id, db: welcomed.append((lead.id, user_id)), **ROUTE_KEYS)
        with patch.dict(sys.modules, {'routes.leads': leads_module}):
            assert functions['connect'](body, admin, db)['ok']
            assert lead.facebook_user_id == 'client'  # The new chat replaces the lead's Messenger id.
            assert welcomed == [('target', 'client')]  # A chat no lead had gets the welcome message.
            body.only_if_unconnected = False
            assert functions['connect'](body, admin, db)['ok']
            assert welcomed == [('target', 'client')]  # Already the lead's: not sent again.
            db.refresh(state)
            assert state.lead_id == 'target'
            # Another lead's chat: refused when only an unconnected chat may be connected.
            body.lead_id, body.only_if_unconnected = 'other', True
            with pytest.raises(HTTPException) as error:
                functions['connect'](body, admin, db)
            assert error.value.status_code == 409
            assert lead.facebook_user_id == 'client'
            # Otherwise the id goes on this lead; the lead that had it keeps it, as any lead with an id does.
            body.only_if_unconnected = False
            assert functions['connect'](body, admin, db)['ok']
            assert (other.facebook_user_id, lead.facebook_user_id) == ('client', 'client')
            # Instagram: its own field.
            instagram = SimpleNamespace(channel='instagram', client_identifier='ig-chat', company_identifier='page',
                                        lead_id='other', only_if_unconnected=False)
            assert functions['connect'](instagram, admin, db)['ok']
            assert (other.facebook_user_id, other.instagram_user_id) == ('client', 'ig-chat')
        with patch.dict(sys.modules, {'routes.leads': SimpleNamespace(_get_visible_lead_or_404=lambda *args: other, **ROUTE_KEYS)}):
            assert functions['disconnect'](body, admin, db)['ok']
            assert (other.facebook_user_id, other.instagram_user_id) == (None, 'ig-chat')
            assert functions['disconnect'](instagram, admin, db)['ok']
            assert other.instagram_user_id is None
            with pytest.raises(HTTPException) as error:  # Nothing left to disconnect.
                functions['disconnect'](instagram, admin, db)
            assert error.value.status_code == 404
        db.refresh(state)
        assert state.lead_id is None
        assert db.query(CommunicationAssociation).count() == 0  # Messenger and Instagram never use the old table.
    engine.dispose()


def test_connect_rejects_wrong_company_and_a_chat_another_lead_has():
    import pytest
    from fastapi import HTTPException
    functions = connection_functions()
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all([Company(id='company', name='Test', facebook_page_id='page'),
                    Company(id='outside', name='Outside', facebook_page_id='other-page'),
                    Lead(id='target', full_name='Target', company_id='company'),
                    Lead(id='legacy', full_name='Legacy', company_id='company', facebook_user_id='client'),
                    Lead(id='wrong', full_name='Wrong', company_id='outside')])
        db.commit()
        body = SimpleNamespace(channel='messenger', client_identifier='client', company_identifier='page',
                               lead_id='wrong', only_if_unconnected=True)
        with pytest.raises(HTTPException) as error:
            functions['connect'](body, SimpleNamespace(id='admin', role='admin'), db)
        assert error.value.status_code == 400
        body.lead_id = 'target'
        with pytest.raises(HTTPException) as error:
            functions['connect'](body, SimpleNamespace(id='admin', role='admin'), db)
        assert error.value.status_code == 409
        assert db.query(CommunicationAssociation).count() == 0
    engine.dispose()


def test_a_chat_that_is_already_a_leads_facebook_id_gets_no_welcome():
    """A lead from an ad, or created from the chat, has the chat as its Facebook id: connecting it sends nothing."""
    functions = connection_functions()
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all([Company(id='company', name='Test', facebook_page_id='page'),
                    Lead(id='target', full_name='Target', company_id='company', facebook_user_id='client')])
        db.commit()
        body = SimpleNamespace(channel='messenger', client_identifier='client', company_identifier='page',
                               lead_id='target', only_if_unconnected=False)
        welcomed = []
        leads_module = SimpleNamespace(send_welcome_meta_on_connect=lambda lead, user_id, db: welcomed.append(user_id), **ROUTE_KEYS)
        with patch.dict(sys.modules, {'routes.leads': leads_module}):
            assert functions['connect'](body, SimpleNamespace(id='admin', role='admin'), db)['ok']
        assert welcomed == []
    engine.dispose()
