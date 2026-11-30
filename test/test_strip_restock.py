"""Recorded front-counter replay and synthetic native actions are kept separate."""
import copy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integrations'/'dsh'/'legacy'/'bridge'))
from keeper_route import KIT, STRIP, ShopkeeperShift
import operating_policy as economy
from pawnshop_mcp.shift import Review

FIXTURE=json.loads((Path(__file__).parent/'fixtures'/'live-054-d7-supply.json').read_text(encoding='utf-8'))['data']


def piece(item,label,count=1):
    return {'item_id':item,'label':label,'count':count}


def area(ident, items, owner=None):
    return {'container_id':ident,'owner_item_ids':[owner] if owner else [],'items':items,
            'members':[i['item_id'] for i in items],'content_complete':True}


class Inventory(ShopkeeperShift):
    def __init__(self):
        self.plan={'program':'water'}
        self._label_retest_stock=None
        self.used_strips={'used'}
        self.audit=Mock()
        self.areas=[area('stock',[piece('empty',KIT),piece('refill',KIT),piece('loose',STRIP)]),
                    area('box-empty',[piece('used',STRIP)],'empty'),
                    area('box-refill',[piece('legitimate',STRIP)],'refill'),
                    area('front',[piece('seller',KIT)]),area('elsewhere',[piece('foreign-strip',STRIP)],'seller')]
        self.opened=None
        self.sent=[]
        self.native_open=False

    def trade(self):return {'containers':{'stock':'stock'}}
    def use_box(self,box,opened):
        self.sent.append(('open' if opened else 'close',box['item_id']))
        self.opened=box['item_id'] if opened else None
    def visible(self,ident):
        return next((i for i in self.state('items')['data'] if i['item_id']==ident),None)
    def state(self,name):
        open_area=[a for a in self.areas if a['owner_item_ids']==[self.opened]]
        def window(a):return 'w-'+a['container_id']
        if name=='windows':
            return {'data':{'entries':[{'id':window(a),'container_ids':[a['container_id']],
                                       'owner_item_ids':a['owner_item_ids'],'open':True} for a in open_area]}}
        if name=='containers':return {'data':open_area}
        return {'data':[i|{'container_id':a['container_id'],'window_id':window(a)} for a in self.areas
                        if not a['owner_item_ids'] or a in open_area for i in a['items']]}
    def read(self,op,args=None):
        if op=='storage.layout':
            return {'source':'live_owned_storage_graph_native_shapes_forward_transform','containers':self.areas}
        assert op=='tools.read'
        return {'available':self.native_open,'kind':'water_strip','sample_mode':'single_use_strip_snapshot',
                'scan_sequence':7,'tested':'基础水','labelled':'基础水','purity_display':'98.5%',**args}
    def apply(self,strip,item,proof):
        self.sent.append(('use',strip,item))
        self.native_open=True
        assert proof()
    def change(self,op,args,proof=None):
        assert op=='tools.close'
        self.native_open=False
        assert proof()


class Supply(ShopkeeperShift):
    def __init__(self, count):
        self.surface=copy.deepcopy(FIXTURE)
        self.customer=self.surface['customer_id'];self.stock=self.surface['containers']['stock']
        self.plan={'program':'water','equipment_cap':288}; self.equipment=None;self.policy=economy.DEFAULT
        self.ids=sorted(g['item_id'] for g in self.surface['goods'] if g['label']==KIT)
        self.quotes=dict.fromkeys(self.ids,6)
        self.strip_count=count; self.strip_kit_buys=[];self.sent=[];self.owned={};self.refused=set();self.day=7
        self.kit_history=[];self.strip_use_history=[];self.used_strips=set();self.ledger_cash=None;self.unknown=False;self.shift_identity=False;self.bad_quote=False
        self.buy_field_staple=Mock(return_value=False);self.customer_plan=Mock();self.audit=Mock()

    def rent(self):return 200
    def purchase_surface(self,customer):return self.trade()
    def owned_machines(self,stock):return []
    def field_scanner(self,stock):return None
    def field_strip_inventory(self,stock):return None,self.strip_count
    def trade(self):
        result=copy.deepcopy(self.surface)
        if self.shift_identity:result['customer_id']='different-guest'
        result['primary']={'available':True,'label':'购买1件物品'}
        return result
    def read(self,op,args=None):
        assert op=='shop.ledger'
        return {'actual_cash':self.surface['cash'] if self.ledger_cash is None else self.ledger_cash}
    def wait(self,f,reason):
        value=f()
        if not value:raise Review(reason)
        return value
    def panel(self,customer,opened):
        self.surface['readiness']['negotiation_open']=opened
        return self.trade()
    def visible(self,ident):return self.owned.get(ident)
    def selected_move(self,owned,stock):owned['container_id']=stock
    def field_kit_inventory(self,stock):
        return [(k,5) for k in self.owned.values() if k['container_id']==stock]
    def change(self,op,args,proof=None):
        self.sent.append((op,args))
        ident=args['item_id']
        g=next(g for g in self.surface['goods'] if g['item_id']==ident)
        if op=='trade.stage':
            assert args['item_token']==g['item_token']
            source=self.surface['containers'][g['side']]
            g['side']=args.get('side','back');g['offer']=self.quotes[ident]
            g['item_token']+='-fresh'
            g['refusal']='拒绝' if ident in self.refused else None
            if self.bad_quote:self.surface['cash']-=1
            return {'verified':True,'item_id':ident,'result_item_id':ident,'moved':1,
                    'source_container_id':source,'destination_container_id':self.surface['containers'][g['side']],
                    'source_after':{},'destination_after':{ident:1}}
        if self.unknown:raise Review('native_result_unknown')
        p=args['expected_price']; before=self.surface['cash'];self.surface['cash']-=p
        self.owned[ident]=piece(ident,KIT)|{'container_id':self.surface['containers']['back']}
        self.surface['goods'].remove(g)
        return {'verified':True,'status':'completed','mode':'buy','customer_id':self.customer,'day':self.day,
                'price':p,'cash_before':before,'cash_after':before-p,'goods':[piece(ident,KIT)]}


