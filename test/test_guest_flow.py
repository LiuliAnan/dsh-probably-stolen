from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integrations'/'dsh'/'legacy'/'bridge'))
from guest_flow import GuestFlow, WATCH_SECONDS, untouched_water_network
from keeper_route import ShopkeeperShift
from late_water_commerce import POWER_CELLS, power_investment
from shopkeeper import watch_state
from pawnshop_mcp.shift import Review
from test_late_water_commerce import NightBench

WILD=json.loads((Path(__file__).parent/'fixtures/live-073-d10-wild.json').read_text(encoding='utf-8'))


class NetworkBase:
    def may_finish_dialogue_visit(self,t):return False


class WildBench(GuestFlow,NetworkBase):
    def __init__(self,pace='fast'):
        self.panel_data=deepcopy(WILD['network']);self.trade_data=deepcopy(WILD['trade'])
        self.audit=Mock();self.plan={'pace':pace};self.day=10;self.events=[];self.dispatches=[];self.guard=Mock()
    def trade(self):return deepcopy(self.trade_data)
    def read(self,op,args=None):
        assert op=='network.inspect'
        return deepcopy(self.panel_data)
    def customer_plan(self,trade,action,reason,**kwargs):self.events.append((action,reason))
    def change(self,op,args,proof=None):
        self.dispatches.append((op,args))
        self.panel_data={'available':False,'reason':'open_native_network_UI'}
        assert proof()
        return {'closed':True,'quote_cancelled':True}
    def stage(self,event,**kw):self.events.append((event,kw))
    def assess(self, **kwargs):
        return self.service_customer_interlude(self.trade(),purchases=False,has_advance=False,choices=(),**kwargs)
    def guest(self,t):return {'dialogue':t['observed_customer_speech'],'decisions':[]}


class CellNight(NightBench):
    def __init__(self, energy=100, amount=24):
        super().__init__(amount=amount,warning=True)
        self.energy=energy;self.overnight=None;self.field_issues=[{'reason':'power_or_machine_unavailable','power_cell_absent_or_depleted':True}]
    def trade(self):
        t=super().trade()
        for row in t['goods']:row['label']=POWER_CELLS[0]
        return t
    def read(self,op,args=None):
        if op=='power.inspect':
            assert args.get('item_token')==('observed' if self.outside else None),args
            return {'item_id':args['item_id'],'source':'ordinary_native_tooltip','energy_kj':self.energy,'capacity_kj':100}
        layout=super().read(op,args)
        layout['containers'][0]['items'][0]['label']=POWER_CELLS[0]
        return layout
    def change(self,op,args):
        r=super().change(op,args)
        r['day']=9;r['goods'][0]['label']=POWER_CELLS[0]
        return r
    def owned_charged_cells(self,stock):return []
    def power_projection(self, day, stock, cash, *, travel):
        return power_investment([{'day':i,'contribution':12} for i in range(4,9)],day=day,last_day=14,
                                current_kj=1,starts_after=0,cash=cash,reserve=245,equipment_cap=288,trip_cost=8)
    def queue_field_overnight(self,day):self.overnight={'day':day}
    def field_scanner(self,stock):return {'item_id':'existing-owned-scanner'}


