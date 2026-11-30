from pathlib import Path
import json
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integrations'/'dsh'/'legacy'/'bridge'))
from late_water_commerce import LateWaterCommerce, JACKSON, scanner_budget, power_investment, cell_offer_cap, power_retry_candidate, power_retry_ready
from operating_policy import DEFAULT
from keeper_route import ShopkeeperShift
from pawnshop_mcp.shift import Review


class NightBench(LateWaterCommerce):
    def __init__(self, *, jackson_open=True, amount=44, scanner=True, warning=False):
        self.scope={'session_id':'s'}; self.plan={'program':'water','day_limit':14,'equipment_cap':288}; self.policy=DEFAULT
        self.strip_use_history=[1,1,1,1,1];self.used_strips={'s'}; self.special_trades=[]
        self.afterhours_result=None;self.upgrade=[];self.journey_days=[];self.events=[];self.ops=[];self.available=jackson_open;self.bags=False
        self.map=False;self.selected=False;self.outside=False;self.left=1;self.amount=amount;self.offered=scanner
        self.warning=warning;self.pending_warning=False; self.arranged='front'; self.negotiating=False
        self.stock='stock';self.cash=555; self.owner=False;self.arrival='back'
    def trade(self):
        goods=[]
        if self.outside and self.offered:
            goods=[{'side':self.arranged,'item_id':'scanner','item_token':'observed','offer':self.amount,
                    'label':'水质扫描仪','owned':self.owner,'count':1}]
        if not self.outside and self.owner and self.arrival=='back':
            goods=[{'side':'back','item_id':'scanner','label':'水质扫描仪','owned':True,'count':1}]
        return {'store_state':0,'customer_id':'doctor' if self.outside else None,'cash':self.cash,'goods':goods,
                'containers':{'stock':self.stock,'front':'front','back':'back'},'primary':{'available':True,'label':'购买'},
                'readiness':{'counter_goods_complete':True,'can_arrange':True,'negotiation_open':self.negotiating}}
    def power_projection(self, day, stock, cash, *, travel):return None
    def rent(self):return 200
    def field_scanner(self,stock):return {'item_id':'scanner'} if self.owner else None
    def field_strip_inventory(self,stock):return None,2
    def stage(self, kind, **v):self.events.append((kind,v))
    def afterhours(self):
        return {'outside':self.outside,'location_id':JACKSON if self.outside else None,'in_transit':False,
                'visits_left_tonight':self.left,'map_open':self.map,
                'bag_choices':[{'item_id':'no_bag','can_choose':True,'label':'不带背包'}] if self.bags else [],
                'return_confirmation':{'pending':self.pending_warning,'confirmation_id':'one-use',
                                       'ground_signature':'scanner:1' if self.owner else 'other:1',
                                       'text':'杰克逊博士会派助手来回收你丢在地上的所有物品。确定要离开吗？',
                                       'confirm_label':'离开'},
                'ground':{'items':[{'item_id':'scanner' if self.owner else 'other','count':1}]},
                'locations':[{'location_id':JACKSON,'available':self.available,'selected':self.selected}] if self.map else []}
    def wait(self, f, reason, seconds=12):
        r=f()
        if not r:raise Review(reason)
        return r
    def dispatch_night(self,op,args,proof=None,**kwargs):
        self.ops.append((op,args))
        r={'verified':True}
        if op=='afterhours.open':self.bags=True
        if op=='afterhours.choose_bag':self.bags=False;self.map=True
        if op=='afterhours.close_map':self.map=False
        if op=='afterhours.select':self.selected=True;r['quote_id']='map-quote'
        if op=='afterhours.travel':
            assert args['quote_id']=='map-quote';self.outside=True;self.map=False
            r|={'location_id':JACKSON,'visits_left_tonight':1}
        if op=='afterhours.return':
            if self.warning:
                self.pending_warning=True;r={'return_confirmation':self.afterhours()['return_confirmation']}
            else:
                self.outside=False;self.left=0;r|={'returned_from':JACKSON,'visits_left_tonight':0}
        if op=='afterhours.confirm_return':
            assert args['confirmation_id']=='one-use';self.pending_warning=False
            if args['accept']:
                assert self.owner
                self.outside=False;self.left=0;r|={'returned_from':JACKSON,'visits_left_tonight':0}
        if proof:self.wait(proof,op)
        return r
    def read(self,op,args=None):
        assert op=='storage.layout'
        return {'source':'live_owned_storage_graph_native_shapes_forward_transform',
                'containers':[{'container_id':self.arrival,'content_complete':True,'items':[{'item_id':'scanner','count':1,'label':'水质扫描仪'}]}]}
    def visible(self,item):return {'item_id':item,'container_id':self.arrival}
    def preview(self,item,stock):return item['item_id']=='scanner' and stock=='stock'
    def selected_move(self,item,stock):
        assert item['container_id']=='back' and stock=='stock';self.arrival='stock'
        self.ops.append(('items.move',{'item_id':item['item_id']}))
    def move_strip_kit_on_counter(self,customer,good,*,source,destination,front=False):
        assert customer=='doctor' and good['item_id']=='scanner' and self.arranged==source;self.arranged=destination
    def panel(self,customer,opened):self.negotiating=opened;return self.trade()
    def goods_on_back(self,customer,ident):
        t=self.trade();return t,next(g for g in t['goods'] if g['side']=='back')
    def change(self,op,args):
        self.ops.append((op,args));assert op=='trade.buy' and not self.owner
        self.owner=True;before=self.cash;self.cash-=self.amount
        return {'status':'completed','mode':'buy','verified':True,'customer_id':'doctor','day':7,'cash_before':before,'cash_after':self.cash,
                'goods':[{'item_id':'scanner','label':'水质扫描仪','count':1}], 'price':self.amount}


