import ast
from pathlib import Path
import sys
import unittest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'integrations' / 'dsh' / 'legacy' / 'bridge'))
from pawnshop_skill_mcp.field_knowledge import field_lookup, pack
from pawnshop_skill_mcp.native_reference import action_help, contracts, lookup_native


def labels(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return labels(node.body) | labels(node.orelse)
    raise AssertionError(f'Unresolved public action: {ast.unparse(node)}')


def projected_kinds():
    """Check production code, not a copy of the action list in the reference."""
    kinds = set()
    for stem in ('native_actions', 'production_options', 'water_lab', 'water_infrastructure', 'merchant_tools'):
        path = REPO / 'pawnshop_skill_mcp' / (stem + '.py')
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id in ('add', 'click', 'shop') and node.args):
                continue
            arg = node.args[0]
            if isinstance(arg, ast.Name) and arg.id == 'kind':
                if stem == 'native_actions':  # local shop/click pass-through; inspect their call sites instead
                    continue
                if stem == 'production_options':
                    fix = next(n.value for n in tree.body if isinstance(n, ast.Assign)
                               and any(isinstance(t, ast.Name) and t.id == 'FIXTURES' for t in n.targets))
                    kinds.update(v for value in fix.values for v in labels(value))
                    continue
                if stem == 'water_infrastructure':
                    func = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'finance_choice')
                    assignment = next(n for n in ast.walk(func) if isinstance(n, ast.Assign)
                                      and any(isinstance(t, ast.Name) and t.id == 'kind' for t in n.targets))
                    kinds.update(labels(assignment.value))
                    continue
            kinds.update(labels(arg))
    return kinds


class NativeReference(unittest.TestCase):
    def test_every_projected_action_is_documented_and_findable(self):
        expected = projected_kinds()
        self.assertEqual(set(contracts()), expected)
        self.assertEqual(set(action_help(expected)), expected)
        for action in expected:
            with self.subTest(action=action):
                detail, = lookup_native('section', 'api:' + action)
                self.assertTrue(all(detail[key] for key in ('body', 'conditions', 'verification', 'bridge_operation')))
                self.assertNotIn('option_id', detail)
        self.assertEqual(action_help(['display_item', 'display_item']), {'display_item': contracts()['display_item']['effect']})
        self.assertEqual(action_help(['not_a_kind']), {})

    def test_exact_api_lookup_retains_different_gameplay_effects(self):
        hits = lookup_native('search', 'trade.stage')
        self.assertEqual({r['id'] for r in hits}, {'api:stage_for_quote', 'api:stage_for_wholesale', 'api:return_item'})
        self.assertEqual(len({r['body'] for r in hits}), 3)
        self.assertFalse(lookup_native('section', 'api:developer.console.execute'))
        self.assertFalse(lookup_native('section', 'api:stage_for_quote:1'))

    def test_price_contract_names_actual_snapshot_fields(self):
        evidence, = lookup_native('section', 'api:evidence')
        self.assertIn('price_evidence.state == current', evidence['body'])
        self.assertIn('price_evidence.current_native_price', evidence['body'])
        self.assertIn('quote_state == native_single_quote', evidence['body'])

    def test_v12_index_references_real_sections_and_labels_historical_facts(self):
        index, = field_lookup('section', 'guide-v1.2:index', 'shift')
        self.assertGreaterEqual(len(index['references']), 8)
        for ref in index['references']:
            found = lookup_native('section', ref) or field_lookup('section', ref, 'shift')
            self.assertEqual(len(found), 1, ref)
            if ref.startswith('guide-v1.2:'):
                row, = found
                self.assertLessEqual(row['page_start'], row['page_end'])
                self.assertIn('not_current_observation', row['authority'])
        for row in pack()['sources']:
            if row['authority'] == 'guide_rev116_not_current_observation':
                for ref in row['references']:
                    self.assertTrue(lookup_native('section', ref) or field_lookup('section', ref, 'shift'), ref)
        found = field_lookup('search', '水管水', 'shift')
        self.assertIn('guide-v1.2:p9-12-source', {r['id'] for r in found})


if __name__ == '__main__':
    unittest.main()
