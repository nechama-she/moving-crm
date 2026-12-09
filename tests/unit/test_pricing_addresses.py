import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
import sys

import pytest
from fastapi import HTTPException

BACKEND = Path(__file__).resolve().parents[2] / 'backend'
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from local_pricing import match_region_from_address
from pricing_addresses import pricing_location
from pricing_addresses import with_job_locations
import json


def test_monroe_georgia_needs_no_lookup():
    assert pricing_location('Monroe, Georgia') == ('GA', '')
    assert match_region_from_address('Monroe, Georgia', ['FL', 'GA'], *pricing_location('Monroe, Georgia')) == 'GA'


def test_known_zip_needs_no_lookup():
    assert pricing_location('Mohegan Lake, New York 10547') == ('NY', '10547')
    assert pricing_location('30655') == ('GA', '30655')
    assert pricing_location(None) == ('', '')


def test_address_without_a_state_is_rejected():
    # No state in the address and none saved from the browser: the server does not look it up.
    with pytest.raises(HTTPException) as error:
        pricing_location('123 Main St, Monroe')
    assert error.value.status_code == 422


@pytest.mark.parametrize('address,expected', [
    ('California, USA', ('CA', '')),
    ('Monroe, GA, USA', ('GA', '')),
    ('Mohegan Lake, New York 10547', ('NY', '10547')),
    ('Charleston, West Virginia', ('WV', '')),
    ('Washington, DC, United States', ('DC', '')),
])
def test_explicit_states_need_no_lookup(address, expected):
    assert pricing_location(address) == expected


def test_browser_city_coordinates_are_used_for_travel_without_server_lookup(monkeypatch):
    import travel_routes
    addresses = ['Rockville, MD, USA', 'Washington, DC 20002, USA', 'Maryland']
    locations = [dict(address=address, state=state, zip_code=zip_code, latitude=39-i/10, longitude=-77)
                 for i, (address, state, zip_code) in enumerate(zip(addresses, ['MD', 'DC', 'MD'], ['', '20002', '']))]
    job = SimpleNamespace(customer_packing_package=json.dumps({'pricing_locations': locations}))
    lookup = MagicMock(side_effect=AssertionError('Server geocoding must not run'))
    monkeypatch.setattr(travel_routes, 'locate', lookup)
    @with_job_locations
    def calculate(lead, job, db):
        assert pricing_location(addresses[0]) == ('MD', '')
        return travel_routes.estimate_travel(addresses[2], addresses[0], addresses[1])
    result = calculate(None, job, None)
    assert result['total_miles'] > 0
    assert 'Google Maps' in result['source']
    lookup.assert_not_called()


def test_oregon_long_distance_selects_book_with_destination_coverage():
    from pickup_areas import select_pickup_plan
    from zip_state import delivery_location
    source = BACKEND / 'routes/pricing.py'
    nodes = [n for n in ast.parse(source.read_text(encoding='utf-8')).body if getattr(n, 'name', '') in ('infer_job_move_type', '_match_job_move_type', '_plan_destination_for_delivery')]
    for node in nodes:
        node.decorator_list = []
        node.returns = None
        for arg in node.args.args:
            arg.annotation = None
    scope = dict(delivery_location=delivery_location, select_pickup_plan=select_pickup_plan,
                 match_region_from_address=match_region_from_address, local_route_matches=lambda *args:False,
                 LocalPricingRoute=MagicMock())
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), 'exec'), scope)
    east = SimpleNamespace(company_id='co', pickup_rows=[SimpleNamespace(state='MD', zip_code='')], name='East', rates=[SimpleNamespace(destination='GA')])
    west = SimpleNamespace(company_id='co', pickup_rows=[SimpleNamespace(state='MD', zip_code='')], name='West', rates=[SimpleNamespace(destination='Oregon (970-979)')])
    job = SimpleNamespace(company_id='co', pickup_zip='Rockville, MD, USA', delivery_zip='Eugene, Oregon 97405')
    db = MagicMock()
    db.query.return_value.filter.return_value.order_by.return_value.all.return_value = []
    assert scope['infer_job_move_type'](SimpleNamespace(company_id='co'), job, db, [east,west]) == ('Long Distance', west)


@pytest.mark.parametrize('options,state,zip_code', [
    (['FL', 'NY'], 'GA', ''), (['GA (300-305)'], 'GA', '30655'),
    (['GA (300-305)', 'GA (306-309)'], 'GA', ''), (['FL', 'NY'], '', ''),
])
def test_pricing_does_not_fall_back_to_unrelated_rate(options, state, zip_code):
    source = Path(__file__).resolve().parents[2] / 'backend/routes/pricing.py'
    node = next(n for n in ast.parse(source.read_text(encoding='utf-8')).body if getattr(n, 'name', '') == '_plan_destination_for_delivery')
    scope = {'PricingPlan': object, 'match_region_from_address': match_region_from_address}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), 'exec'), scope)
    plan = SimpleNamespace(rates=[SimpleNamespace(destination=value) for value in options])
    assert scope['_plan_destination_for_delivery'](plan, '', state, zip_code) == ''


def test_local_route_uses_the_read_zip_and_a_whole_state_is_never_local():
    from local_pricing import local_route_matches
    assert local_route_matches(('VA', '20191'), ('MD', '20901'), 'VA(201XX-232XX)', 'MD')
    assert not local_route_matches(('VA', '12157'), ('MD', '20901'), 'VA(201XX-232XX)', 'MD')
    # A whole state picked: no ZIP, so it cannot be known to be local, even on a state-wide route.
    assert not local_route_matches(('VA', ''), ('MD', '20901'), 'VA', 'MD')


def test_unpicked_addresses_lists_text_without_a_google_pick_until_signed():
    import json
    from datetime import datetime, timezone
    from pricing_addresses import unpicked_addresses
    lead = SimpleNamespace(created_at=datetime(2026, 12, 9, 2, 35, tzinfo=timezone.utc))
    job = SimpleNamespace(id='job-1', pickup_zip='12157 Captiva Court, Reston, VA 20191, USA', delivery_zip='Silver Spring, MD',
                          customer_packing_package=json.dumps({'pricing_locations': [{'address': 'silver spring, md '}]}))
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    assert unpicked_addresses(lead, job, db) == ['pickup']
    db.query.return_value.filter.return_value.first.return_value = ('signature-1',)
    assert unpicked_addresses(lead, job, db) == []


def test_unpicked_addresses_leaves_leads_created_before_december_8_935_pm():
    from datetime import datetime, timezone
    from pricing_addresses import unpicked_addresses
    job = SimpleNamespace(id='job-1', pickup_zip='Ashland, NE', delivery_zip='Gastonia, NC', customer_packing_package=None)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    for created in (None, datetime(2026, 12, 9, 2, 34, 59, tzinfo=timezone.utc)):
        assert unpicked_addresses(SimpleNamespace(created_at=created), job, db) == []
    assert unpicked_addresses(SimpleNamespace(created_at=datetime(2026, 12, 9, 2, 35, tzinfo=timezone.utc)), job, db) == ['pickup', 'delivery']