class Tests(unittest.TestCase):
    def test_accepts_only_original_single_cooperation_choice(self):
        native=json.loads((Path(__file__).parent/'fixtures/live-074-d3-inspection.json').read_text(encoding='utf-8'))
        b=WildBench();b.day=3;b.trade_data=native['trade'];opt=native['choices'][0]
        b.read=Mock(return_value={'available':True,'actual_cash':617})
        def stable(predicate,reason):
            self.assertTrue(predicate(opt,[opt]))
            self.assertFalse(predicate(opt,[opt,{'id':'button:b','input':'click','label':'[另一种选择]'}]))
            return {'state_version':13},opt
        b.stable_choice=stable;b.state=Mock(return_value={'data':[]})
        b.click=lambda surf,action,proof:b.dispatches.append((action['label'],proof()))
        self.assertFalse(b.cooperate_inspection(b.trade()|{'customer_name':'其他来访者'},native['choices']))
        self.assertFalse(b.cooperate_inspection(b.trade(),[opt,opt]))
        self.assertTrue(b.cooperate_inspection(b.trade(),native['choices']))
        self.assertEqual(b.dispatches,[('[接受盘查。]',True)])
        self.assertEqual(b.events[-1][0],'native_inspection_consent_verified')

    def test_no_inspection_acceptance_if_wallet_changed(self):
        b=WildBench(); b.trade_data=json.loads((Path(__file__).parent/'fixtures/live-074-d3-inspection.json').read_text(encoding='utf-8'))['trade']
        b.read=Mock(return_value={'available':True,'actual_cash':616})
        with self.assertRaisesRegex(Review,'inspection_wallet_or_customer_unverified'):
            b.cooperate_inspection(b.trade(),[{'label':'[接受盘查。]'}])
        self.assertFalse(b.dispatches)

    def test_uses_exact_actual_wild_menu_no_purchase_then_allows_only_same_visit(self):
        b=WildBench()
        self.assertTrue(b.assess())
        self.assertEqual(b.dispatches,[('network.close',{})])
        self.assertEqual(b.events[-1],('wild_intro_network_closed_no_purchase',
                                        {'day':10,'customer_id':b.trade_data['customer_id'],'cash_before':521,'cash_after':521,'favor_seen':75}))
        self.assertTrue(b.may_finish_dialogue_visit(b.trade()))
        self.assertFalse(b.may_finish_dialogue_visit(b.trade()|{'customer_id':'different'}))
        self.assertFalse(b.assess())
        self.assertEqual(len(b.dispatches),1)

    def test_actual_delayed_native_wild_queue_waits_without_earlier_mutation(self):
        native=json.loads((Path(__file__).parent/'fixtures/live-077-d13-wild-delayed.json').read_text(encoding='utf-8'))
        b=WildBench();b.day=13;b.trade_data=native['pending'];b.panel_data=native['panel']
        with patch.object(b,'read',side_effect=AssertionError('do not inspect a not-yet-open panel')):
            self.assertFalse(b.assess())
            self.assertFalse(b.may_finish_dialogue_visit(b.trade()))
            self.assertFalse(b.dispatches)
        b.trade_data=native['ready']
        self.assertTrue(b.assess())
        self.assertEqual(b.dispatches,[('network.close',{})])
        self.assertTrue(b.may_finish_dialogue_visit(b.trade()))

    def test_actual_closed_network_lags_even_after_dialogue_pending_bit_clears(self):
        f=json.loads((Path(__file__).parent/'fixtures/live-0710-d10-wild-window-delayed.json').read_text(encoding='utf-8'))
        b=WildBench();b.day=10;b.trade_data=f['pre_window'];b.panel_data=f['panel_closed']
        self.assertFalse(b.trade_data['readiness']['dialogue_flow_pending'])
        for _ in range(3):
            self.assertFalse(b.assess())
            self.assertFalse(b.may_finish_dialogue_visit(b.trade()))
        self.assertFalse(b.dispatches)
        self.assertEqual([e[0] for e in b.events],['wild_intro_waiting_for_native_network_window'])
        b.trade_data=f['ready'];b.panel_data=f['panel_ready']
        self.assertTrue(b.assess());self.assertTrue(b.may_finish_dialogue_visit(b.trade()))
        self.assertEqual(b.dispatches,[('network.close',{})])

    def test_cannot_discard_selected_or_changed_network_view(self):
        for patch_data in ({'quote_id':'live-quote'}, {'cash':522}, {'selected':{'upgrade_id':'VENDING_FOUNTAIN'}},
                           {'upgrades':[]}, {'phone':{'open':True}}):
            with self.subTest(patch_data=patch_data):
                b=WildBench();b.panel_data.update(patch_data)
                self.assertFalse(untouched_water_network(b.panel_data,521))
                with self.assertRaisesRegex(Review,'wild_intro_network_unavailable'):b.assess()
                self.assertFalse(b.dispatches)
        b=WildBench();b.trade_data['customer_name']='非王尔德'
        self.assertFalse(b.assess());self.assertFalse(b.dispatches)

    def test_watch_records_event_without_dispatch_and_deduplicates_visit_phase(self):
        b=WildBench('watch')
        with patch('guest_flow.time.monotonic',side_effect=[0,1,WATCH_SECONDS+1]),patch('guest_flow.time.sleep') as sleep:
            self.assertTrue(b.assess());sleep.assert_called_once()
        self.assertEqual(b.dispatches,[])
        name,data=b.audit.log.call_args.args
        self.assertEqual(name,'keeper-watch');self.assertEqual((data['day'],data['phase'],data['name']),(10,'ready','乔·王尔德'))
        with patch('guest_flow.time.sleep') as sleep:
            self.assertFalse(b.watch_guest('ready',b.trade()));sleep.assert_not_called()
        self.assertTrue(b.assess())
        b=WildBench('watch');b.guard.side_effect=Review('operator_stopped_check_last_native_receipt')
        with self.assertRaisesRegex(Review,'operator_stopped'):b.assess()
        self.assertFalse(b.dispatches)

    def test_watch_state_filters_expired_wrong_day_or_partial_event(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'00002-keeper-watch.json').write_text('not yet complete',encoding='utf-8')
            (p/'00001-keeper-watch.json').write_text('{"day":10,"ends_at_ms":9999999999999}',encoding='utf-8')
            self.assertEqual(watch_state(p,10)['day'],10)
            self.assertIsNone(watch_state(p,9))
            with patch('shopkeeper.time.time',return_value=999999999999):self.assertIsNone(watch_state(p,10))

    def test_budget_protects_rent_and_only_recoverable_nights(self):
        history=[{'day':i,'contribution':50} for i in (5,6,7)]
        for kw,out in (({},192),({'cash':249},4),({'last_day':9},0),({'equipment_cap':0},0),({'current_kj':12},72)):
            p=power_investment(history,**({'day':9,'last_day':14,'starts_after':0,'current_kj':1,'cash':500,
                                          'reserve':245,'equipment_cap':288,'trip_cost':8}|kw))
            self.assertEqual(p['cap'],out)


    def test_night_cell_works_even_when_scanner_owned_and_declines_empty_or_expensive(self):
        for energy,amount,ok in ((100,24,True),(1,24,False),(None,24,False),(100,41,False)):
            with self.subTest(energy=energy,amount=amount):
                b=CellNight(energy,amount)
                b.warning=ok  # when no purchase, this fixture has no unrelated ground parcel
                b.visit_jackson(9)
                self.assertEqual(bool(b.afterhours_result['purchase']),ok)
                self.assertEqual(b.afterhours_result['purchase_target'],'cell')
                self.assertEqual(b.left,0)
                if ok:
                    self.assertEqual(b.cash,531);self.assertEqual(b.arrival,'stock')
                    self.assertEqual(b.events[-1][0],'jackson_cell_delivered')
                    self.assertEqual(b.events[-1][1]['energy_kj'],100)
                    self.assertEqual(b.overnight,{'day':9})

    def test_recovery_trip_uses_current_native_price_and_normal_install_plan(self):
        b=CellNight(energy=100,amount=24);b.journey_days=[7]
        b.last_declined_cell_quote={'day':7,'price':35,'cap':30}
        b.visit_jackson(9)
        self.assertIn('jackson_power_retry_budget_now_covers_previous_quote',[k for k,_ in b.events])
        self.assertEqual(b.afterhours_result['purchase']['price'],24)
        self.assertEqual(b.overnight,{'day':9});self.assertEqual(b.journey_days,[7,9])
        self.assertIsNone(b.last_declined_cell_quote)
        b.left=1;b.visit_jackson(10)
        self.assertEqual(b.events[-1][1]['reason'],'avoid_repeating_recent_trip_and_losing_another_guest')

    def test_swaps_only_known_depleted_cell_then_checks_native_member(self):
        s=object.__new__(ShopkeeperShift); moves=[]
        s.cell_energy=Mock(return_value=1);s.owned_charged_cells=Mock(return_value=[(100,'new')]);s.check=Mock(return_value=False)
        s.visible=lambda ident:{'item_id':ident,'container_id':'slot' if ident=='old' else 'stock'}
        s.preview=Mock(return_value=True);s.selected_move=lambda x,d:moves.append((x['item_id'],d))
        s.slot=Mock(return_value={'members':['new']});s.machine=Mock();s.stage=Mock()
        s.install_owned_purifier_cell({'item_id':'purifier'},{'container_id':'slot','members':['old']},'stock')
        self.assertEqual(moves,[('old','stock'),('new','slot')]);s.stage.assert_called_once()
        moves.clear();s.cell_energy=Mock(return_value=4)
        s.install_owned_purifier_cell({'item_id':'purifier'},{'container_id':'slot','members':['old']},'stock')
        self.assertFalse(moves)
