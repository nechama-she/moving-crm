"""The Sales Jobs calendar brings the days dispatch marked full in the user's companies, a sales rep's too."""
import importlib
import os
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


def test_a_rep_sees_the_full_days_of_their_companies_in_the_month(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from models import Base, Company, DispatchCalendarDay, User, UserCompany
    for name in list(sys.modules):
        if name in ('database', 'routes.leads', 'libs') or name.startswith('libs.'):
            monkeypatch.delitem(sys.modules, name)
    leads = importlib.import_module('routes.leads')
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all([Company(id='co', name='Wilson Bros'), Company(id='other', name='Other Movers')])
        db.add(User(id='rep', name='Rep', email='rep@example.com', password_hash='x', role='sales_rep'))
        db.flush()
        db.add(UserCompany(user_id='rep', company_id='co'))
        db.add_all([DispatchCalendarDay(company_id='co', day_date=date(2026, 12, 4), is_full=True, updated_by='rep'),
                    DispatchCalendarDay(company_id='co', day_date=date(2026, 12, 5), is_full=False, note='busy', updated_by='rep'),
                    DispatchCalendarDay(company_id='co', day_date=date(2027, 1, 4), is_full=True, updated_by='rep'),
                    DispatchCalendarDay(company_id='other', day_date=date(2026, 12, 8), is_full=True, updated_by='rep')])
        db.commit()
        result = leads.get_sales_calendar(move_month='2026-12', assigned_to='', date_from='', date_to='', user=db.get(User, 'rep'), db=db)
        # Only the full day, in the month, of the rep's own company.
        assert result['full_days'] == [{'date': '2026-12-04', 'company_name': 'Wilson Bros'}]