class FountainBench(LateWaterCommerce):
    def __init__(self, *, balance=63, dripped=50):
        self.plan={'program':'water','day_limit':14};self.machine_id='f';self.cash=300;self.balance=balance;self.dripped=dripped
        self.vending_job={'machine_id':'f','loaded_day':9,'role':'hq_water','item_id':'water','slot_id':'hq',
                         'amount_ml':750,'cash_stored_before':0,'batch':{'final_id':'water','product':{}}}
        self.vending_events=[];self.pending=[];self.ops=[];self.ledger_rows=[]
    def fountain(self):return {'item_id':'f','cash_stored':self.balance}
    def trade(self):return {'containers':{'stock':'stock'}}
    def slot(self,m,role):return {'members':['water']}
    def visible(self,i):return {'item_id':i,'container_id':'hq'}
    def preview(self,item,stock):return True
    def info(self,i):return f'{self.dripped} mL / 750 mL'
    def read(self,operation,args=None):
        assert operation=='shop.ledger';return {'actual_cash':self.cash,'vending_collections':self.ledger_rows}
    def managed_fountain_window(self,i,operation):return operation()
    def stage(self,kind,**kw):pass
    def field_issue(self,code,**kw):self.ops.append((code,kw['amount_ml']))
    def selected_move(self,item,stock):self.ops.append(('move',stock))
    def change(self,op,args):
        assert op=='vending.collect' and self.balance>0
        n=self.balance;old=self.cash;self.cash+=n;self.balance=0
        self.ledger_rows.append({'item_id':'f','collected':n,'day':10})
        self.ops.append(('collect',n))
        return {'item_id':'f','collected':n,'cash_before':old,'cash_after':self.cash,'cash_stored_after':0}


class FountainLoadBench(ShopkeeperShift):
    def __init__(self, *, power=True, premium_count=2):
        self.plan={'program':'water','day_limit':14};self.vending_job=None;self.power=power;self.moves=[];self.logs=[]
        self.pending=[{'amount_ml':750,'final_id':'base','product':{'grade':'基础水'}}]+[
                        {'amount_ml':750,'final_id':f'fine-{i}','product':{'grade':'优质水'}}
                        for i in range(premium_count)]
        self.slots={k:[] for k in ('base_water','hq_water','pure_water')}
    def stage(self,event,**meta):self.logs.append((event,meta))
    def trade(self):return {'containers':{'stock':'stock'}}
    def fountain(self):return self.fountain_info('f')
    def fountain_info(self,ident):
        return {'item_id':ident,'cash_stored':0,'condition_checks':[{'check':'native_can_supply_whole_cycle','value':self.power}],
                'containers':[{'role':k,'container_id':k,'members':v,'content_complete':True} for k,v in self.slots.items()]}
    def visible(self,ident):return {'item_id':ident,'container_id':'stock'}
    def info(self,ident):return '750 ml / 750 ml\n[标签] '+('基础水' if ident=='base' else '优质水')
    def read(self,op,args):assert op=='items.detail';return {'item_id':args['item_id']}
    def managed_fountain_window(self,ident,callback):callback()
    def preview(self,item,slot):return True
    def selected_move(self,item,slot):
        self.slots[slot].append(item['item_id']);self.moves.append((item['item_id'],slot))


