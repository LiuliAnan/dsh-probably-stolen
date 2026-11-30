import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integrations'/'dsh'/'legacy'/'bridge'))
import model_actions as live
from pawnshop_skill_mcp import native_actions as native


class LiveProtocol(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name)
        self.root=self.base/'model-native'; self.root.mkdir()
        self.scope={'session_id':'fake','slot_id':777,'run_id':'test-only'}
        self.settings=SimpleNamespace(index=self.base/'index.sqlite')
        owner=self.base/'water-attempts'/'777';owner.mkdir(parents=True)
        live.write(owner/'dsh-owner.json',{'scope':self.scope,'test_root':str(self.root)})
        live.write(self.root/'model-live.json',{'mode':'probe','scope':self.scope})
        for name,value in [('permit',{'name':'APIbridge-test-DSH-ModelQA-1234567890','days':1}),('scope_receipt',self.scope)]:
            mock=patch.object(live,name,return_value=value);mock.start();self.addCleanup(mock.stop)
        simulation=patch.object(live,'ModelShift');self.head=simulation.start().return_value;self.addCleanup(simulation.stop)
        self.head.project.return_value=({'day':1,'available':True},{'a-verified':{'public':{'kind':'open_shop'}}})
        self.head.dispatch.return_value={'status':'verified','receipt_id':'fake'}
        self.call={'op':'model_live_act','job':'19d212a9-0763-4130-bf7e-a8a27fe82e49',
            'session_id':'session-891911ac-d09c-41f9-9694-fe963d0f8eb2','dispatch_id':'656f4175-6b56-43ef-a392-070a63c09122',
            'option_id':'a-verified','call':{**live.MODEL,'id':'one-call','name':'pawnshop_act','multipleWrites':False}}

    def invoke(self,**updates):
        return live.session(self.root,self.settings,Mock(),self.call|updates)

    def test_pause_blocks_dispatch(self):
        live.write(self.root/'STOP.json',{'operator_stop':True})
        self.assertEqual(self.invoke()['code'],'model_live_frozen')
        self.head.dispatch.assert_not_called()

    def test_preflight_rechecks_option_and_does_not_write(self):
        self.assertEqual(self.invoke(option_id='a-absent')['code'],'option_changed_refresh')
        self.head.dispatch.assert_not_called()
        self.assertFalse((self.root/'pending').exists())

    def test_probe_claim_single_use_and_task_isolation(self):
        self.assertEqual(self.invoke()['status'],'verified')
        with self.assertRaises(FileExistsError): self.invoke()
        self.assertEqual(self.invoke(job='05c91550-1924-4f88-9e29-dbe4ff68472c')['code'],'live_run_already_bound')
        self.head.dispatch.assert_called_once()

    def test_unknown_keeps_persistent_freeze(self):
        self.head.dispatch.side_effect=live.Review('lost callback result')
        with self.assertRaises(live.Review): self.invoke()
        self.assertTrue((self.root/'pending'/'intent.json').exists())
        self.assertEqual(self.invoke(dispatch_id='d67f75ab-8787-44ed-ada1-1368685a6d56')['code'],'model_live_frozen')
        self.head.dispatch.assert_called_once()

    def test_model_and_batch_payloads_rejected(self):
        for changed in ({'model':'default'},{'multipleWrites':True}):
            with self.subTest(changed=changed):
                self.assertEqual(self.invoke(call=self.call['call']|changed)['code'],'model_tool_not_bound')
        self.head.dispatch.assert_not_called()

    def test_native_visible_night_total_only(self):
        cash='550<sprite name="c" tint=1 >'
        row={'texts':['你的资金',cash,'总计','8<sprite name="c" tint=1 >']}
        self.assertEqual(native.nightly_price(row,550),8)
        self.assertIsNone(native.nightly_price(row,549))
        self.assertIsNone(native.nightly_price({'texts':['你的资金',cash,'总计','8']},550))

