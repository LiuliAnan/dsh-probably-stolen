from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integrations'/'dsh'/'legacy'/'bridge'))
import operating_policy as policy
import field_policy as field
from keeper_route import ShopkeeperShift
from pawnshop_mcp.shift import Review
from test_field_pipeline import NightBench


class RawCounter(ShopkeeperShift):
    def __init__(self, quote, *, restores=None, measured=None, unknown=False):
        self.plan={'program':'water','equipment_cap':0}; self.policy=policy.DEFAULT; self.equipment=None
        self.raw_purchases=[]; self.raw_samples=0; self.raw_spent=0; self.special_trades=[]
        self.day=8; self.wallet=300; self.quote=quote; self.restores=restores
        self.side='front'; self.open=False; self.owned=False; self.scans=0
        self.sample=measured; self.unknown=unknown
        self.sent=[]; self.analyzed=[]; self.audit=Mock(); self.rent=lambda:200
        self.goods={'item_id':'lot','label':'瓶装水（标准）','count':1,'item_token':'token'}

    def trade(self):
        return {'customer_id':'supplier','cash':self.wallet,'containers':{'stock':'stock'},
                'goods':[self.goods|{'side':self.side,'owned':self.owned,'offer':self.quote}],
                'readiness':{'negotiation_open':self.open,'counter_goods_complete':True},
                'primary':{'available':True,'label':'购买物品'}}

    def purchase_surface(self,customer): return self.panel(customer,False)
    def panel(self,customer,opened): self.open=opened; return self.trade()
    def raw_supply_status(self,stock): return True,False
    def owned_machines(self,stock): return [{'item_id':'machine'}]
    def find_named(self,_): return {'item_id':'tool'}
    def field_strip_inventory(self,stock): return {'item_id':'kit'},2
    def info(self,_): return '750 ml / 750 ml\n[标签] 铁锈水'
    def visible(self,_): return self.goods|{'container_id':'stock'} if self.owned else None
    def read(self,op,args=None):
        if op=='shop.ledger': return {'actual_cash':self.wallet}
        return {'item_id':'lot','item_token':'token','text':self.info('lot'),'valid':True,'water_appearance':{
            'available':True,'source':'native_visible_liquid_overlay','sprite':'normal_dark_100',
            'declared_label':'铁锈水','is_measurement':False,'strip_used':False,'tint_rgb':'#6B9D89',
            'color_family':'dark','assessment':'discolored'}}
    def change(self,op,args):
        self.sent.append(op)
        if op=='trade.stage':
            self.side=args.get('side','back')
            if self.side=='front' and self.restores is not None:self.quote=self.restores
            return {}
        if self.unknown:raise Review('unknown_original_receipt')
        before=self.wallet; self.wallet-=args['expected_price']; self.owned=True
        return {'mode':'buy','status':'completed','verified':True,'day':self.day,'customer_id':'supplier',
                'price':before-self.wallet,'cash_before':before,'cash_after':self.wallet,'goods':[{'item_id':'lot','count':1}]}
    def scan(self,_ident,_tool):
        assert self.side=='front' and not self.open
        self.scans+=1
        self.sample={'grade':'铁锈水','purity':'91.75','strip_id':'strip','scan_sequence':3}
        return self.sample
    def wait(self,fn,why):
        if (v:=fn()) is None:raise Review(why)
        return v
    def customer_plan(self,_t,op,reason,**k): self.analyzed.append((op,reason,k))


