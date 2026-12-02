"""Pricing books: an admin adds an empty one for a company, and deletes one with everything in it."""
import os
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


def test_add_then_delete_a_pricing_book_with_its_rates():
    from models import Base, Company, PricingPlan, PricingRate
    from routes import pricing
    engine = create_engine('sqlite://')
    # As in the database: a book's rows are deleted with it.
    event.listen(engine, 'connect', lambda connection, _: connection.execute('PRAGMA foreign_keys=ON'))
    Base.metadata.create_all(engine)
    admin = SimpleNamespace(role='admin', id='admin')
    with Session(engine) as db:
        db.add(Company(id='gorilla', name='Gorilla Haulers'))
        db.add(PricingPlan(id='old', company_id='gorilla', company_name='Gorilla Haulers', name='OLD', source_key='import:old', sort_order=4))
        db.commit()
        row = pricing.create_pricing_plan(pricing.NewPricingPlan(company_id='gorilla', name='  MD, VA, DC '), admin, db)
        new = db.get(PricingPlan, row['id'])
        # Named for its area, after the company's other books, empty.
        assert (row['company_name'], row['name'], new.sort_order, new.rates) == ('Gorilla Haulers', 'MD, VA, DC', 5, [])
        with pytest.raises(HTTPException) as error:
            pricing.create_pricing_plan(pricing.NewPricingPlan(company_id='nobody', name='Area'), admin, db)
        assert error.value.status_code == 404
        db.add(PricingRate(plan_id='old', destination='TX', band_label='0-500'))
        db.commit()
        assert pricing.delete_pricing_plan('old', admin, db) == {'deleted': 'old'}
        db.expire_all()
        assert db.get(PricingPlan, 'old') is None and db.query(PricingRate).count() == 0
        assert db.get(PricingPlan, row['id']) is not None
    engine.dispose()


