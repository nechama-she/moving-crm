import ast
import math
import re
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def pricing():
    source = Path(__file__).resolve().parents[2] / "backend/routes/pricing.py"
    names = {"customer_minimum_volume", "_service_billable_volume", "_charge_amount", "_transportation_price", "_rounded_cubic_feet", "compute_plan_calculation", "lookup_pricing"}
    nodes = [node for node in ast.parse(source.read_text(encoding="utf-8")).body
             if isinstance(node, ast.FunctionDef) and node.name in names]
    for node in nodes:
        node.decorator_list = []
        # Keep plain constant defaults (like customer_price=False); drop ones naming things this scope lacks.
        if not all(isinstance(default, ast.Constant) for default in node.args.defaults):
            node.args.defaults = []
        node.returns = None
        for arg in node.args.args:
            arg.annotation = None
    scope = {"Decimal": Decimal, "math": math, "re": re,
             "_parsed_move_date": lambda *args: None,
             "_packing_service_charges": lambda *args: [], "_bulky_item_charges": lambda *args: [],
             # The book's optional cards and fees are not set up here: only transportation is priced.
             "pending_line": __import__("charge_errors").pending_line, "_rule_charges": lambda *args: [],
             "plan_storage_card": lambda plan: None, "plan_shuttle_card": lambda plan: None,
             "plan_elevator_card": lambda plan: None, "plan_long_carry_card": lambda plan: None,
             "plan_stairs_card": lambda plan: None, "delivery_fee": lambda *args, **kwargs: None,
             "origin_fee": lambda *args, **kwargs: None, "delivery_location": lambda address: ("", ""),
             "storage_quote": __import__("storage_pricing").storage_quote, "shuttle_option": __import__("shuttle").shuttle_option,
             "elevator_quote": __import__("elevator_pricing").elevator_quote, "stairs_quote": __import__("stairs_pricing").stairs_quote,
             "long_carry_quote": __import__("long_carry_pricing").long_carry_quote}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), scope)
    return scope


@pytest.mark.parametrize('move_type,expected', [('Long Distance', 286), ('Local', None)])
def test_customer_minimum_uses_destination_without_packing(pricing, move_type, expected):
    plan = SimpleNamespace(rates=[rate(801, None), rate(286, 800)])
    pricing['infer_job_move_type'] = lambda *args: (move_type, plan)
    pricing['delivery_location'] = lambda value: ('NY', '10001')
    pricing['_plan_destination_for_delivery'] = lambda *args: 'NY'
    assert pricing['customer_minimum_volume'](SimpleNamespace(), SimpleNamespace(delivery_zip='10001'), None) == expected


def rate(low, high, price="4.25", minimum="1692.80"):
    row = SimpleNamespace(destination="NY", cubic_feet_min=low, cubic_feet_max=high,
                          rate=Decimal(price), minimum_price=Decimal(minimum) if minimum else None)
    row.to_dict = lambda: {"destination": row.destination, "min": low}
    return row


@pytest.mark.parametrize("volume,expected", [(5, 1692.80), (181.1, 1692.80), (280, 1692.80),
    (285, 1692.80), (286, 1692.80), (500, 2125), (800, 3400), (801, 3204)])
def test_calculator_and_quote_share_minimum_rule(pricing, volume, expected):
    plan = SimpleNamespace(rates=[rate(801, None, "4"), rate(286, 800)],
                           fuel_percent=Decimal(13), admin_fee=None, services=[], bulky_items=[], rules=[])
    body = SimpleNamespace(destination=" ny ", cubic_feet=volume, move_date=None,
                           quantities={}, bulky_items=[], selected_charges={}, manual_amounts={})
    result = pricing["compute_plan_calculation"](plan, body)
    pricing["_plan_or_404"] = lambda *args: plan
    quote = pricing["lookup_pricing"]("plan", "NY", volume, None, None)
    assert result["base_price"] == quote["base_price"] == expected
    assert result["total"] == pytest.approx(expected * 1.13)
    assert quote["total_before_services"] == pytest.approx(expected * 1.13)
    assert body.cubic_feet == volume


@pytest.mark.parametrize("destination,volume", [("NJ", 5), ("NY", 850), ("NY", 1100)])
def test_no_fallback_for_other_destinations_or_gaps(pricing, destination, volume):
    plan = SimpleNamespace(rates=[rate(286, 800), rate(900, 1000)])
    assert pricing["_transportation_price"](plan, destination, volume)[3] is None


def test_below_band_requires_configured_minimum(pricing):
    plan = SimpleNamespace(rates=[rate(286, 800, minimum=None)])
    assert pricing["_transportation_price"](plan, "NY", 5)[3] is None


@pytest.mark.parametrize("floor,volume,expected", [(286, 24, 286), (286, 286, 286), (350, 24, 350), (286, 400, 400)])
def test_extra_services_use_destination_band_minimum(pricing, floor, volume, expected):
    other = rate(900, None)
    other.destination = "FL"
    plan = SimpleNamespace(rates=[other, rate(floor, 800)], fuel_percent=None, admin_fee=None, services=[SimpleNamespace(id="services", name="Services")], bulky_items=[], rules=[])
    charges = [
        {"id": kind, "name": kind, "description": "", "calculation_type": kind,
         "rate": 2, "default_selected": True, "applies": True, "automatic": False}
        for kind in ("per_cf", "per_cf_month", "fixed", "per_unit")
    ]
    pricing["_packing_service_charges"] = lambda *args: charges
    body = SimpleNamespace(destination="NY", cubic_feet=volume, move_date=None,
                           quantities={"per_cf_month": 2, "per_unit": 3}, bulky_items=[],
                           selected_charges={}, manual_amounts={},
                           # The rest of the calculator's input, left empty as a blank form sends it.
                           pickup_address="", delivery_address="", available_date="", shuttle_access=None,
                           pickup_elevator=None, delivery_elevator=None, pickup_carry_feet=None,
                           delivery_carry_feet=None, pickup_flights=None, delivery_flights=None)
    result = pricing["compute_plan_calculation"](plan, body)
    amounts = {charge["id"]: charge["amount"] for charge in result["charges"]}
    assert amounts == {"per_cf": expected * 2, "per_cf_month": expected * 4, "fixed": 2, "per_unit": 6}
    assert body.cubic_feet == volume