class ClosingProjection(unittest.TestCase):
    def setUp(self):
        self.stage=live.ModelShift(Mock(),{'session_id':'test','slot_id':1,'run_id':'test'},Mock(),Path('.'), 'shift')
        self.trade={'store_state':0,'customer_id':None,'cash':90,'arrived':False,'greeting_started':False,
            'customer_name':None,'intent':None,'header':None,'queue_count':0,'can_call':False,'goods':[],
            'dialogue_active':False,'containers':{'stock':'test-stock'},'readiness':{'interaction_blocked':False,
            'dialogue_flow_pending':False,'counter_goods_complete':True,'negotiation_open':False,'can_arrange':True}}
        self.after=False
        self.clean=False
        self.credit=lambda n:f'{n}<sprite name="c" tint=1 >'
        def read(name):
            if name=='business.inspect':
                return {'night_services':{'available':True,'rows':[{'service_id':'JANITORIAL_SERVICE','selected':self.clean,
                    'can_toggle':True,'toggle_action_id':'button:clean','displayed_texts':['清洁服务',self.credit(17)]}],
                    'texts':['你的资金',self.credit(90),'总计',self.credit(22 if self.clean else 5)]}}
            if name=='shop.report':
                return {'night_report_open':self.after,'cash':68,'night_report_texts':['测试夹具：店面已被打扫。']}
            if name=='shop.ledger':
                return {'available':True,'actual_cash':68,'unexplained_cash_delta':0}
            raise AssertionError(name)
        self.stage.read=Mock(side_effect=read)
        self.stage.trade=Mock(side_effect=lambda:self.trade)
        self.stage.state=Mock(side_effect=lambda resource,_light=False:{'state_version':4,'data':
            {'day_counter':2 if self.after else 1} if resource=='run' else [
            {'id':'button:clean','label':'清洁服务','input':'click'},{'id':'button:finish','label':'结束营业','input':'click'}]})

    def test_cleaning_has_actual_price_and_independent_original_button(self):
        snapshot,options=self.stage.project()
        by_kind={x['public']['kind']:x for x in options.values()}
        self.assertEqual(snapshot['night']['total'],5)
        cleaning=by_kind['toggle_night']
        self.assertEqual(cleaning['public']['price'],17)
        self.assertEqual(cleaning['args']['action_id'],'button:clean')
        self.assertFalse(cleaning['verify']())
        self.clean=True
        self.assertTrue(cleaning['verify']())
        self.assertEqual(cleaning['after'],{'service':'JANITORIAL_SERVICE','selected':True,'night_total':22})
        refreshed,options=self.stage.project()
        self.assertEqual(refreshed['night']['total'],22)
        settle=next(x for x in options.values() if x['public']['kind']=='finish_night')
        self.assertEqual(settle['args']['action_id'],'button:finish')
        self.assertFalse(settle['verify']())
        self.after=True
        self.assertTrue(settle['verify']())
        self.assertEqual(settle['after']['cash'],68)
        self.assertEqual(settle['after']['unexplained_cash_delta'],0)

    def test_open_night_survives_global_version_changes_but_never_substitutes_controls(self):
        control={'id':'bedroll:42','label':'睡觉：打开每日结算','input':'click'}
        self.trade['primary']={'available':False}
        version=1
        self.stage.read.side_effect=lambda name: {'night_services':{'available':False}} if name=='business.inspect' else {}
        self.stage.state.side_effect=lambda resource,_light=False:{'state_version':version,'data':
            {'day_counter':1} if resource=='run' else [dict(control)]}
        def opened():
            return next((key,row) for key,row in self.stage.project()[1].items() if row['public']['kind']=='open_night')
        before,_=opened()
        version=2
        after,option=opened()
        self.assertEqual(before,after)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder); self.stage.root=path; self.stage.audit=SimpleNamespace(path=path)
            def invoked(op,args,proof):
                self.assertEqual(args,{'action_id':'bedroll:42','expected_state_version':3})
                live.write(path/'00001-dispatch-receipt.json',{'operation':op,'status':'invoked',
                    'request':{'args':args},'request_id':'test-night'})
                return {}
            self.stage.change=Mock(side_effect=invoked)
            version=3
            self.assertEqual(self.stage.dispatch(option)['kind'],'open_night')
            self.stage.change.assert_called_once()
            self.stage.change.reset_mock()
            control['id']='bedroll:43'
            self.assertNotEqual(before,opened()[0])
            self.assertEqual('option_changed_refresh',self.stage.dispatch(option)['code'])
            self.stage.change.assert_not_called()

    def test_counter_goods_preclude_night_payment(self):
        self.trade['goods']=[{'item_id':'paper','item_token':'paper@1','side':'front','owned':True,'label':'报纸','count':1}]
        self.stage.describe_item=Mock(return_value={'label':'报纸'})
        snapshot,_=self.stage.project()
        self.assertNotIn('finish_night',{o['kind'] for o in snapshot['options']})


