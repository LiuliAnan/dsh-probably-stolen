import unittest
from unittest.mock import Mock

from pawnshop_mcp.shift import Review, StaleActionBeforeDispatch
from pawnshop_mcp.water_route import (WaterShift, counter_items, durability, label_option, sale_allowed,
                                      small_print_control, strip_sample, verify_certified_bottle, verify_lot, volume)


class NativeWaterTests(unittest.TestCase):
    def test_volume_uses_one_original_measurement(self):
        self.assertEqual(volume('<b>450 mL / 750 ml</b>'), (450,750))
        for text in ('450 mL', '451 mL / 450 mL', '0 mL / 0 mL', '1 mL / 2 mL; 3 mL / 4 mL'):
            with self.subTest(text=text), self.assertRaises(Review):
                volume(text)

    def test_printer_accepts_only_one_exact_usable_native_small_button(self):
        base={'action_id':'machine_button:3','available':True,'disabled':False,'requires_hold':False}
        live=base|{'text':'<b>打印小号水瓶</b>'}
        legacy=base|{'text':'开始打印流程'}
        standard=base|{'text':'打印标准水瓶'}
        self.assertEqual(small_print_control([standard,live]),live)
        self.assertEqual(small_print_control([legacy]),legacy)
        for rows in ([],[live,legacy],[standard], [live|{'text':'打印大号水瓶'}],
                     [live|{'available':False}],[live|{'disabled':True}],
                     [live|{'requires_hold':True}],[live|{'action_id':'other'}]):
            with self.subTest(rows=rows):
                self.assertIsNone(small_print_control(rows))

    def test_carryover_rechecks_native_volume_and_visible_label_not_historical_evidence(self):
        batch={'amount_ml':450,'product':{'grade':'基础水'}}
        text='<color=#42a2aa> 450 ml / 450 ml</color>\n<color=#c4c4b0>[标签] </color>基础水'
        verify_certified_bottle(text,batch)
        for changed in (text.replace('450 ml /','300 ml /'), text.replace('基础水','铁锈水'),
                        text.replace('[标签]','[已检测]'),text+'\n[标签] 基础水'):
            with self.subTest(text=changed), self.assertRaises(Review):
                verify_certified_bottle(changed,batch)

    def test_kit_detects_exhaustion_only_on_complete_owned_window(self):
        shift=Mock()
        shift.used_strips=set()
        box={'item_id':'box','container_id':'stock'}
        resources={'windows':{'entries':[{'open':True,'owner_item_ids':['box'],'id':'window','container_ids':['kit']}]},
                   'containers':[{'container_id':'kit','members':['used'],'content_complete':True}],
                   'items':[{'item_id':'used','window_id':'window','container_id':'kit','count':1,
                             'label':'水质检测试纸（已使用）'},
                            {'item_id':'not-in-kit','window_id':'other','container_id':'stock','count':1,
                             'label':'水质检测试纸'}]}
        shift.state.side_effect=lambda name:{'data':resources[name]}
        self.assertEqual(WaterShift.count_fresh_strips(shift,box,'stock'),0)
        shift.use_box.assert_called_with(box,False)
        resources['containers'][0]['content_complete']=False
        with self.assertRaisesRegex(Review,'water_strip_kit_contents_not_fully_observed'):
            WaterShift.count_fresh_strips(shift,box,'stock')
        with self.assertRaisesRegex(Review,'water_strip_kit_not_in_player_stock'):
            WaterShift.count_fresh_strips(shift,box,'foreign')

    def test_storage_close_replans_once_only_when_original_pre_rejection_is_proven(self):
        payload={'data':{'entries':[{'id':'kit-window','owner_item_ids':['box'],'open':True,'can_close':True,
                                      'actions':['window_close:1']}]}}
        for failure, tries in ((StaleActionBeforeDispatch('native pre-rejection'),2),(Review('unknown outcome'),1)):
            with self.subTest(failure=failure):
                shift=Mock()
                shift.state.return_value=payload
                shift.stable_choice.side_effect=[({'state_version':1},{'id':'window_close:1'}),
                                                 ({'state_version':2},{'id':'window_close:1'})]
                shift.click.side_effect=[failure,None]
                if tries==2:
                    WaterShift.use_box(shift,{'item_id':'box'},False)
                    shift.audit.log.assert_called_once()
                else:
                    with self.assertRaisesRegex(Review,'unknown'):
                        WaterShift.use_box(shift,{'item_id':'box'},False)
                    shift.audit.log.assert_not_called()
                self.assertEqual(shift.click.call_count,tries)

    def test_print_replan_requires_same_empty_output_and_energy(self):
        button={'id':'machine_button:3'}
        sensor={'item_id':'printer','window_open':True,
                'controls':[{'action_id':button['id'],'text':'打印小号水瓶','available':True,
                             'disabled':False,'requires_hold':False}],
                'power_source':{'item_id':'battery','energy_kj':9},
                'containers':[{'native_role':'output','content_complete':True,'action_exposed':True,
                               'container_id':'output','members':[]}]}
        finished=sensor | {'power_source':{'item_id':'battery','energy_kj':5},
                           'containers':[sensor['containers'][0] | {'members':['new']}]}
        for fresh, error, tries in ((sensor, None, 2), (finished, 'bottle_print_premise_changed', 1)):
            with self.subTest(tries=tries):
                shift=Mock()
                shift.named.return_value={'item_id':'printer','container_id':'stock'}
                shift.wait.side_effect=lambda fn,*a,**kw: fn()
                shift.read.side_effect=[sensor,fresh,finished]
                shift.stable_choice.side_effect=[({'state_version':1},button),({'state_version':2},button)]
                shift.click.side_effect=[StaleActionBeforeDispatch('stale'),None]
                shift.trade.return_value={'cash':550}
                shift.visible.return_value={'item_id':'new','label':'瓶装水（小）','container_id':'output'}
                shift.info.return_value='0 mL / 450 mL'
                if error:
                    with self.assertRaisesRegex(Review,error):
                        WaterShift.print_small_bottle(shift,'stock',550)
                    shift.selected_move.assert_not_called()
                else:
                    self.assertEqual(WaterShift.print_small_bottle(shift,'stock',550),'new')
                    shift.selected_move.assert_called_once()
                self.assertEqual(shift.click.call_count,tries)

    def test_durability_is_bounded(self):
        self.assertEqual(durability('耐久度：67 / 300'),(67,300))
        with self.assertRaises(Review):
            durability('耐久度: 301 / 300')

    def sample(self, **changes):
        return {'available':True,'kind':'water_strip','tool_item_id':'strip','item_id':'bottle',
                'sample_mode':'single_use_strip_snapshot','scan_sequence':3,'tested':'[已检测] 基础水',
                'labelled':'[已贴标] 幽灵水','purity_display':'98.00%'} | changes

    def test_fresh_strip_binds_to_both_instances_without_confusing_label_and_grade(self):
        self.assertEqual(strip_sample(self.sample(),'strip','bottle')['label'],'幽灵水')
        for row in (self.sample(tool_item_id='old'),self.sample(item_id='other'),
                    self.sample(purity_display='97.99%'), self.sample(sample_mode='live'),
                    self.sample(purity_display='101.00%')):
            with self.subTest(row=row), self.assertRaises(Review):
                strip_sample(row,'strip','bottle')

    def test_exact_native_grade_option(self):
        row={'category':'水的种类','options':['幽灵水','基础水','优质水']}
        quote={'quote_id':'fresh','kind':'condition_labels','rows':[row]}
        self.assertEqual(label_option(quote,'基础水'),('水的种类',1))
        with self.assertRaises(Review):
            label_option(quote | {'rows':[row,row]},'基础水')

    def test_only_current_budget_and_single_native_offer_permit_sale(self):
        texts=['顾客预算','40 信用点']
        panel={'primary':{'available':True},'negotiation_texts':texts}
        goods={'owned':True,'count':1,'offer':40,'refusal':''}
        self.assertTrue(sale_allowed(panel,goods,45))
        self.assertFalse(sale_allowed(panel,goods,39))
        self.assertFalse(sale_allowed(panel,goods | {'offer':41},45))
        self.assertFalse(sale_allowed(panel,goods | {'refusal':'顾客没有剩余的信用点可以花费了'},45))
        self.assertFalse(sale_allowed(panel | {'negotiation_texts':[]},goods,45))
        self.assertTrue(WaterShift.consider_sale(None,{'intent':'SELLNBUY'}))

    def test_purchase_not_sale_and_cash_cannot_replace_lot_identity(self):
        tx={'status':'completed','verified':True,'mode':'buy','customer_id':'vendor','price':12,
            'cash_before':550,'cash_after':538,'goods':[{'item_id':'bottle','count':1}]}
        args={'ident':'bottle','customer':'vendor','cash':550,'quote':12}
        verify_lot(tx,mode='buy',**args)
        for bad in (tx | {'cash_after':562}, tx | {'verified':False},
                    tx | {'goods':[{'item_id':'other','count':1}]}):
            with self.assertRaises(Review):
                verify_lot(bad,mode='buy',**args)
        with self.assertRaises(Review):
            verify_lot(tx,mode='sell',**args)