def test_books_start_as_a_full_copy_of_any_book_and_copy_cards_from_any_book():
    from sqlalchemy import text
    from models import Base, Company, PricingPlan, PricingRate, PricingRule, PricingElevator, PricingElevatorTier, PricingPickupArea, AppSetting
    from routes import pricing
    from models import PricingPacking, PricingMaterial
    from pricing_books import PARTS, copy_book
    engine = create_engine('sqlite://')
    event.listen(engine, 'connect', lambda connection, _: connection.execute('PRAGMA foreign_keys=ON'))
    Base.metadata.create_all(engine)
    admin = SimpleNamespace(role='admin', id='admin')

    def contents(db, plan_id):
        return (sorted(r.destination for r in db.query(PricingRate).filter_by(plan_id=plan_id)),
                sorted(r.title for r in db.query(PricingRule).filter_by(plan_id=plan_id)),
                sorted(float(t.fee) for t in db.query(PricingElevatorTier).filter_by(plan_id=plan_id)),
                sorted(a.state for a in db.query(PricingPickupArea).filter_by(plan_id=plan_id)),
                (db.get(AppSetting, f'local_pricing:{plan_id}') or SimpleNamespace(value=None)).value)
    with Session(engine) as db:
        db.add(Company(id='gorilla', name='Gorilla Haulers'))
        db.add(PricingPlan(id='east', company_id='gorilla', company_name='Gorilla Haulers', name='East', source_key='import:east',
                           fuel_percent=13, admin_fee=199, price_valid_days=10))
        db.flush()
        db.add_all([PricingRate(plan_id='east', destination='TX', band_label='0-500'), PricingRate(plan_id='east', destination='FL', band_label='0-500'),
                    PricingRule(plan_id='east', category='discount_percent', title='Military', description='10'),
                    PricingElevator(plan_id='east'), PricingPickupArea(plan_id='east', state='MD'),
                    AppSetting(key='local_pricing:east', value='{"hourly": 1}')])
        db.flush()
        db.add(PricingElevatorTier(plan_id='east', fee=75))
        db.commit()
        east = contents(db, 'east')
        # The default book: an exact copy of East, no company, inactive.
        db.add(PricingPlan(id='master', company_id=None, company_name='Master', name='Default', source_key='master', active=False, is_default=True))
        db.commit()
        with engine.begin() as connection:
            copy_book(connection, 'east', 'master', tuple(PARTS))
        db.expire_all()
        master = db.get(PricingPlan, 'master')
        assert (float(master.fuel_percent), float(master.admin_fee), master.price_valid_days) == (13, 199, 10)
        assert contents(db, master.id) == east
        # A new company book starts as a full copy of the default it picks, pickup areas included.
        row = pricing.create_pricing_plan(pricing.NewPricingPlan(company_id='gorilla', name='South', source_id='master'), admin, db)
        assert contents(db, row['id']) == east
        assert float(db.get(PricingPlan, row['id']).admin_fee) == 199
        assert (row['is_default'], db.get(PricingPlan, row['id']).active) == (False, True)
        # A new default book from a company's book: no company, never prices a job, listed with the defaults.
        midwest = pricing.create_pricing_plan(pricing.NewPricingPlan(is_default=True, name='Default Midwest', source_id='east'), admin, db)
        book = db.get(PricingPlan, midwest['id'])
        assert (book.company_id, book.is_default, book.active, contents(db, book.id)) == (None, True, False, east)
        assert {plan['name'] for plan in pricing.list_pricing_plans(None, admin, db)[:2]} == {'Default', 'Default Midwest'}
        with pytest.raises(HTTPException):
            pricing.create_pricing_plan(pricing.NewPricingPlan(name='No company', source_id='east'), admin, db)
        # Copying a book into an existing book replaces only the chosen cards.
        db.add(PricingPlan(id='old', company_id='gorilla', company_name='Gorilla Haulers', name='OLD', source_key='import:old', fuel_percent=5))
        db.flush()
        db.add_all([PricingRate(plan_id='old', destination='NY', band_label='0-500'), PricingPickupArea(plan_id='old', state='VA'),
                    PricingRule(plan_id='old', category='general', title='Crating', description='')])
        db.commit()
        copy = lambda *parts: pricing.copy_into_plan('old', pricing.CopyFromBook(source_id='master', parts=list(parts)), admin, db)
        assert copy('discounts', 'elevator', 'local')['name'] == 'OLD'
        assert contents(db, 'old') == (['NY'], ['Crating', 'Military'], east[2], ['VA'], east[4])
        assert float(db.get(PricingPlan, 'old').fuel_percent) == 5
        # As the page offers by default: every card but the transportation rates and the pickup areas.
        copy(*[part for part in PARTS if part not in ('rates', 'pickup')])
        db.expire_all()
        assert contents(db, 'old') == (['NY'], ['Military'], east[2], ['VA'], east[4])
        assert float(db.get(PricingPlan, 'old').fuel_percent) == 13
        for parts in ([], ['nothing']):
            with pytest.raises((HTTPException, ValueError)):
                copy(*parts)
        with pytest.raises(HTTPException):
            pricing.copy_into_plan(master.id, pricing.CopyFromBook(source_id=master.id, parts=['rates']), admin, db)
        # Packing rates and materials are separate cards of one table.
        db.add(PricingPacking(plan_id='master', full=2))
        db.flush()
        db.add(PricingMaterial(plan_id='master', material_id='box', name='Box', material_price=3, packing_price=1, unpacking_price=1))
        db.commit()
        copy('materials')
        db.expire_all()
        packing = db.get(PricingPacking, 'old')
        assert (packing.full, [m.name for m in packing.materials]) == (None, ['Box'])
        copy('packing')
        db.expire_all()
        assert (float(db.get(PricingPacking, 'old').full), len(db.get(PricingPacking, 'old').materials)) == (2, 1)
        # Pickup areas are a card like the others: copied only when picked.
        copy('pickup')
        db.expire_all()
        assert contents(db, 'old')[3] == ['MD']
        # A book's name and company are edited with its details; None leaves it with no company.
        details = dict(fuel_percent=13, admin_fee=199, price_valid_days=10)
        db.add(Company(id='movers', name='Movers 95'))
        db.commit()
        pricing.update_pricing_section('master', 'details', pricing.SectionUpdate(name=' Default ', company_id=None, **details), admin, db)
        assert (master.company_id, master.company_name, master.name) == (None, '', 'Default')
        pricing.update_pricing_section('old', 'details', pricing.SectionUpdate(name='OLD', company_id='movers', **details), admin, db)
        assert (db.get(PricingPlan, 'old').company_id, db.get(PricingPlan, 'old').company_name) == ('movers', 'Movers 95')
        with pytest.raises(HTTPException):
            pricing.update_pricing_section('old', 'details', pricing.SectionUpdate(name='OLD', company_id='nobody', **details), admin, db)
        # The source stays as it was; deleting a book takes its local pricing with it.
        assert contents(db, 'east') == east
        pricing.delete_pricing_plan('old', admin, db)
        assert db.get(AppSetting, 'local_pricing:old') is None
    engine.dispose()


def test_every_table_of_a_book_belongs_to_a_card():
    from pricing_books import PARTS, book_tables
    cards = {name for part in PARTS.values() for name in part.get('tables', ())} | {'pricing_packing'}
    assert {table.name for table in book_tables()} == cards