class VisitProjection(unittest.TestCase):
    def setUp(self):
        self.stage=live.ModelShift(Mock(),{'session_id':'test','slot_id':1,'run_id':'test'},Mock(),Path('.'), 'shift')
        self.goods=[{'item_id':f'bottle-{i}','label':'瓶装水（标准）','item_token':f'token-{i}',
                     'count':1,'side':'front','owned':False} for i in range(3)]
        self.data={'store_state':1,'cash':550,'customer_id':'visit-1','arrived':True,'greeting_started':True,
            'customer_name':'净水商','intent':'SELL','header':None,'queue_count':0,'can_dismiss':True,'can_call':False,
            'dialogue_active':False,'goods':self.goods,'containers':{'stock':'stock','back':'back'},
            'primary':{'available':False},'readiness':{'interaction_blocked':False,'bell_locked':False,
            'dialogue_flow_pending':False,'counter_goods_complete':True,'negotiation_open':True,'can_arrange':True,
            'can_greet':True,'can_close_trade':True}}
        self.stage.trade=Mock(side_effect=lambda:self.data)
        self.stage.read=Mock(side_effect=lambda op: {'available':True} if op=='shop.ledger' else {})
        self.stage.state=Mock(side_effect=lambda resource,light=False:{'state_version':4,'data':{'day_counter':1} if resource=='run' else []})
        self.stage.describe_item=Mock(side_effect=lambda it,**_: it)

    def options(self,kind):
        return [o for o in self.stage.project()[0]['options'] if o['kind']==kind]

    def test_no_dismissal_before_arrival_and_greeting_or_during_pending_flow(self):
        self.data['greeting_started']=False
        self.assertFalse(self.options('dismiss_guest')) # inherited/automatic trade panel from a previous visitor
        self.assertTrue(self.options('close_trade'))
        self.data['readiness']['negotiation_open']=False
        self.assertFalse(self.options('dismiss_guest'))
        self.assertTrue(self.options('greet'))
        self.assertFalse(self.options('stage_for_quote'))
        self.data['greeting_started']=True
        self.data['readiness']['dialogue_flow_pending']=True
        self.assertFalse(self.options('dismiss_guest'))
        self.assertFalse(self.options('greet'))
        self.assertFalse(self.options('stage_for_quote'))
        self.data['readiness']['dialogue_flow_pending']=False
        self.data['arrived']=False
        self.assertFalse(self.options('dismiss_guest'))
        self.assertFalse(self.options('greet'))

    def test_open_panel_is_not_a_wholesale_only_offer_and_bottles_are_distinct(self):
        self.assertFalse(self.options('dismiss_guest'))
        self.assertTrue(self.options('close_trade'))
        self.assertFalse(self.options('buy_one'))
        self.data['readiness']['negotiation_open']=False
        stages=self.options('stage_for_quote')
        self.assertEqual(len({o['item_ref'] for o in stages}),3)
        self.assertFalse(self.options('buy_one'))
        self.goods[1].update(side='back',offer=27)
        self.assertFalse(self.options('dismiss_guest'))
        self.assertTrue(self.options('return_item'))
        self.data['readiness']['negotiation_open']=True
        self.data['primary']['available']=True
        buy,=self.options('buy_one')
        self.assertEqual((buy['item_ref'],buy['price']),(stages[1]['item_ref'],27))

    def test_occluded_front_allows_exact_native_single_purchase_not_bulk_or_arrangement(self):
        # Replay the shape from 404: the tablet covers an unrelated front item,
        # but the exposed original button and back row quote one exact item.
        self.data['readiness']['counter_goods_complete']=False
        self.goods[1].update(side='back',offer=25,label='一卷厕纸')
        self.data['primary']={'available':True,'label':'购买1物品'}
        _,options=self.stage.project()
        buy,=(row for row in options.values() if row['public']['kind']=='buy_one')
        self.assertEqual(buy['args'],{'item_id':'bottle-1','item_token':'token-1',
            'customer_id':'visit-1','expected_price':25})
        self.assertFalse(self.options('dismiss_guest'))
        for label in ('购买2物品','购买全部','出售1物品'):
            self.data['primary']['label']=label
            self.assertFalse(self.options('buy_one'))
        self.data['primary']['label']='购买1物品'
        self.goods[2].update(side='back',offer=32)
        self.assertFalse(self.options('buy_one'))
        self.goods[2]['side']='front'
        self.data['readiness']['negotiation_open']=False
        self.assertFalse(self.options('stage_for_quote'))
        self.assertFalse(self.options('return_item'))
        self.assertFalse(self.options('dismiss_guest'))

    def test_visible_budget_refusal_informs_same_visit_without_offering_invalid_sale(self):
        self.stage.production_enabled=True
        credit=lambda price:f'{price}<sprite name="c" tint=1 >'
        self.goods[0].update(side='back',owned=True,item_ref='i-large',label='水罐',offer=None,
                             refusal='顾客没有剩余的信用点可以花费了')
        self.data.update(intent='SELLNBUY',primary={'available':True,'label':'出售1物品'},
                         negotiation_texts=['水罐',credit(134),'顾客预算',credit(128),'总计',credit(134)])
        old,_=self.stage.project()
        self.assertEqual(old['negotiation']['customer_budget'],128)
        self.assertEqual(old['negotiation']['budget_blocked_item']['item_ref'],'i-large')
        self.assertFalse(old['negotiation']['budget_blocked_item']['executable'])
        self.assertEqual([o['kind'] for o in old['options']],['close_trade'])
        self.data['readiness']['counter_goods_complete']=False
        self.assertNotIn('budget_blocked_item',self.stage.project()[0]['negotiation'])
        self.data['readiness'].update(counter_goods_complete=True,negotiation_open=False)
        new,_=self.stage.project()
        self.assertEqual(new['customer']['visit_ref'],old['customer']['visit_ref'])
        self.assertTrue(any(o['kind']=='stow_owned' and o['item_ref']==native.item_ref(self.goods[0])
                            for o in new['options']))

    def test_pending_original_dialogue_does_not_offer_stale_close_trade(self):
        self.data['readiness']['dialogue_flow_pending']=True
        snapshot,_=self.stage.project()
        self.assertNotIn('close_trade',{o['kind'] for o in snapshot['options']})
        self.data['readiness']['dialogue_flow_pending']=False
        snapshot,_=self.stage.project()
        self.assertIn('close_trade',{o['kind'] for o in snapshot['options']})

    def test_specific_kit_close_can_rebind_version_but_not_owner_or_button(self):
        self.stage.water_lab_enabled=True
        self.data['readiness']['negotiation_open']=False
        kit={'item_id':'kit','label':'水质检测试剂盒','count':1,'container_id':'stock'}
        control={'id':'window_close:42','label':'关闭窗口：水质检测试剂盒','input':'click'}
        window={'id':'window:kit','open':True,'owner_item_ids':['kit'],'can_close':True,'actions':[control['id']]}
        epoch=1
        def state(resource,light=False):
            rows={'run':{'day_counter':1},'items':[kit],'actions':[control],'windows':{'entries':[window]}}
            return {'state_version':epoch,'data':rows[resource]}
        self.stage.state=Mock(side_effect=state)
        def close():
            opts=self.stage.project()[1]
            return next((key,row) for key,row in opts.items() if row['public']['kind']=='close_strip_kit')
        key,old=close(); epoch=9; key2,new=close()
        self.assertEqual(key,key2)
        self.assertNotEqual(old['args']['expected_state_version'],new['args']['expected_state_version'])
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder); self.stage.root=path;self.stage.audit=SimpleNamespace(path=path)
            def fake(op,args,proof):
                self.assertEqual(args['expected_state_version'],11)
                live.write(path/'00002-dispatch-receipt.json',{'operation':op,'status':'invoked',
                    'request':{'args':args},'request_id':'native-close'})
                return {}
            self.stage.change=Mock(side_effect=fake)
            epoch=11
            self.assertEqual(self.stage.dispatch(new)['status'],'verified')
            self.stage.change.assert_called_once()
            self.stage.change.reset_mock()
            control['label']='其它控件'
            self.assertEqual(self.stage.dispatch(new)['code'],'option_changed_refresh')
            self.stage.change.assert_not_called()
            self.assertNotEqual(close()[0],key)
        window['owner_item_ids'].append('another-box')
        self.assertFalse(self.options('close_strip_kit'))

    def test_front_valuation_is_not_a_quoted_unit_price(self):
        item={'item_id':'bottle1','label':'瓶装水（标准）','side':'front','offer':None}
        described=lambda:live.ModelShift.describe_item(self.stage,item,enrich=False)
        self.assertEqual(described()['quote_state'],'front_no_single_quote')
        item['side']='back'
        self.assertEqual(described()['quote_state'],'single_quote_not_visible')
        item['offer']=35
        self.assertEqual(described()['quote_state'],'native_single_quote')
        self.assertEqual(described()['offer'],35)

    def test_bucket_tooltip_available_from_stock_without_staging(self):
        self.stage.read=Mock(return_value={'valid':True,'item_id':'bucket','item_token':'tok','text':'[标签] 铁锈水'})
        item={'label':'桶装水','item_id':'bucket','observation':{'token':'tok'}}
        out=live.ModelShift.describe_item(self.stage,item)
        self.assertEqual(out['visible_tooltip'],'[标签] 铁锈水')
        self.assertFalse(out['water_appearance']['available']) # Do not invent a measurement from a tooltip.
        self.stage.read.assert_called_once_with('items.detail',{'item_id':'bucket','item_token':'tok'})

    def test_display_notice_confirmation_is_bound_to_visible_modal(self):
        self.data.update(store_state=1,customer_id=None,goods=[],can_call=True,can_close=True)
        self.data['readiness']['negotiation_open']=False
        rendered=native.DISPLAY_NOTICE
        controls=[{'id':'button:1','label':'确认','input':'click'},
                  {'id':'control_hints:2','label':'操作提示','input':'click'}]
        def state(resource,light=False):
            data={'run':{'day_counter':1},'items':[],'actions':controls,
                  'texts':[{'text':rendered,'source':'currently_rendered_text'}]}
            return {'state_version':4,'data':data[resource],'complete':True}
        self.stage.state=Mock(side_effect=state)
        snapshot, options=self.stage.project()
        self.assertEqual(snapshot['modal']['kind'],'display_takes_effect_tomorrow')
        self.assertEqual([o['kind'] for o in snapshot['options']],['ack_display_notice'])
        opt,=options.values()
        self.assertEqual(opt['args'],{'action_id':'button:1','expected_state_version':4})
        self.assertFalse(opt['verify']()) # No proof while the same text remains visible.
        rendered='是否购买？'
        self.assertTrue(opt['verify']())
        self.assertEqual(opt['after']['cash'],550)
        self.assertEqual(self.stage.project()[0]['modal']['kind'],'unclassified_native_confirmation')
        self.assertFalse(self.options('ack_display_notice')) # Never press an arbitrary “confirm”.
        rendered=native.DISPLAY_NOTICE
        controls.append({'id':'button:3','label':'确认','input':'click'})
        self.assertFalse(self.options('ack_display_notice'))

    def test_owned_items_block_dismissal_until_stowed(self):
        self.data['readiness']['negotiation_open']=False
        self.goods.append({'item_id':'bought','item_token':'bought-1','label':'能量饮料','count':1,'side':'back','owned':True})
        self.assertFalse(self.options('dismiss_guest'))
        self.assertTrue(self.options('stow_owned'))
        self.goods.pop()
        self.assertTrue(self.options('dismiss_guest'))


if __name__=='__main__': unittest.main()
