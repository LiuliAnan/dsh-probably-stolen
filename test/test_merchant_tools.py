"""Replay public, redacted APIbridge 2026-11-17 S6d/e observations; game is not started."""
import copy
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'integrations' / 'dsh' / 'legacy' / 'bridge'))
from pawnshop_skill_mcp.item_prices import catalog, lookup_price, match
from pawnshop_skill_mcp.merchant_tools import BARGAIN_SOURCE, MerchantTools, magnifier_facts
from pawnshop_skill_mcp.native_actions import NativeShift as ModelShift, item_ref
from pawnshop_mcp.shift import Review


EVIDENCE = json.loads((ROOT / 'test/fixtures/native-merchant-visible.json').read_text(encoding='utf-8'))


class ItemPrices(unittest.TestCase):
    def test_structured_catalog_contains_exact_cn_en_alias_and_zero(self):
        rows, _, _ = catalog()
        self.assertEqual(len(rows), 270)
        for q in ('一包海明威香烟', '香烟', 'Pack of Hemingway Cigarettes', '一包海明威香烟 （赝品）'):
            row, = lookup_price('search', q, 'prices')
            self.assertEqual(row['base_value'], 80)
            self.assertEqual(row['authority'], 'wiki_base_value_not_live_quote')
            self.assertEqual(lookup_price('section', row['id'], 'prices'), [row])
        self.assertEqual(match('食品券（200信用点）')['base_value'], 30)
        zero = next(r for r in rows.values() if r['base_value'] == 0)
        self.assertEqual(match(zero['name'])['base_value'], 0)
        self.assertIsNone(match('三包海明威香烟'))

    def test_observation_keeps_catalog_separate_from_actual_offer(self):
        s = ModelShift(Mock(), {}, Mock(), ROOT, 'shift')
        s.merchant_tools_enabled = True
        row = s.describe_item({'item_id':'x','side':'back','label':'一包海明威香烟 （赝品）','offer':42},enrich=False)
        self.assertEqual(row['offer'],42)
        self.assertEqual(row['catalog_base_price']['base_value'],80)
        self.assertEqual(row['quote_state'],'native_single_quote')