class LaterTests(unittest.TestCase):
    def test_budget_not_a_hard_coded_doctor_price(self):
        self.assertEqual(scanner_budget(DEFAULT,cash=450,reserve=245,equipment_cap=288,strips_used=[1]*4,strips_left=2,near_term=7),132)
        self.assertEqual(scanner_budget(DEFAULT,cash=250,reserve=245,equipment_cap=288,strips_used=[1]*4,strips_left=2,near_term=7),5)
        self.assertEqual(scanner_budget(DEFAULT,cash=450,reserve=245,equipment_cap=288,strips_used=[1]*4,strips_left=2,near_term=1),0)
    def test_restock_that_covers_remaining_week_removes_trip_incentive(self):
        self.assertEqual(scanner_budget(DEFAULT,cash=372,reserve=254,equipment_cap=288,
                         strips_used=[1]*7,strips_left=13,near_term=7),0)

    def test_production_is_queued_before_optional_departure(self):
        s=ShopkeeperShift.__new__(ShopkeeperShift);s.plan={'program':'water','day_limit':14};s.overnight=None
        actions=[]
        s.queue_field_overnight=lambda d:actions.append(('produce',d))
        s.load_fountain_night=lambda d:actions.append(('load',d))
        s.visit_jackson=lambda d:actions.append(('depart',d))
        s.plan_final_actions(7)
        self.assertEqual(actions,[('produce',7),('load',7),('depart',7)])

    def test_day_seven_combined_buys_protect_next_rent_and_night_fees(self):
        b=LateWaterCommerce();b.plan={'program':'water','day_limit':14};b.day=7;b.rent=Mock(return_value=200)
        b.read=Mock(return_value={'available':True,'transactions':[]})
        reserve=b.purchase_reserve(45)
        self.assertEqual(reserve,430)
        # 389: equipment at 165 is affordable; the 31 kit afterward is not.
        self.assertLessEqual(165,603-reserve)
        self.assertLess(603-165-reserve,31)
        # A richer day 7 can complete both trades rather than blanket refusing.
        self.assertGreaterEqual(665-165-reserve,31)
        b.rent.return_value=209
        b.read.return_value['transactions']=[{'mode':'rent_payment','day':7,'verified':True,'price':200}]
        self.assertEqual(b.purchase_reserve(45),254)
        b.read.return_value['transactions'][0]['verified']=False
        with self.assertRaisesRegex(Review,'unverified_rent_payment'):b.purchase_reserve(45)

    def test_terminal_day_does_not_start_inventory_or_travel(self):
        s=object.__new__(ShopkeeperShift);s.plan={'program':'water','day_limit':14};s.overnight=None
        s.stage=Mock();s.queue_field_overnight=Mock();s.load_fountain_night=Mock();s.visit_jackson=Mock()
        s.plan_final_actions(14)
        s.stage.assert_called_once_with('production_not_started_outside_authorized_sales_horizon',day=14)
        for fn in (s.queue_field_overnight,s.load_fountain_night,s.visit_jackson):fn.assert_not_called()

    def test_cap_includes_unsold_cycles_and_prorates_low_capacity(self):
        args=dict(day=7,last_day=14,current_kj=9,starts_after=1,cash=435,reserve=254,equipment_cap=288,trip_cost=8)
        history=[{'day':d,'contribution':v} for d,v in enumerate((82,41,41,54),3)]
        ready=power_investment(history,**args)
        self.assertEqual((ready['runway_nights'],ready['useful_nights'],ready['cap']),(2,5,181))
        self.assertEqual(cell_offer_cap(ready,8),78)
        self.assertEqual(cell_offer_cap(ready,100),181)
        tired=power_investment([*history[:3],{'day':6,'contribution':0}],**args)
        self.assertLess(tired['cap'],ready['cap'])
        self.assertEqual(power_investment(history[:2],**args)['cap'],0)

    def test_power_lookahead_uses_only_bound_plain_unmodified_tooltip(self):
        s=LateWaterCommerce();s.owned_charged_cells=Mock(return_value=[])
        s.owned_machines=Mock(return_value=[{'item_id':'purifier'}])
        power={'role':'power','content_complete':True,'members':['cell']}
        modules={'role':'modules','content_complete':True,'members':[]}
        source={'item_id':'cell','source':'ordinary_native_tooltip','energy_kj':9,'capacity_kj':100}
        s.machine=Mock(return_value={'containers':[power,modules],'power_source':source})
        self.assertEqual(s.purifier_runway(7,'stock'),9)
        source['item_id']='different';self.assertIsNone(s.purifier_runway(7,'stock'))
        source['item_id']='cell';modules['members']=['module'];self.assertIsNone(s.purifier_runway(7,'stock'))
        modules['members']=[];power['members']=[];self.assertEqual(s.purifier_runway(7,'stock'),0)
        s.owned_charged_cells.return_value=[(100,'spare')];self.assertIsNone(s.purifier_runway(7,'stock'))

    def test_second_rent_cannot_finish_with_first_rent_or_wrong_wallet_delta(self):
        s=object.__new__(ShopkeeperShift);s.plan={'program':'water','day_limit':14}
        s.plan_final_actions=Mock()
        second={'mode':'rent_payment','day':14,'verified':True,'price':209,'cash_before':444,'cash_after':235}
        for rows in ([],[second|{'day':7}],[second|{'cash_after':236}],[second,second]):
            with self.subTest(rows=rows):
                s.read=Mock(return_value={'transactions':rows})
                with self.assertRaisesRegex(Review,'scheduled_rental_cycle_missing'):s.finish(14)
                s.plan_final_actions.assert_not_called()

    def test_terminal_lease_reserve_applies_only_in_scoped_close(self):
        s=ShopkeeperShift.__new__(ShopkeeperShift)
        s.read=Mock(return_value={'obligations':{'rent':{'active':True,'current_total':209},'property':{'owned':False}}})
        from unittest.mock import patch
        with patch('pawnshop_mcp.shift.Shift.rent',return_value=209):
            self.assertEqual(s.rent(),209)
            s._final_paid_close=True
            self.assertEqual(s.rent(),45)
            s._final_paid_close=False
            self.assertEqual(s.rent(),209)

    def test_buy_only_real_quote_then_natively_deliver_to_stock(self):
        b=NightBench();b.visit_jackson(7)
        self.assertTrue(b.owner);self.assertEqual(b.cash,511);self.assertEqual(b.left,0)
        self.assertEqual(b.afterhours_result['purchase']['price'],44)
        self.assertEqual([op for op,_ in b.ops].count('trade.buy'),1)
        self.assertEqual(b.events[-1][0],'jackson_scanner_delivered')
    def test_daytime_power_purchase_defers_optional_scanner_trip(self):
        b=NightBench();b.upgrade=[{'event':'daytime_cell_stock_verified','day':7}]
        b.visit_jackson(7)
        self.assertEqual(b.ops,[]);self.assertEqual(b.left,1)
        self.assertEqual(b.events[-1][1]['reason'],'power_already_purchased_keep_tomorrow_guest')

    def test_native_same_vendor_can_receive_second_request_with_fresh_wallet(self):
        s=object.__new__(ShopkeeperShift);s.plan={'program':'water'};s.day=7
        vendor={'customer_id':'s','customer_name':'供货商','cash':625,'dialogue_active':False,
                'readiness':{'negotiation_open':False,'counter_goods_complete':True,'can_arrange':True},
                'goods':[{'item_id':'power','label':'能量电池','owned':False,'side':'front','count':1},
                         {'item_id':'kit','label':'水质检测试剂盒','owned':False,'side':'front','count':1}]}
        fresh=vendor|{'cash':460,'goods':vendor['goods'][1:]}
        s.purchase_surface=Mock(return_value=vendor);s.buy_daytime_cell=Mock(return_value=True)
        s.trade=Mock(return_value=fresh);s.buy_strip_kit=Mock(return_value=True)
        self.assertTrue(s.buy_staple('s',vendor));s.buy_daytime_cell.assert_called_once_with(7,vendor)
        s.buy_strip_kit.assert_called_once_with('s',fresh)
        s.buy_strip_kit.reset_mock();s.trade.return_value=fresh|{'customer_id':'new'}
        self.assertTrue(s.buy_staple('s',vendor));s.buy_strip_kit.assert_not_called()

    def test_close_map_or_return_without_spending_when_unavailable_or_overpriced(self):
        b=NightBench(jackson_open=False);b.visit_jackson(7)
        self.assertEqual(b.left,1);self.assertFalse(b.owner);self.assertEqual(b.ops[-1][0],'afterhours.close_map')
        b=NightBench(amount=230);b.visit_jackson(7)
        self.assertEqual((b.cash,b.left,b.arranged),(555,0,'front'));self.assertIsNone(b.afterhours_result['purchase'])
    def test_unsuccessful_trip_does_not_waste_the_next_guest_again(self):
        b=NightBench(amount=230);b.visit_jackson(7)
        initial=len(b.ops);b.left=1;b.visit_jackson(10)
        self.assertEqual(len(b.ops),initial)
        self.assertEqual(b.events[-1][1]['reason'],'avoid_repeating_recent_trip_and_losing_another_guest')

    def test_one_recovery_visit_after_392_quote_gap_closes(self):
        last={'day':7,'price':116,'cap':114}
        self.assertFalse(power_retry_candidate(8,[7],last,last_day=14))
        self.assertFalse(power_retry_candidate(10,[7,9],last,last_day=14))
        self.assertFalse(power_retry_candidate(9,[7],last,last_day=11))
        self.assertTrue(power_retry_candidate(9,[7],last,last_day=14))
        self.assertFalse(power_retry_ready({'runway_nights':1,'cap':132},last))
        self.assertFalse(power_retry_ready({'runway_nights':0,'cap':115},last))
        self.assertTrue(power_retry_ready({'runway_nights':0,'cap':132},last))

    def test_native_jackson_delivery_warning_can_accept_only_paid_single_parcel(self):
        b=NightBench(warning=True);b.visit_jackson(7)
        self.assertFalse(b.outside)
        self.assertIn(('afterhours.confirm_return',{'accept':True,'confirmation_id':'one-use'}),b.ops)
        self.assertEqual(b.ops[-1],('items.move',{'item_id':'scanner'}))
        self.assertEqual(b.events[-1][0],'jackson_scanner_delivered')
    def test_unknown_return_warning_never_accepts_abandonment(self):
        b=NightBench(warning=True,scanner=False)
        with self.assertRaisesRegex(Review,'no_goods_abandoned'):b.visit_jackson(7)
        self.assertTrue(b.outside);self.assertEqual(b.left,1)
        self.assertEqual(b.ops[-1],('afterhours.confirm_return',{'accept':False,'confirmation_id':'one-use'}))
    def test_only_independently_powered_matching_slot_gets_surplus_lot(self):
        with patch('late_water_commerce.field.carryover_matches',return_value=True):
            b=FountainLoadBench();b.load_fountain_night(10)
            self.assertEqual(b.moves,[('base','base_water')])
            self.assertEqual(b.vending_job['amount_ml'],750)
            self.assertEqual(sum(x['amount_ml'] for x in b.pending),1500)
            for cross in (FountainLoadBench(power=False),FountainLoadBench(premium_count=1)):
                cross.load_fountain_night(10);self.assertFalse(cross.moves)
        with patch('late_water_commerce.field.carryover_matches',return_value=False):
            b=FountainLoadBench();b.load_fountain_night(10)
            self.assertFalse(b.moves)

    def test_original_fountain_schema_read_only(self):
        row=json.loads((Path(__file__).parent/'fixtures'/'api-native-fountain-balance.json').read_text(encoding='utf-8'))['data']
        b=LateWaterCommerce()
        b.read=Mock(side_effect=[{'vending_uncollected':[{'machine_kind':'vending_fountain','item_id':row['item_id']}],
                                  'vending_collections':[]},row])
        match=b.fountain()
        self.assertEqual(match['cash_stored'],61)
        self.assertTrue(next(s for s in match['containers'] if s['role']=='hq_water')['members'])
        b.read.assert_called_with('vending.inspect',{'item_id':row['item_id']})

    def test_vending_earns_to_machine_first_then_single_verified_collection(self):
        b=FountainBench();b.settle_fountain_morning(10);b.settle_fountain_morning(10)
        self.assertEqual(b.cash,363);self.assertIsNone(b.vending_job)
        self.assertEqual(b.ops,[('move','stock'),('vending_residue_held_for_retest',50),('collect',63)])
        self.assertEqual(b.vending_events[0]['sold_ml'],700)
    def test_vending_receipt_without_sales_or_external_cash_conflict_not_spent(self):
        b=FountainBench(balance=63,dripped=750)
        with self.assertRaisesRegex(Review,'disagree'):b.settle_fountain_morning(10)
        self.assertEqual(b.ops,[])
    def test_same_request_identity_and_unknown_outcome_is_never_replayed(self):
        b=LateWaterCommerce();b.scope={'session_id':'s'};b.guard=Mock();b.audit=Mock();b.stage=Mock()
        def call(op,args,*,request_id,timeout):
            assert timeout==30
            return {'request_id':request_id,'session_id':'s','operation':op,'request':{'args':args},
                    'status':'outcome_unknown','data':{'error':'native_afterhours_door_unavailable'}}
        b.b=Mock();b.b.call.side_effect=call
        with self.assertRaisesRegex(Review,'outcome_unknown'):
            b.dispatch_night('afterhours.open',{},harmless_errors=('native_afterhours_door_unavailable',))
        self.assertEqual(b.b.call.call_count,1);b.stage.assert_not_called()


if __name__=='__main__':
    unittest.main()