class EconomyTests(unittest.TestCase):
    def test_last_owned_strip_does_not_suppress_rational_preemptive_restock(self):
        from operating_policy import DEFAULT, strip_restock_budget
        args={'reserve':254,'cash':439,'strips':1,'days_left':4,'daily_usage':[1]*5}
        appraisal=strip_restock_budget(DEFAULT,**args)
        self.assertEqual(appraisal['cap'],32)
        self.assertEqual(appraisal['expected_shortage'],3)
        self.assertEqual(strip_restock_budget(DEFAULT,**(args|{'cash':282}))['cap'],28)

    def test_liquidity_requires_read_only_verified_empty_supply(self):
        from operating_policy import DEFAULT
        from keeper_route import ShopkeeperShift
        s=object.__new__(ShopkeeperShift);s.plan={'day_limit':14};s.day=10;s.policy=DEFAULT
        s.pending=[{'origin':'overnight','amount_ml':750,'product':{'grade':'优质水'}}]
        s.sale_evidence={};s.strip_kit_buys=[];s.kit_history=[];s.strip_use_history=[1]*5;s.used_strips={'last'}
        s.purchase_reserve=Mock(return_value=254);s.field_scanner=Mock(return_value=None)
        s.field_kit_inventory=Mock(return_value=None)
        current={'cash':252,'containers':{'stock':'stock'}}
        self.assertIsNone(s.diagnostic_liquidity_need(current))
        s.field_kit_inventory.assert_called_once_with('stock',open_incomplete=False)
        s.field_kit_inventory.return_value=[(None,1)];self.assertIsNone(s.diagnostic_liquidity_need(current))
        s.field_kit_inventory.return_value=[(None,0)];self.assertEqual(s.diagnostic_liquidity_need(current),(-2,32))
        s.sale_evidence['old']={'floor_mode':'premium_diagnostic_liquidity'}
        self.assertIsNone(s.diagnostic_liquidity_need(current))

    def test_proven_premium_liquidity_for_last_strip_still_needs_positive_margin(self):
        from operating_policy import DEFAULT, diagnostic_liquidity_quote
        batch={'origin':'overnight','amount_ml':750,'product':{'grade':'优质水'}}
        reject={'allowed':False,'reason':'water_quote_below_grade_floor','grade_floor':53,
                'minimum_quote':53,'direct_cost_estimate':21,'contribution_estimate':24}
        check=lambda b=batch,e=reject,q=45,free=-2,kit=32:diagnostic_liquidity_quote(DEFAULT,b,e,q,free_cash=free,refill_budget=kit)
        self.assertTrue(check()['allowed']);self.assertEqual(check()['minimum_quote'],45)
        self.assertFalse(check(q=44)['allowed']);self.assertFalse(check(free=-14)['allowed'])
        self.assertFalse(check(free=35)['allowed']);self.assertFalse(check(e=reject|{'direct_cost_estimate':30})['allowed'])
        for grade in ('基础水','纯水'):
            self.assertFalse(check(b=batch|{'product':{'grade':grade}})['allowed'])
        self.assertFalse(check(b=batch|{'origin':'starter'})['allowed'])

    def test_reject_zero_policy_and_inconsistent_floor(self):
        self.assertEqual(policy.validate(policy.DEFAULT),policy.DEFAULT)
        for mod in ({'basic_per_100ml':0},{'fine_per_100ml':10,'pure_per_100ml':9},{'raw_daily_cap':True},{'ignore_costs':True}):
            with self.assertRaises(ValueError):policy.validate(policy.DEFAULT|mod)

    def test_basic_profitable_allowed_native_low_quote_and_estimated_loss_rejected(self):
        lot={'origin':'starter_bucket','amount_ml':750,'strips_used':1,'product':{'grade':'基础水'}}
        row=policy.sale_economics(policy.DEFAULT,lot,5,40,unreserved_cash=69)
        self.assertEqual((row['allowed'],row['minimum_quote'],row['direct_cost_estimate']),(True,38,17))
        self.assertEqual(policy.sale_economics(policy.DEFAULT,lot,5,35,unreserved_cash=69)['reason'],'water_quote_below_grade_floor')
        hold=policy.sale_economics(policy.DEFAULT,lot,5,40,unreserved_cash=98)
        self.assertEqual((hold['allowed'],hold['minimum_quote'],hold['floor_mode']),(False,45,'basic_regular'))
        costly=policy.DEFAULT|{'processing_per_100ml':5}
        self.assertEqual(policy.sale_economics(costly,lot,5,40,unreserved_cash=69)['reason'],'water_quote_below_cost_and_contribution')
        self.assertFalse(policy.sale_economics(policy.DEFAULT,lot|{'origin':'unknown'},5,400,unreserved_cash=69)['allowed'])

    def test_aged_rotation_required_two_days_same_batch_and_keeps_both_minima(self):
        lot={'origin':'starter_bucket','day':3,'amount_ml':750,'strips_used':1,'product':{'grade':'基础水'}}
        p=policy.DEFAULT
        lower=policy.sale_economics(p,lot,5,35,unreserved_cash=98)
        policy.remember_profitable_hold(p,lot,35,lower,3)
        self.assertNotIn('profitable_basic_hold_days',lot)
        held=policy.sale_economics(p,lot,5,40,unreserved_cash=98)
        for day in (3,3):policy.remember_profitable_hold(p,lot,40,held,day)
        self.assertFalse(policy.can_rotate_aged_basic(lot,5,False))
        policy.remember_profitable_hold(p,lot,40,held,4)
        self.assertFalse(policy.can_rotate_aged_basic(lot,4,False))
        self.assertTrue(policy.can_rotate_aged_basic(lot,5,False))
        self.assertFalse(policy.can_rotate_aged_basic(lot,5,True))
        sale=policy.sale_economics(p,lot,5,40,unreserved_cash=98,aged_rotation=True)
        self.assertTrue(sale['allowed']); self.assertEqual(sale['floor_mode'],'basic_aged_rotation')
        self.assertFalse(policy.sale_economics(p,lot,5,35,unreserved_cash=98,aged_rotation=True)['allowed'])

    def test_missing_processing_never_opens_kit_or_stages_raw(self):
        c=RawCounter(9)
        with patch.object(c,'raw_supply_status',return_value=(False,False)),patch.object(c,'field_strip_inventory') as count:
            self.assertFalse(c.buy_field_water('supplier'))
            count.assert_not_called()
        self.assertEqual(c.analyzed[-1][1],'raw_no_verified_processing_capacity')
        self.assertEqual(c.sent,[])

    def test_owned_raw_only_blocks_buy_if_can_be_bottled(self):
        b=NightBench()
        b.starter_source=b.faucet_source=None
        m=b.machine('machine')|{'item_id':'machine'}
        read=b.read
        b.read=lambda op,args: m if op=='machines.inspect' else read(op,args)
        self.assertEqual(b.raw_supply_status('stock'),(True,True))
        b.powerslot['members']=[]
        self.assertEqual(b.raw_supply_status('stock'),(False,True))
        self.assertEqual(policy.raw_screen(volume=750,capacity=750,appearance={'available':True},sample=None,
            supply_ready=False,free_source=True,holding=False,strips=3,daily_remaining=16),
            'raw_no_verified_processing_capacity')
        b.powerslot['members']=['cell']
        b.liquid['measure']=[750,750,'基础水']
        self.assertEqual(b.raw_supply_status('stock'),(True,False))

    def test_single_supplier_wait_and_no_water_probes_for_a_pure_staple_offer(self):
        c=ShopkeeperShift.__new__(ShopkeeperShift)
        c.plan={'program':'water','equipment_cap':288}; c.equipment=None
        c.customer_plan=Mock(); c.buy_field_water=Mock(); c.buy_packaging=Mock(); c.offer_equipment=Mock()
        c.buy_field_staple=Mock(return_value=True)
        t={'customer_id':'seller','customer_name':'拾荒客','goods':[{'owned':False,'side':'front','count':1,'label':'一卷厕纸'}]}
        c.purchase_surface=Mock(return_value=t)
        self.assertTrue(c.buy_staple('seller',t))
        c.purchase_surface.assert_called_once_with('seller')
        c.buy_field_staple.assert_called_once_with('seller',surface=t)
        for skipped in (c.buy_field_water,c.buy_packaging,c.offer_equipment):skipped.assert_not_called()
        c.purchase_surface.reset_mock(); c.purchase_surface.return_value=None
        self.assertFalse(c.buy_staple('seller',t))
        c.purchase_surface.assert_called_once_with('seller')
        self.assertEqual(c.customer_plan.call_args.args[-1],'no_ready_native_supplier_counter')

    def test_paid_original_bottle_principal_and_one_supplier_sample_not_double_counted(self):
        lot={'origin':'overnight','amount_ml':750,'strips_used':1,'product':{'grade':'优质水'},
             'raw':{'origin':'paid_raw_bottle','purchase_price':12,'purchased_ml':750,'procurement_strips':1}}
        row=policy.sale_economics(policy.DEFAULT,lot,5,57,unreserved_cash=98)
        self.assertEqual(row['direct_cost_inputs']['acquired_water_and_container_paid'],12)
        self.assertEqual(row['direct_cost_inputs']['package_opportunity_estimate'],0)
        self.assertEqual(row['contribution_estimate'],25)
        self.assertFalse(policy.sale_economics(policy.DEFAULT,lot|{'amount_ml':450},5,57,unreserved_cash=98)['allowed'])

    def test_prefer_explicit_quality_or_conserve_premium(self):
        b=[{'final_id':g,'amount_ml':m,'product':{'grade':g}} for g,m in [('优质水',750),('基础水',750),('纯水',1500)]]
        self.assertEqual(field.sale_candidates(b,lambda _:True)[0]['final_id'],'基础水')
        self.assertEqual(field.sale_candidates(b,lambda _:True,preferred='优质水')[0]['final_id'],'优质水')

    def test_same_observed_customer_classification_in_decision_audit(self):
        shift=ShopkeeperShift.__new__(ShopkeeperShift)
        shift.plan={'program':'water'}; shift.audit=Mock(); shift.customer_plans=set(); shift.pending=[]
        shift.day=5; shift.guest_reviews={}
        trade={'intent':'SELLNBUY','customer_id':'star','observed_customer_speech':['喂！我想买些水。','基础水就行，如果你有优质水也可以！']}
        shift.customer_plan(trade,'assess','replay')
        event=shift.audit.log.call_args_list[0].args[1]
        self.assertEqual(event['kind'],field.assess(trade)['kind'])
        self.assertEqual(event['kind'],'water_buyer')
        self.assertEqual(event['directions'],['customer_buys','customer_sells'])

    def test_missing_capacity_owned_supply_and_no_strip_are_distinct(self):
        b=dict(volume=750,capacity=750,appearance={'available':True,'color_family':'dark','assessment':'discolored'},
               sample=None,supply_ready=True,free_source=False,holding=False,strips=2,daily_remaining=16)
        for mod,reason in [({},'raw_request_native_quote'),({'free_source':True},'raw_owned_or_verified_supply_covers_batch'),
                           ({'supply_ready':False},'raw_no_verified_processing_capacity'),({'strips':1},'raw_preserve_final_test_strip')]:
            self.assertEqual(policy.raw_screen(**(b|mod)),reason)

    def test_overpriced_supplier_uses_no_strip_and_no_buy(self):
        c=RawCounter(99)
        with patch('keeper_route.reusable_raw',side_effect=lambda *_:c.sample):
            self.assertFalse(c.buy_field_water('supplier'))
        self.assertEqual((c.scans,c.wallet,c.side,c.sent),(0,300,'front',['trade.stage','trade.stage']))
        self.assertEqual(c.analyzed[-1][1],'raw_quote_above_budget')

    def test_changed_supplier_quote_does_not_buy_after_sampling(self):
        c=RawCounter(8,restores=99)
        with patch('keeper_route.reusable_raw',side_effect=lambda *_:c.sample):
            self.assertFalse(c.buy_field_water('supplier'))
        self.assertEqual((c.scans,c.wallet,c.side),(1,300,'front'))
        self.assertNotIn('trade.buy',c.sent)

    def test_supplier_quote_before_sample_and_same_bottle_loaded_one_time(self):
        c=RawCounter(9)
        with patch('keeper_route.reusable_raw',side_effect=lambda *_:c.sample):
            self.assertTrue(c.buy_field_water('supplier'))
            self.assertEqual((c.scans,c.wallet,c.sent[-1]),(1,291,'trade.buy'))
            lot=c.raw_purchases[0]
            b=NightBench(); b.raw_purchases=[lot]
            b.assets['lot']=c.visible('lot'); b.liquid['lot']=[750,750,'铁锈水']
            b.queue_field_overnight(8)
            self.assertEqual(b.overnight['before']['purchase_price'],9)
            self.assertEqual(b.overnight['item_id'],'lot')
            self.assertEqual(b.liquid['raw'][0],6000)
            self.assertEqual(b.raw_purchases,[])
            b.energy=21; b.collect_field_overnight(9)
            self.assertEqual(b.pending[0]['raw']['purchase_price'],9)
            self.assertEqual(b.pending[0]['final_id'],'lot')
            econ=policy.sale_economics(policy.DEFAULT,b.pending[0],5,57,unreserved_cash=90)
            self.assertTrue(econ['allowed'])
            self.assertEqual(econ['direct_cost_inputs']['test_estimate'],8)

    def test_supplier_same_lot_does_not_scan_and_unknown_receipt_not_retried(self):
        c=RawCounter(9,measured={'grade':'铁锈水','purity':'91.75','strip_id':'old','scan_sequence':1},unknown=True)
        with patch('keeper_route.reusable_raw',side_effect=lambda *_:c.sample):
            with self.assertRaisesRegex(Review,'unknown_original_receipt'):
                c.buy_field_water('supplier')
        self.assertEqual(c.scans,0); self.assertEqual(c.sent.count('trade.buy'),1)
        self.assertEqual(c.raw_purchases,[])