class MerchantReplay(unittest.TestCase):
    def setUp(self):
        self.stage = MerchantTools()
        self.stage.preflight_kind = self.stage.preflight_item_ref = None
        self.actions = copy.deepcopy(EVIDENCE['before_mark'])
        self.stage.state = lambda resource: {'data': self.actions if resource == 'actions' else self.items}
        self.tool = {'item_id':'tool','container_id':'stock','label':'放大镜','count':1,'observation':{'token':'t'}}
        self.good = {'item_id':'sample','label':'一包海明威香烟','count':1,'observation':{'token':'g'},'owned':False,'side':'front'}
        self.items = [self.tool, self.good]
        self.trade = {'customer_id':'seller','cash':120,'intent':'SELL','goods':[dict(self.good)],
                      'containers':{'stock':'stock'},'observed_customer_speech':['有货'],
                      'readiness':{'counter_goods_complete':True,'negotiation_open':False}}
        self.stage.trade = lambda: self.trade
        self.native = {'available':False}
        self.market = {'bargaining':{'available':False,'source':BARGAIN_SOURCE}}
        def read(op, args=None):
            if op == 'inspection.read':
                return self.native
            if op == 'business.inspect':
                return self.market
            if op == 'items.targets':
                return {'source_item_id':args['item_id'],'target_item_id':args['target_item_id'],'native_may':True,'native_can':True}
            raise AssertionError(op)
        self.stage.read = read
        self.opts = []

    def add(self, kind, label, op, args, proof, extra=None, **kwargs):
        self.opts.append(SimpleNamespace(kind=kind, label=label, op=op, args=args, proof=proof, extra=extra, bindings=kwargs))

    def click(self, kind, label, row, proof, extra=None, **kwargs):
        self.add(kind, label, 'action.execute', {'action_id':row['id']}, proof, extra, **kwargs)

    def inspect(self):
        self.opts.clear()
        public = {'customer':{'visit_ref':'visit'}}
        exclusive = self.stage.inspection_options(public,self.add,self.click,self.actions,self.trade,item_ref,can_start=True)
        return public, exclusive

    def activate(self, flavor='second', visit='seller'):
        self.native = dict(EVIDENCE[flavor], item_id='sample', tool_item_id='tool')
        self.stage.magnifier_binding = ('sample','tool',visit,item_ref(self.good))

    def kinds(self, kind):
        return [opt for opt in self.opts if opt.kind == kind]

    def test_visible_seller_thing_has_prebuy_check_without_a_strip_or_payment(self):
        public, exclusive = self.inspect()
        self.assertFalse(exclusive)
        self.assertFalse(public['merchant_inspection_tool']['consumes_test_strip'])
        opt, = self.kinds('inspect_merchandise')
        self.assertEqual(opt.args, {'item_id':'tool','item_token':'t','target_item_id':'sample','target_item_token':'g'})
        self.assertFalse(opt.proof())
        self.activate()
        self.assertEqual(opt.proof()['inspection']['family'],'cigarette')
        self.native['item_id'] = 'other'
        self.assertIsNone(opt.proof())
        self.stage.magnifier_binding = None
        self.tool['container_id'] = 'front'
        self.inspect()
        self.assertFalse(self.kinds('inspect_merchandise'))

    def test_real_toggles_submit_only_one_matching_defect_then_requote(self):
        self.activate()
        public, exclusive = self.inspect()
        self.assertTrue(exclusive)
        self.assertIn('防伪标问题',public['inspection']['supported_reasons'])
        self.assertNotIn('包装盒问题',public['inspection']['supported_reasons'])
        self.assertFalse(self.kinds('confront_seller'))
        mark = next(x for x in self.kinds('mark_inspection_issue') if x.extra['issue']=='防伪标问题')
        self.assertFalse(mark.proof())
        self.actions = copy.deepcopy(EVIDENCE['after_mark'])
        self.assertTrue(mark.proof()['selected'])
        self.inspect()
        submit, = self.kinds('confront_seller')
        self.assertFalse(submit.proof())
        self.trade['observed_customer_speech'] += EVIDENCE['native_response']
        self.assertEqual(submit.proof()['price_state'],'requote_after_response')
        self.assertNotIn('price', submit.proof())
        self.trade['cash'] -= 1
        self.assertFalse(submit.proof())

    def test_standard_appearance_has_no_accusation_and_unreliable_binding_is_rejected(self):
        self.activate('first')
        public, _ = self.inspect()
        self.assertEqual(public['inspection']['facts']['assessment'],'matches_audited_visible_patterns')
        self.assertFalse(self.kinds('mark_inspection_issue'))
        self.assertFalse(self.kinds('confront_seller'))
        self.activate(visit='past-guest')
        self.actions = copy.deepcopy(EVIDENCE['after_mark'])
        self.inspect()
        self.assertFalse(self.kinds('confront_seller'))
        self.native['hidden_answer_read'] = True
        with self.assertRaisesRegex(Review,'live_target_not_verified'):
            self.inspect()

    def test_two_selected_or_incomplete_native_panel_blocks_submission(self):
        self.activate()
        self.actions = copy.deepcopy(EVIDENCE['after_mark'])
        self.actions[1]['label'] = '颜色问题 [已勾选]'
        self.inspect()
        self.assertFalse(self.kinds('confront_seller'))
        self.actions.pop()
        self.inspect()
        self.assertFalse(self.kinds('confront_seller'))

    def test_ordinary_discount_has_original_control_and_same_item_requote(self):
        self.trade['readiness']['negotiation_open'] = True
        self.trade['goods'][0].update(side='back',offer=75)
        icon = {'id':'button:b','label':'打开/关闭议价','input':'click'}
        self.actions = [icon]
        def project():
            self.opts.clear()
            return self.stage.seller_bargaining({},self.click,self.actions,self.trade,self.market,item_ref,can_start=True)
        self.assertFalse(project())
        opening, = self.kinds('open_seller_bargain')
        self.assertFalse(opening.proof())
        self.market['bargaining'].update(available=True,texts=EVIDENCE['bargain_texts'])
        self.actions = [icon,*EVIDENCE['bargain_buttons']]
        self.assertTrue(opening.proof()['bargain_panel_open'])
        self.assertTrue(project())
        self.assertEqual({x.extra['discount_percent'] for x in self.kinds('request_seller_discount')},{10,25,50,75})
        option = next(x for x in self.kinds('request_seller_discount') if x.extra['discount_percent']==10)
        self.assertIsNone(option.proof())
        self.trade['goods'][0]['offer']=68
        self.assertEqual(option.proof()['after_native_price'],68)
        self.assertEqual(option.proof()['before_native_price'],75)
        self.trade['intent']='SELLNBUY'
        self.assertTrue(project())
        self.assertFalse(self.kinds('request_seller_discount'))


if __name__ == '__main__':
    unittest.main()