class WaterCounterTests(unittest.TestCase):
    def setUp(self):
        self.front={'item_id':'paper','label':'报纸','count':1,'side':'front','owned':True}
        self.back={'item_id':'bottles','label':'空瓶','count':2,'side':'back','owned':True}
        self.areas={'stock':'warehouse','front':'front-counter','back':'back-counter'}
        self.trade={'store_state':1,'queue_count':0,'customer_id':None,'can_close':True,'cash':550,
                    'readiness':{'can_arrange':True},'goods':[self.front,self.back],'containers':self.areas}
        self.containers=[{'container_id':'front-counter','content_complete':True,'members':['paper']},
                         {'container_id':'back-counter','content_complete':True,'members':['bottles']}]
        self.empty=[x | {'members':[]} for x in self.containers]

    def test_both_counters_move_to_warehouse_and_recheck(self):
        shift=WaterShift(None,None,Mock())
        shift.trade=Mock(side_effect=[self.trade,self.trade | {'goods':[]}])
        shift.state=Mock(side_effect=[{'data':self.containers},{'data':self.empty}])
        shift.selected_move=Mock()
        shift.shelf=Mock(return_value={'container_id':'showcase','goods':[{'item_id':'sign','count':1}]})
        shift.before_close(1)
        self.assertEqual(shift.counter_cleanup['moved_item_ids'],['paper','bottles'])
        self.assertEqual(shift.selected_move.call_count,2)
        for call in shift.selected_move.call_args_list:
            self.assertEqual(call.args[1],'warehouse')
            self.assertEqual(call.kwargs,{'whole_stack':True})

    def test_empty_queue_counter_both_complete_and_owned_required(self):
        for trade,containers in ((self.trade | {'customer_id':'arrived'},self.containers),
                                 (self.trade,self.empty),
                                 (self.trade | {'goods':[self.front | {'owned':False},self.back]},self.containers)):
            with self.subTest(trade=trade,containers=containers), self.assertRaises(Review):
                counter_items(trade,containers)
        self.assertEqual(counter_items(self.trade | {'goods':[]}, self.empty),('warehouse',[]))

    def test_failed_move_does_not_record_clear(self):
        shift=WaterShift(None,None,Mock())
        shift.trade=Mock(return_value=self.trade)
        shift.state=Mock(return_value={'data':self.containers})
        shift.shelf=Mock(return_value={'container_id':'showcase','goods':[]})
        shift.selected_move=Mock(side_effect=Review('no_native_slot_for_full_requested_quantity'))
        with self.assertRaises(Review):
            shift.before_close(1)
        self.assertIsNone(shift.counter_cleanup)

    def test_empty_negotiation_panel_closes_without_a_customer_id(self):
        shift=WaterShift(None,None,Mock())
        calm=self.trade | {'goods':[], 'readiness':{'can_arrange':True,'negotiation_open':False}}
        open_panel=calm | {'readiness':{'can_close_trade':True,'negotiation_open':True}}
        shift.trade=Mock(side_effect=[open_panel,calm,calm,calm])
        shift.state=Mock(return_value={'data':self.empty})
        shift.shelf=Mock(return_value={'container_id':'showcase','goods':[]})
        shift.shop=Mock(side_effect=lambda op, proof: proof())
        shift.selected_move=Mock()
        shift.before_close(1)
        self.assertEqual(shift.shop.call_args.args[0],'close_trade')
        self.assertEqual(len(shift.shop.call_args.args),2)
        self.assertEqual(shift.counter_cleanup['moved_item_ids'],[])
        shift.selected_move.assert_not_called()

    def test_shift_stops_before_shutter_when_cleanup_blocks(self):
        shift=WaterShift(None,None,Mock())
        closing=self.trade | {'dialogue_active':False,
            'readiness':{'bell_locked':False,'dialogue_flow_pending':False,'interaction_blocked':False}}
        shift.trade=Mock(side_effect=[{'store_state':2},closing])
        shift.read=Mock(return_value={'available':True})
        shift.clear_morning_report=Mock()
        shift.prepare_day=Mock()
        shift.shop=Mock()
        shift.before_close=Mock(side_effect=Review('counter_cleanup_blocked'))
        shift.finish=Mock()
        with self.assertRaisesRegex(Review,'counter_cleanup_blocked'):
            shift.run(1,purchases=False)
        self.assertEqual([call.args[0] for call in shift.shop.call_args_list],['open'])
        shift.finish.assert_not_called()

    def test_customer_empty_bottle_does_not_silently_allow_own_sale(self):
        row={'item_id':'customer-bottle','label':'瓶装水（小）','count':1,'side':'front','owned':False}
        trade={'customer_id':'customer','goods':[row]}
        for enabled in (False,True):
            shift=WaterShift(None,None,Mock(),allow_bottled_fallback=enabled)
            shift.read=Mock(return_value={'item_id':row['item_id'],'text':'0 mL / 450 mL'})
            self.assertIs(shift.check_customer_bottles(trade),enabled)
            shift.read=Mock(return_value={'item_id':row['item_id'],'text':'水瓶'})
            self.assertIs(shift.check_customer_bottles(trade),enabled)
            shift.read=Mock(return_value={'item_id':row['item_id'],'text':'450 mL / 450 mL'})
            self.assertTrue(shift.check_customer_bottles(trade))
