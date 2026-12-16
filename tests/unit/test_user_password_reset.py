"""An admin sets a new temporary password for any user who doesn't know theirs; they choose their own at their next
login."""
import os
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


def test_an_admin_resets_a_reps_password(monkeypatch):
    # The real auth and users modules (tests elsewhere leave fakes of them behind); put back after the test.
    for name in ('auth', 'routes.users'):
        monkeypatch.delitem(sys.modules, name, raising=False)
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from auth import hash_password, verify_password
    from models import Base, User
    from routes.users import PasswordReset, reset_user_password
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    db = Session(engine)
    db.add_all([User(id='rep', name='Devin K', email='devin@example.com', password_hash=hash_password('OldPassword1'), role='sales_rep'),
                User(id='boss', name='Boss', email='boss@example.com', password_hash=hash_password('BossPassword1'), role='admin')])
    db.commit()
    admin = db.get(User, 'boss')
    assert reset_user_password('rep', PasswordReset(password='NewTempPass1'), admin, db) == {'ok': True}
    rep = db.get(User, 'rep')
    assert verify_password('NewTempPass1', rep.password_hash) and not verify_password('OldPassword1', rep.password_hash)
    assert rep.must_change_password is True
    # Any user, an admin too.
    assert reset_user_password('boss', PasswordReset(password='BossTempPass1'), admin, db) == {'ok': True}
    assert verify_password('BossTempPass1', db.get(User, 'boss').password_hash)
    # A weak password is refused; an unknown user isn't found.
    with pytest.raises(HTTPException) as refused:
        reset_user_password('rep', PasswordReset(password='weak'), admin, db)
    assert refused.value.status_code == 400
    with pytest.raises(HTTPException) as refused:
        reset_user_password('nobody', PasswordReset(password='NewTempPass1'), admin, db)
    assert refused.value.status_code == 404
    db.close()
    engine.dispose()
