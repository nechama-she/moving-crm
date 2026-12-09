"""Exercise the section handler without importing AWS or starting the app."""
import ast
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

BACKEND = Path(__file__).resolve().parents[2] / 'backend'
sys.path.insert(0, str(BACKEND))


class HttpError(Exception):
    def __init__(self, status, detail):
        self.status_code = status


class Row(SimpleNamespace):
    def model_dump(self, exclude=None):
        return {key: value for key, value in vars(self).items() if key not in (exclude or set())}


class SectionSaveTests(unittest.TestCase):
    def setUp(self):
        self.plan = Row(services=[], rates=[], rules=[Row(id='rule', description='keep')], pickup_rows=['original'], name='Original', fuel_percent=13)
        self.plan.to_dict = lambda: {}
        tree = ast.parse((BACKEND / 'routes/pricing.py').read_text(encoding='utf-8'))
        handler = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'update_pricing_section')
        handler.decorator_list = []
        handler.args.defaults = [ast.parse('None', mode='eval').body]  # Only the response keeps its default (none here).
        future = ast.parse('from __future__ import annotations').body[0]
        from datetime import datetime, timezone
        self.scope = {'_plan_or_404': lambda *args: self.plan, '_plan_to_edit': lambda *args: self.plan, 'HTTPException': HttpError, 'json': json, 'datetime': datetime, 'timezone': timezone,
                      'PricingService': Row, 'PricingRate': Row, 'PricingRule': Row}
        for key in ['EXTRA_STOPS', 'ELEVATOR', 'LONG_CARRY', 'STAIRS', 'STORAGE', 'ORIGIN_FEE', 'DELIVERY_FEE', 'SHUTTLE', 'PACKING_CARD']:
            self.scope[key + '_PREFIX'] = key + ':'
        self.scope['BULKY_ITEM_MARKER'] = 'BULKY:'
        # Each section saves its card into its own tables; record what each save receives.
        self.saved = []
        card = lambda name: SimpleNamespace(model_validate_json=lambda text: (name, json.loads(text) if text.startswith(('{', '[')) else text))
        for name in ['ExtraStopsCard', 'ElevatorCard', 'LongCarryCard', 'StairsCard', 'StorageCard', 'ShuttleCard', 'DeliveryFeeCard']:
            self.scope[name] = card(name)
        for name in ['save_stops_card', 'save_elevator_card', 'save_long_carry_card', 'save_stairs_card', 'save_storage_card', 'save_shuttle_card']:
            self.scope[name] = lambda plan, value, name=name: self.saved.append((name, value))
        self.scope['save_fee_card'] = lambda plan, prefix, value: self.saved.append(('save_fee_card', prefix, value))
        self.scope['save_bulky_items'] = lambda plan, rows, first: self.saved.append(('save_bulky_items', [row.comments for row in rows]))
        self.scope['is_bulky_row'] = lambda row: row.comments.startswith('BULKY:')
        self.plan.bulky_items = []
        self.packing = None
        self.scope['plan_packing_card'] = lambda plan: self.packing
        self.scope['PackingCard'] = SimpleNamespace(
            model_validate_json=lambda text: SimpleNamespace(**{'partial': None, 'unpacking': None, 'materials': [], **json.loads(text)}),
            model_construct=lambda **fields: SimpleNamespace(**fields))
        self.scope['save_packing_card'] = lambda plan, value: setattr(self, 'packing', value)
        exec(compile(ast.Module(body=[future, handler], type_ignores=[]), 'section-handler', 'exec'), self.scope)
        self.db = Mock()

    def save(self, section, **values):
        body = Row(**values, model_fields_set=set(values))
        with patch.dict(sys.modules, {'fastapi': SimpleNamespace(HTTPException=HttpError)}):
            self.scope['update_pricing_section']('plan', section, body, None, self.db)

    def test_each_fee_section_saves_only_its_own_card(self):
        expected = {'extraStops': ('save_stops_card', ('ExtraStopsCard', {'new': 1})), 'elevator': ('save_elevator_card', ('ElevatorCard', {'new': 1})),
                    'longCarry': ('save_long_carry_card', ('LongCarryCard', {'new': 1})), 'stairs': ('save_stairs_card', ('StairsCard', {'new': 1})),
                    'storage': ('save_storage_card', ('StorageCard', {'new': 1})), 'shuttle': ('save_shuttle_card', ('ShuttleCard', {'new': 1})),
                    'originFees': ('save_fee_card', 'ORIGIN_FEE:', ('DeliveryFeeCard', {'new': 1})),
                    'deliveryFees': ('save_fee_card', 'DELIVERY_FEE:', ('DeliveryFeeCard', {'new': 1})),
                    'bulkyItems': ('save_bulky_items', ['BULKY:{"new": 1}'])}
        prefixes = {'extraStops': 'EXTRA_STOPS:', 'elevator': 'ELEVATOR:', 'longCarry': 'LONG_CARRY:', 'stairs': 'STAIRS:', 'storage': 'STORAGE:',
                    'originFees': 'ORIGIN_FEE:', 'deliveryFees': 'DELIVERY_FEE:', 'shuttle': 'SHUTTLE:', 'bulkyItems': 'BULKY:'}
        for section, prefix in prefixes.items():
            with self.subTest(section=section):
                untouched = Row(id='other', name='Other', comments='other', rate_text='99', sort_order=1)
                self.plan.services = [untouched]
                self.saved.clear()
                self.save(section, services=[Row(id='target', name='Target', comments=prefix+'{"new": 1}', rate_text='20')])
                self.assertEqual(self.saved, [expected[section]])
                self.assertEqual(self.plan.services, [untouched])
                self.assertEqual(vars(untouched), dict(id='other', name='Other', comments='other', rate_text='99', sort_order=1))
                self.assertEqual(self.plan.pickup_rows, ['original'])
                self.assertEqual(self.plan.fuel_percent, 13)
                self.assertEqual(self.plan.rules[0].description, 'keep')

    def test_details_save_preserves_all_rows(self):
        services, rules, rates = self.plan.services, self.plan.rules, self.plan.rates
        self.save('details', name='Updated', fuel_percent=10, admin_fee=199, price_valid_days=14)
        self.assertEqual((self.plan.name, self.plan.fuel_percent, self.plan.admin_fee, self.plan.price_valid_days), ('Updated', 10, 199, 14))
        self.assertIs(self.plan.services, services)
        self.assertIs(self.plan.rules, rules)
        self.assertIs(self.plan.rates, rates)
        self.assertEqual(self.plan.pickup_rows, ['original'])

    def test_adjustments_save_preserves_discounts_and_other_cards(self):
        fee = Row(id='fee', name='Stairs', comments='STAIRS:config', rate_text='99', sort_order=0)
        service = Row(id='service', name='Extra', comments='', rate_text='10', sort_order=1)
        discount = Row(id='discount', category='discount_percent', title='Senior', description='10', sort_order=0)
        rule = Row(id='rule', category='general', title='Adjustment', description='old', sort_order=1)
        self.plan.services = [fee, service]
        self.plan.rules = [discount, rule]
        self.save('services', services=[Row(id='service', name='Extra', comments='', rate_text='20')], rules=[Row(id='rule', category='general', title='Adjustment', description='new')])
        self.assertEqual(service.rate_text, '20')
        self.assertEqual(rule.description, 'new')
        self.assertEqual(fee.rate_text, '99')
        self.assertEqual(discount.description, '10')
        self.assertEqual(self.plan.fuel_percent, 13)
        with self.assertRaises(HttpError):
            self.save('services', services=[], rules=[discount])

    def test_materials_and_packing_do_not_overwrite_each_other(self):
        for section, expected in [('materials', ('2', ['new'])), ('packing', ('8', ['old']))]:
            with self.subTest(section=section):
                self.packing = SimpleNamespace(full='2', partial=None, unpacking=None, materials=['old'])
                self.save(section, services=[Row(id='pack', name='Packing', rate_text='', comments='PACKING_CARD:'+json.dumps({'full':'8','materials':['new']}))])
                self.assertEqual((self.packing.full, self.packing.materials), expected)

    def test_rates_leave_services_unchanged(self):
        service = Row(id='service', comments='unchanged')
        self.plan.services = [service]
        self.plan.rates = [Row(id='rate', destination='NY', band_label='Standard', rate=7)]
        self.save('rates', rates=[Row(id='rate', destination='NY', band_label='Standard', rate=6)])
        self.assertEqual(self.plan.rates[0].rate, 6)
        self.assertIs(self.plan.services[0], service)
        self.assertEqual(self.plan.pickup_rows, ['original'])

    def test_rejects_other_section_fields(self):
        with self.assertRaises(HttpError):
            self.save('stairs', services=[], rates=[])
        self.db.commit.assert_not_called()

    def test_rejects_service_from_other_section(self):
        with self.assertRaises(HttpError):
            self.save('stairs', services=[Row(id=None, name='Storage', comments='STORAGE:{}', rate_text='')])
        self.db.commit.assert_not_called()


if __name__ == '__main__':
    unittest.main()