class StripRestockTests(unittest.TestCase):
    def test_closed_layout_counts_only_owned_box_members_and_selects_nonempty(self):
        inv=Inventory()
        box,count=inv.field_strip_inventory('stock')
        self.assertEqual((box['item_id'],count),('refill',1))
        self.assertEqual(inv.sent,[])

    def test_layout_fallback_opens_only_the_owned_box_with_missing_child_projection(self):
        inv=Inventory(); read=inv.read
        def fail_closed_projection(op,args=None):
            view=read(op,args)
            if op=='storage.layout':
                view['containers']=[a for a in view['containers'] if a['container_id']!='box-refill']
            return view
        inv.read=fail_closed_projection
        box,n=inv.field_strip_inventory('stock')
        self.assertEqual((box['item_id'],n),('refill',1))
        self.assertEqual(inv.sent,[('open','refill'),('close','refill')])

    def test_scan_and_label_retest_never_use_other_box_or_loose_strip(self):
        inv=Inventory(); inv._label_retest_stock='stock'
        with patch('keeper_route.time.sleep'):
            self.assertEqual(inv.scan('water',{'item_id':'empty','container_id':'stock'})['strip_id'],'legitimate')
        self.assertEqual(inv.sent,[('open','refill'),('use','legitimate','water'),('close','refill')])
        self.assertEqual(inv.field_strip_inventory('stock'),(None,0))
        inv._label_retest_stock=None
        with self.assertRaisesRegex(Review,'not_in_player_stock'):
            inv.scan('water',{'item_id':'seller','container_id':'front'})
        self.assertEqual(len(inv.sent),3)

    def test_incomplete_exposed_members_never_dispatch_a_strip_use(self):
        inv=Inventory(); box,_=inv.field_strip_inventory('stock')
        inv.areas[2]['members'].append('missing')
        with self.assertRaisesRegex(Review,'contents_unverified'):inv.scan('water',box)
        self.assertEqual(inv.sent,[('open','refill')])

    def test_recorded_double_offer_existing_supply_or_untouchable_cash_no_staging(self):
        enough=Supply(4)
        self.assertFalse(enough.buy_staple(enough.customer,enough.trade()))
        self.assertEqual(enough.sent,[])
        self.assertEqual(enough.customer_plan.call_args.args[-1],'strip_supply_above_reorder_point')
        poor=Supply(1);poor.surface['cash']=533
        self.assertFalse(poor.buy_strip_kit(poor.customer,poor.trade()))
        self.assertEqual(poor.sent,[])
        self.assertEqual(poor.customer_plan.call_args.args[-1],'strip_kit_reserve_protected')

    def test_original_front_offer_is_replayed_with_synthetic_quotes_and_stock_receipt(self):
        c=Supply(3); first,second=c.ids;c.quotes[first]=33
        self.assertTrue(c.buy_staple(c.customer,c.trade()))
        self.assertEqual([(op,a['item_id'],a.get('side')) for op,a in c.sent],
                         [('trade.stage',first,None),('trade.stage',first,'front'),
                          ('trade.stage',second,None),('trade.buy',second,None)])
        row=c.strip_kit_buys[0]
        self.assertEqual((row['available_strips_before'],row['new_kit_strips'],row['receipt']['price']),(3,5,6))
        self.assertEqual(c.owned[second]['container_id'],c.stock)
        self.assertFalse(c.buy_strip_kit(c.customer,c.trade()))
        self.assertEqual(len(c.sent),4)

    def test_unknown_box_can_be_bought_at_31_but_poor_prior_result_reduces_stake(self):
        c=Supply(3); c.quotes=dict.fromkeys(c.ids,31)
        self.assertTrue(c.buy_strip_kit(c.customer,c.trade()))
        evidence=c.strip_kit_buys[0]['risk_budget']
        self.assertEqual(evidence['cap'],32)
        self.assertEqual(evidence['prior_opened_box_yields'],[])
        c=Supply(1); c.kit_history=[{'new_kit_strips':0}];c.quotes=dict.fromkeys(c.ids,31)
        self.assertFalse(c.buy_strip_kit(c.customer,c.trade()))
        self.assertFalse(any(op=='trade.buy' for op,_ in c.sent))

    def test_replay_native_quote_31_uses_budget_before_opening_box(self):
        # Captured native offer; transfer/settlement and later 5-strip yield are simulated.
        evidence=json.loads((Path(__file__).parent/'fixtures'/'live-381-sealed-kit-31.json').read_text(encoding='utf-8'))
        front,quote=evidence['views']
        c=Supply(evidence['verified_owned_strips_before_quote']); c.surface=copy.deepcopy(front)
        c.customer=front['customer_id'];c.stock=front['containers']['stock'];c.equipment={'verified':True}
        staged=next(g for g in quote['goods'] if g['side']=='back')
        ident=staged['item_id'];c.quotes={ident:31}
        c.surface['goods']=[g for g in c.surface['goods'] if g['label']!=KIT or g['item_id']==ident]
        c.goods_on_back=lambda customer,item:(quote,staged)
        self.assertTrue(c.buy_strip_kit(c.customer,c.trade()))
        row=c.strip_kit_buys[0]
        self.assertEqual((row['receipt']['price'],row['risk_budget']['cap']),(31,32))
        self.assertEqual(row['risk_budget']['prior_opened_box_yields'],[])

    def test_real_occluded_quote_is_rejected_for_price_and_same_lot_returned(self):
        quoted=json.loads((Path(__file__).parent/'fixtures'/'live-055-d7-strip-quote.json').read_text(encoding='utf-8'))['views']
        front,quote=quoted
        c=Supply(3);c.surface=copy.deepcopy(front);c.customer=front['customer_id'];c.stock=front['containers']['stock']
        staged=next(g for g in quote['goods'] if g['side']=='back')
        ident=staged['item_id']
        c.quotes={ident:staged['offer']}
        c.surface['goods']=[g for g in c.surface['goods'] if g['label']!=KIT or g['item_id']==ident]
        live_back=c.goods_on_back
        c.goods_on_back=lambda customer,item:(quote,staged) if c.surface['readiness']['negotiation_open'] else live_back(customer,item)
        self.assertFalse(quote['readiness']['counter_goods_complete'])
        self.assertFalse(c.buy_strip_kit(c.customer,c.trade()))
        self.assertEqual([(op,a['item_id'],a.get('side')) for op,a in c.sent],
                         [('trade.stage',ident,None),('trade.stage',ident,'front')])
        self.assertEqual(c.customer_plan.call_args.args[-1],'strip_kit_quote_above_cap')
        self.assertEqual(c.customer_plan.call_args.kwargs['offer'],41)

    def test_refusal_and_unknown_do_not_resubmit(self):
        c=Supply(1); first,second=c.ids;c.refused.add(first);c.unknown=True
        with self.assertRaisesRegex(Review,'native_result_unknown'):c.buy_strip_kit(c.customer,c.trade())
        self.assertEqual([a['item_id'] for op,a in c.sent if op=='trade.buy'],[second])
        self.assertEqual(c.strip_kit_buys,[])

    def test_identity_or_quote_context_changes_do_not_commit_or_restore_uncertain_lot(self):
        c=Supply(1); original=c.trade(); c.shift_identity=True
        self.assertFalse(c.buy_strip_kit(c.customer,original));self.assertEqual(c.sent,[])
        c.shift_identity=False;c.bad_quote=True
        with self.assertRaisesRegex(Review,'context_changed'):c.buy_strip_kit(c.customer,original)
        self.assertEqual([op for op,_ in c.sent],['trade.stage'])

    def test_equipment_purchase_refreshes_the_counter_and_keeps_supply_lane(self):
        c=Supply(1);c.surface['customer_name']='退休水商'
        c.surface['goods'].append(piece('machine','净水器')|{'owned':False,'side':'front'})
        def equipment(_customer,*,surface):
            c.surface['goods']=[g for g in surface['goods'] if g['item_id']!='machine']
            c.surface['cash']-=288;c.equipment={'price':288}
            return True
        c.offer_equipment=equipment
        self.assertTrue(c.buy_staple(c.customer,c.trade()))
        self.assertEqual(c.strip_kit_buys[0]['receipt']['cash_before'],FIXTURE['cash']-288)
