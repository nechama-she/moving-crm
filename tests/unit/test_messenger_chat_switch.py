import ast
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

BACKEND = Path(__file__).resolve().parents[2] / 'backend'
sys.path.insert(0, str(BACKEND))
from models import Base, Company, Lead


def load_route(lead_lookup):
    tree = ast.parse((BACKEND / 'routes/leads.py').read_text(encoding='utf-8'))
    node = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'set_messenger_chat')
    node.decorator_list = []
    node.args.defaults = []
    for arg in node.args.args: arg.annotation = None
    namespace = dict(Lead=Lead, _get_visible_lead_or_404=lead_lookup)
    exec(compile(ast.Module(body=[node], type_ignores=[]), '<messenger-chat>', 'exec'), namespace)
    return namespace['set_messenger_chat']


def test_new_lead_has_chat_on_and_the_switch_saves_without_touching_updated_at():
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    updated = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    with Session(engine) as db:
        db.add(Company(id='company', name='Test'))
        db.add(Lead(id='lead', full_name='Customer', company_id='company', updated_at=updated))
        db.commit()
        assert db.get(Lead, 'lead').messenger_chat_enabled is True
        route = load_route(lambda lead_id, user, session: session.get(Lead, lead_id))
        user = SimpleNamespace(id='rep', role='sales_rep')

        assert route('lead', SimpleNamespace(enabled=False), user, db) == {'ok': True, 'messenger_chat_enabled': False}
        db.expire_all()
        lead = db.get(Lead, 'lead')
        assert lead.messenger_chat_enabled is False
        assert lead.updated_at.replace(tzinfo=timezone.utc) == updated

        route('lead', SimpleNamespace(enabled=True), user, db)
        db.expire_all()
        assert db.get(Lead, 'lead').messenger_chat_enabled is True
    engine.dispose()
