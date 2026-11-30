import sys
import unittest
from pathlib import Path
from unittest.mock import Mock
from tempfile import TemporaryDirectory
from runpy import run_path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integrations'/'dsh'/'legacy'/'bridge'))
from pawnshop_skill_mcp.native_actions import NativeShift as ModelShift, item_ref, exact_pre_callback_rejection, Review
from pawnshop_skill_mcp.authorization import write
from pawnshop_skill_mcp.water_infrastructure import spending


def captured():
    add,click=Mock(),Mock()
    return add,click


def items(iid,label,where='stock'):
    return {'item_id':iid,'label':label,'container_id':where,'count':1,'observation':{'token':'tok-'+iid}}


class Infrastructure(unittest.TestCase):
    def setUp(self):
        self.h=ModelShift(Mock(),{},Mock(),Path('.'),'shift')
        self.h.trade=Mock(return_value={'cash':550, 'containers':{'stock':'stock'},'goods':[]})
        self.add,self.click=captured()

    def test_same_instance_scan_and_no_fake_reading_after_failed_use(self):
        tool=items('t','水质扫描仪'); water=items('w','桶装水'); other=items('r','桶装水')
        self.h.detail_for_projection=Mock(return_value={'text':'300 mL / 6000 mL'})
        self.h.native_target=Mock(side_effect=lambda a:a['target_item_id']=='w')
        self.h.add_scans({},self.add,self.h.trade(),{'data':[tool,water,other]},item_ref,{})
        [(kind,_,op,args,proof,facts)]=[c.args for c in self.add.call_args_list]
        self.assertEqual((kind,op,args['item_id'],args['target_item_id']),('scan_water','items.use','t','w'))
        self.assertFalse(facts['strip_used'])
        reading={'available':True, 'source':'active_native_water_scanner_UI', 'item_id':'r', 'tool_item_id':'t',
                 'scan_sequence':2,'tested':'优质水'}
        self.h.read=Mock(return_value=reading)
        self.assertIsNone(proof(), 'other water of the same name is not the measured object')
        reading['item_id']='w'
        self.assertEqual(proof()['reading']['tested'],'优质水')

    def test_scanner_modal_occlusion_uses_only_the_exact_native_record(self):
        reading={'available':True,'source':'active_native_water_scanner_UI','item_id':'w','tool_item_id':'t',
                 'scan_sequence':1,'tested':'基础水'}
        entry={'kind':'water','source':'historical_actual_tool_result','validity':'invalidated','evidence':reading}
        self.h.read=Mock(return_value={'item_id':'w','present':True,'records':[entry]})
        self.assertIsNone(self.h.scan_record('w','t'))
        entry['validity']='no_observed_change'
        self.assertIsNone(self.h.scan_record('w','other-tool'))
        self.assertEqual(self.h.scan_record('w','t')['tested'],'基础水')

    def test_machine_transfer_requires_exposed_valid_exact_unstacked_destination(self):
        raw=items('raw','桶装水')
        slot={'role':'water_container','container_id':'slot','members':[], 'action_exposed':False,'content_complete':True}
        slots=[slot]; visible={'raw':raw}; data={'device_role':'purifier'}
        admission={'item_id':'raw','container_id':'slot','native_admission':True,'placement_available':True}
        preview={'item_id':'raw','container_id':'slot','count':1,'available':True,'stack_target_id':'wrong_stack'}
        self.h.read=Mock(side_effect=lambda name,_: {'storage.accepts':admission,'items.move.preview':preview}[name])
        self.h.native_detail=Mock(return_value={'text':'6000 mL / 6000 mL'})
        self.h.state=Mock(return_value={'data':[raw]})
        def run():
            self.h.device_moves(self.add,self.h.trade(),item_ref,visible,visible,slots,data)
        run(); self.h.read.assert_not_called()
        slot['action_exposed']=True
        run(); self.add.assert_not_called()
        preview['stack_target_id']=None
        admission['placement_available']=False
        run(); self.add.assert_not_called()
        admission['placement_available']=True
        run(); self.add.assert_called_once()
        kind,_,op,args,proof,facts=self.add.call_args.args
        self.assertEqual((kind,op,args['container_id'],args['item_token'],facts['volume_ml']),
                         ('load_device','items.move','slot','tok-raw',6000))
        self.assertIsNone(proof())
        self.h.state.return_value={'data':[raw|{'container_id':'slot','item_id':'other'}]}
        self.assertIsNone(proof())
        self.h.state.return_value={'data':[raw|{'container_id':'slot'}]}
        self.assertTrue(proof()['exact_instance_relocated'])

    def test_printer_requires_new_empty_bottle_and_power_debit_not_just_click(self):
        output={'role':'output','container_id':'out','members':[],'content_complete':True}
        source={'item_id':'cell','energy_kj':25}
        control={'action_id':'machine_button:1','available':True,'disabled':False,'requires_hold':False,'text':'打印小水瓶'}
        machine={'power_source':source,'containers':[output],'controls':[control]}
        clicks=[{'id':'machine_button:1','label':'原版按钮'}]
        self.h.printer_options(self.click,clicks,'printer',machine,{'device_role':'bottle_printer'},550)
        self.click.assert_called_once(); proof=self.click.call_args.args[3]
        b=items('bottle','瓶装水（小）','out')
        self.h.state=Mock(return_value={'data':[b]}); self.h.native_detail=Mock(return_value={'text':'0 mL / 450 mL'})
        now={'containers':[output|{'members':['bottle']}],'power_source':dict(source)}
        self.h.machine=Mock(return_value=now)
        self.assertIsNone(proof(), 'missing actual debit')
        now['power_source']=source|{'energy_kj':21,'item_id':'other'}
        self.assertIsNone(proof(), 'wrong power source')
        now['power_source']=source|{'energy_kj':21}
        self.assertEqual(proof()['energy_used_kj'],4)
        self.assertEqual(proof()['product_ref'],item_ref(b))
        self.click.reset_mock(); output['members']=['occupied']
        self.h.printer_options(self.click,clicks,'printer',machine,{},550)
        self.click.assert_not_called()

    def test_rent_and_property_require_exact_original_choice_money_and_distinct_effects(self):
        lease={'active':True,'current_total':209}
        o={'rent':lease,'property_paid':False,'paying_mortgage':False,'property_buy_price':12000}
        b={'obligations':o}; cust={'customer_id':'c','customer_name':'房东','arrived':True,'greeting_started':True,'cash':15000}
        ledger={'available':True,'cash_reconciled':True,'actual_cash':15000,'unexplained_cash_delta':0,'rent_cost':0,
                'property_purchase_cost':0,'current_day':7,'transactions':[]}
        self.h.read=Mock(return_value=ledger)
        def choice(text,visitor=cust):
            return self.h.finance_choice(self.click,{'id':'button:1','label':text},b,visitor)
        self.assertTrue(choice('[支付租金（200）]'))
        self.assertTrue(choice('[支付租金（209）]',cust|{'customer_name':'卖家'}))
        self.assertTrue(choice('[买下店铺]',cust))
        self.click.assert_not_called()
        for label,price,mode,key in [('[支付租金（209）]',209,'rent_payment','rent_cost'),
                                     ('[买下店铺（12,000信用点）]',12000,'property_purchase','property_purchase_cost')]:
            self.h.read.return_value=ledger
            self.assertTrue(choice(label)); proof=self.click.call_args.args[3]
            payment={'mode':mode,'verified':True,'day':7,'price':price,'cash_before':15000,'cash_after':15000-price}
            after=ledger|{key:price,'actual_cash':15000-price,'transactions':[payment]}
            finance={'cash':15000-price,'property_paid':price==12000,'mortgage_active':False}
            b2={'obligations':{'rent':{'active':price!=12000,'arrears':0,'calendar_notice_counter':7}},
                'ending':{'visible':price==12000,'id':'buyout'}}
            self.h.state=Mock(return_value={'data':finance})
            self.h.read=Mock(side_effect=lambda op: after if op=='shop.ledger' else b2)
            self.assertEqual(proof()['cash_after'],15000-price)
            after['unexplained_cash_delta']=1
            self.assertIsNone(proof(), 'cash alone is never a successful payment')
            self.h.read=Mock(return_value=ledger)

    def test_network_only_spends_current_available_quote_and_checks_official_unlock(self):
        e={'upgrade_id':'VENDING_FOUNTAIN','title':'自动售水机','ready':True,'unlocked':False,'cost':500,'prerequisites_met':True}
        n={'available':True,'tab_index':0,'cash':550,'favor':100,'upgrades':[e], 'quote_id':'q',
           'selected':{'upgrade_id':e['upgrade_id'],'can_purchase':True},'quote':e|{'cash':550,'favor':100}}
        ledger={'network_cash_cost':0,'available':True,'current_day':7,'unexplained_cash_delta':0,
                'cash_reconciled':True,'actual_cash':550,'network_payments':[]}
        def opts(net):
            self.h.read=Mock(side_effect=lambda op: net if op=='network.inspect' else ledger)
            self.add.reset_mock()
            self.h.network_options({},self.add,self.click,[],550,can_start=True)
            return {c.args[0]:c.args for c in self.add.call_args_list}
        self.assertNotIn('network_purchase',opts(n|{'quote':n['quote']|{'cost':501}}))
        self.assertNotIn('network_purchase',opts(n|{'quote_id':None}))
        action=opts(n)['network_purchase']
        self.assertEqual(action[3],{'upgrade_id':e['upgrade_id'],'quote_id':'q'})
        payment={'quote_id':'q','upgrade_id':e['upgrade_id'],'cash_spent':400,'favor_spent':100,'verified':True,
                 'official_unlock_event_observed':False,'unlocked':True}
        settled=ledger|{'actual_cash':150,'network_cash_cost':400,'network_payments':[payment]}
        self.h.read=Mock(side_effect=lambda op: n|{'favor':0} if op=='network.inspect' else settled)
        self.assertIsNone(action[4]())
        payment['official_unlock_event_observed']=True
        self.assertEqual(action[4]()['cash_paid'],400)

    def test_fountain_night_evidence_is_not_cash_collection_and_distinguishes_missing_volume(self):
        a={'role':'fountain','label':'自动售水机','energy_kj':10,'source_id':'cell','cash_stored':5,
           'slots':{'hq_water':['container']},'ml':{'container':500},'battery_kj':{}}
        b=a|{'cash_stored':7,'energy_kj':8,'ml':{}}
        [found]=self.h.compare_night_devices({'device':a},{'device':b})
        self.assertEqual(found['stored_cash_delta'],2)
        self.assertNotIn('cash_after',found)
        self.assertEqual(found['water_volume_changes'],[])
        b['ml']={'container':200}
        [found]=self.h.compare_night_devices({'device':a},{'device':b})
        self.assertEqual(found['water_volume_changes'],[{'item_ref':item_ref({'item_id':'container'}),'before':500,'after':200}])
        self.assertFalse(spending({'actual_cash':550},'vending_collected_income',2,552,{}))

    def test_charger_native_plural_slot_and_same_battery_night_delta(self):
        charger=items('c','充能器')
        cell=items('b','能量电池','slot')
        self.h.state=Mock(return_value={'data':[charger,cell]})
        self.h.machine=Mock(return_value={'item_id':'c','containers':[{
            'role':'batteries','members':['b'],'content_complete':True}]})
        self.h.read=Mock(return_value={'energy_kj':25})
        before=self.h.night_devices()
        self.h.read.return_value={'energy_kj':28}
        [after]=self.h.compare_night_devices(before,self.h.night_devices())
        self.assertEqual(after['battery_changes'],[{'item_ref':item_ref(cell),'before':25,'after':28}])
        self.assertEqual(after['water_items_before'],[])

    def test_fountain_collection_requires_exact_new_ledger_event_and_zero_machine_balance(self):
        fountain=items('f','自动售水机')|{'source':'live_owned_native_storage_graph'}
        asset=items('battery','能量电池','power')
        controls=[{'action_id':'machine_button:12','available':True}]
        initial={'item_id':'f','window_open':True,'containers':[], 'controls':controls,'cash_stored':18}
        self.h.state=Mock(return_value={'data':[fountain,asset]})
        self.h.machine=Mock(return_value=initial)
        ledger={'vending_collected_income':0,'vending_collections':[], 'actual_cash':550,
                 'cash_reconciled':True,'available':True,'unexplained_cash_delta':0}
        self.h.read=Mock(return_value=ledger)
        self.h.equipment_options({},self.add,self.click,[],self.h.trade(),{'data':[]},item_ref,{})
        [action]=[c.args for c in self.add.call_args_list if c.args[0]=='collect_fountain']
        self.assertEqual((action[2],action[3]),('vending.collect',{'item_id':'f'}))
        sample={'item_id':'wrong','collected':18}
        settled=ledger|{'actual_cash':568,'vending_collected_income':18,'vending_collections':[sample]}
        self.h.read.return_value=settled
        self.assertIsNone(action[4]())
        self.h.machine.return_value=initial|{'cash_stored':0}
        self.assertIsNone(action[4](), 'cash plus zero balance on one fixture needs its own ledger entry')
        sample['item_id']='f'
        self.assertEqual(action[4]()['collected'],18)
        self.add.reset_mock(); self.h.equipment_options({},self.add,self.click,[],self.h.trade(),{'data':[]},item_ref,{})
        self.assertFalse(any(c.args[0]=='collect_fountain' for c in self.add.call_args_list))

    def test_reviewer_requires_the_exact_prune_and_original_not_a_second_result(self):
        verify=run_path(str(Path(__file__).resolve().parents[1]/'integrations'/'dsh'/'verify-native-skill.py'))
        compact={'type':'compaction/prune','seq':9,'data':{'shadowedRange':{'start':4,'end':4},'shadowedSeqs':[4]}}
        msg={'role':'tool','toolCallId':'c','id':'m','content':[{'text':'original'}]}
        orig={'type':'tool/result','seq':4,'surfaceOp':'append','data':{'message':msg,'turn':1,'step':2}}
        repl={'type':'tool/result','seq':10,'surfaceOp':{'op':'replace','startSeq':4,'endSeq':4},'sourceEventSeqs':[4],
              'data':{'turn':1,'step':2,'message':msg|{'content':[{'text':'pruned'}]}}}
        keep,n=verify['logical_journal']([orig,compact,repl]); self.assertEqual(keep,[orig,compact]); self.assertEqual(n,1)
        with self.assertRaises(AssertionError):
            verify['logical_journal']([orig,compact,repl|{'sourceEventSeqs':[5]}])
        with self.assertRaises(AssertionError):
            verify['logical_journal']([compact,repl])

    def test_public_printing_to_sale_only_links_the_same_printed_bottle(self):
        verify=run_path(str(Path(__file__).resolve().parents[1]/'integrations'/'dsh'/'verify-native-skill.py'))
        events=[{'action':'print_bottle','infrastructure':{'product_ref':'printed','product':'瓶装水（小）','capacity_ml':450}},
                {'action':'unload_device','item_ref':'printed'}, {'action':'sell_one','item_ref':'same-label-other-bottle','price':30}]
        [chain]=verify['printed_stock_cycles'](events)
        self.assertTrue(chain['took_same_instance'])
        self.assertIsNone(chain['cash_from_same_instance'])
        events.append({'action':'sell_one','item_ref':'printed','price':25})
        self.assertEqual(verify['printed_stock_cycles'](events)[0]['cash_from_same_instance'],25)

    def test_phone_open_unreachable_is_no_dispatch_only_for_exact_native_proof(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp); audit=Mock(path=path); scope={'session_id':'s'}
            op='network.phone'; args={'open':True}; code='native_phone_object_unavailable'
            sent={'request_id':'r','operation':op,'args':args,'identity':scope}
            receipt={'request_id':'r','operation':op,'request':{'args':args},'session_id':'s','status':'rejected','data':{'error':code}}
            write(path/'01-dispatch-intent.json',sent); write(path/'02-dispatch-receipt.json',receipt)
            option={'operation':op,'args':args}; error=Review(f'unverified_dispatch:{op}:r:rejected:{code}')
            self.assertEqual(exact_pre_callback_rejection(audit,scope,option,error),'native_phone_unreachable')
            self.assertIsNone(exact_pre_callback_rejection(audit,scope,option,Review('timeout')))
            self.assertIsNone(exact_pre_callback_rejection(audit,scope,option|{'args':{'open':False}},error))

    def test_fallback_open_phone_requires_known_owned_contact_and_no_repeated_pre_rejection(self):
        self.h.read=Mock(return_value={'available':False,'phone':{'open':False}})
        card=items('c','名片（乔·王尔德）')|{'source':'live_owned_native_storage_graph'}
        self.h.state=Mock(return_value={'data':[card]})
        def project(day):
            self.add.reset_mock()
            self.h.network_options({'day':day},self.add,self.click,[],550,can_start=True)
        project(1)
        self.assertEqual(self.add.call_args.args[0],'open_phone')
        self.h.phone_unavailable_day=1
        project(1); self.add.assert_not_called()
        project(2); self.add.assert_called_once()

    def test_card_only_reachable_with_phone_entry_and_decorations_on_same_native_panel(self):
        card=items('card','名片（乔·王尔德）')|{'handle':'item:9'}
        view={'data':[]}
        self.h.state=Mock(return_value=view)
        args=({'card':card},{'card':card},item_ref,550)
        self.h.supply_boxes(self.add,[{'id':'item_activate:9'}],*args)
        self.add.assert_not_called()
        self.h.supply_boxes(self.add,[{'id':'item_activate:9'},{'id':'phone:1'}],*args)
        self.assertEqual(self.add.call_args.args[0],'open_contact_card')
        proof=self.add.call_args.args[4]
        view['data']=[{'source':'currently_rendered_text','text':'乔·王尔德','window_id':'one'},
                       {'source':'currently_rendered_text','text':'随时为您效劳。','window_id':'two'}]
        self.assertIsNone(proof())
        view['data'][1]['window_id']='one'
        self.assertTrue(proof()['native_card_visible'])

    def test_closed_dossier_uses_window_graph_not_a_machine_query(self):
        d=items('d','档案箱')|{'handle':'item:9'}
        self.h.state=Mock(return_value={'data':{'entries':[]}})
        self.h.read=Mock(side_effect=AssertionError('dossier is not a machine'))
        self.h.supply_boxes(self.add,[{'id':'item_open:9'}],{'d':d},{'d':d},item_ref,550)
        self.assertEqual(self.add.call_args.args[0],'open_supply_box')
        proof=self.add.call_args.args[4]
        self.assertIsNone(proof())
        self.h.state.return_value={'data':{'entries':[{'open':True,'owner_item_ids':['d']}]}}
        self.assertTrue(proof()['supply_box_open'])


if __name__=='__main__':
    unittest.main()
