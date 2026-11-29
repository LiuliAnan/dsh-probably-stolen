import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from acceptance.water_guest_replay import coverage, replay_day
from pawnshop_mcp.water_customers import assessment, batch_matches, panel_requirements


def guest(*speech, name='同名访客', intent='SELLNBUY', header='', texts=(), history=()):
    return {'customer_id':'customer:10','customer_name':name,'intent':intent,'header':header,
            'observed_customer_speech':list(speech),'dialogue_history':list(history),'negotiation_texts':list(texts)}


def meets(need, grade):
    return batch_matches(need,{'product':{'grade':grade}})


class DemandTests(TestCase):
    def test_explicit_water_works_without_showcase_attraction(self):
        need=assessment(guest('我需要一瓶水，现在就要。',name='企业代表'))
        self.assertEqual((need['kind'],need['requested_bottles']),('water_buyer',1))
        self.assertTrue(meets(need,'基础水'))
        self.assertFalse(meets(need,'幽灵水'))

    def test_base_with_preference_is_not_hard_preferred_grade(self):
        need=assessment(guest('有基础水吗？','有优质水就再好不过了。'))
        self.assertEqual((need['minimum_grade'],need['preferred_grade']),('基础水','优质水'))
        self.assertTrue(meets(need,'基础水'))
        high=assessment(guest('我只买纯水。'))
        self.assertFalse(meets(high,'基础水'))
        self.assertTrue(meets(high,'纯水'))

    def test_does_not_confuse_rolling_history_supply_or_neon_for_demand(self):
        past=guest('有烟吗？',history=['上一位：我正在囤水。'])
        self.assertNotEqual(assessment(past)['kind'],'water_buyer')
        self.assertEqual(assessment(guest('我有些水要卖。',intent='SELL'))['kind'],'water_supply_lead')
        self.assertNotEqual(assessment(guest(header='吸引原因： 展示柜内的水霓虹灯牌'))['kind'],'water_buyer')

    def test_detects_panel_interest_restriction_and_conflict(self):
        texts=['购买','限制条件：','种类多样','感兴趣的商品：','材料','模组','顾客预算','417','总计','0']
        self.assertEqual(panel_requirements(texts),{'restrictions':['种类多样'],'interests':['材料','模组']})
        self.assertEqual(assessment(guest('我需要一瓶水。',texts=texts))['kind'],'water_requirements_unclear')
        self.assertEqual(assessment(guest(texts=['购买','感兴趣的商品：','瓶装水','总计','0']))['kind'],'water_buyer')

    def test_current_panel_interest_overrides_lingering_water_attraction_header(self):
        t=guest('你这里要是有化学用品的话，我全要了。',header='吸引原因： 展示柜内的水',
                texts=['买卖','感兴趣的商品：','化学用品','顾客预算','75信用点'])
        need=assessment(t)
        self.assertEqual(need['kind'],'other_purchase_or_unverified')
        self.assertEqual(need['interests'],['化学用品'])

    def test_attraction_must_be_rendered_for_the_current_buyer(self):
        header='吸引原因： 展示柜内的水'
        wrong=guest(header=header,texts=['买卖','你的资金','565信用点','下层区化学家'])
        right=guest(header=header,texts=['买卖','顾客预算','90信用点',header])
        self.assertNotEqual(assessment(wrong)['kind'],'water_buyer')
        self.assertEqual(assessment(right)['kind'],'water_buyer')

    def test_no_implicit_sale_when_quantity_or_grade_is_ambiguous(self):
        for text in ('我需要两瓶基础水。','我需要水，不要基础水。','我需要优质水和纯水。'):
            with self.subTest(speech=text):
                self.assertEqual(assessment(guest(text))['kind'],'water_requirements_unclear')


class ReplayTests(TestCase):
    def test_replay_separates_same_name_and_rejects_foreign_or_unproved_effect(self):
        scope={'session_id':'s','slot_id':346,'run_id':'r'}
        with TemporaryDirectory() as temp:
            root=Path(temp)
            def write(i,name,d):
                (root/f'{i:05d}-{name}.json').write_text(json.dumps(d),encoding='utf-8')
            def trade(i,t,session='s'):
                write(i,'read-trade.inspect',{'session_id':session,'status':'completed','data':t})
            a=guest('我正在囤水。')
            trade(1,a)
            write(2,'dispatch-intent',{'identity':scope,'request_id':'wrong','operation':'shop.control',
                  'args':{'action':'dismiss','customer_id':'customer:11'}})
            req={'operation':'shop.control','request_id':'x'}
            write(3,'dispatch-intent',req|{'identity':scope,'args':{'action':'dismiss','customer_id':'customer:10'}})
            write(4,'dispatch-receipt',req|{'status':'invoked','session_id':'foreign'})
            write(5,'dispatch-effect',req|{'observed':True})
            trade(6,guest('我需要一瓶水。')|{'customer_id':'customer:foreign'},'foreign')
            trade(7,guest('我有些水要卖。',intent='SELL')|{'customer_id':'customer:11'})
            write(8,'water-customer-assessment',{'customer_id':'customer:11','operation':'submit_staple_purchase',
                  'direction':'customer_sells'})
            write(9,'water-staple-buy-verified',{'transaction':{'customer_id':'customer:11','verified':True,'mode':'buy','price':10}})
            trade(10,{'customer_id':None})
            day=replay_day(root,1,scope)
            result=day['visits']
            self.assertEqual(coverage([day])['visits_with_recorded_decision'],1)
            self.assertEqual(coverage([day])['dual_visits_with_both_directions_recorded'],0)
            self.assertEqual([r['mode'] for r in result[1]['transactions']],['buy'])
        self.assertEqual([g['analysis']['kind'] for g in result],['water_buyer','water_supply_lead'])
        self.assertEqual(len(result[0]['actions']),1)
        self.assertFalse(result[0]['actions'][0]['verified'])
        self.assertFalse(result[1]['actions'])
        self.assertEqual(len(result[0]['departures']),1)
