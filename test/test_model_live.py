import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'bridge'))
import model_actions as live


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
        self.assertEqual(live.nightly_price(row,550),8)
        self.assertIsNone(live.nightly_price(row,549))
        self.assertIsNone(live.nightly_price({'texts':['你的资金',cash,'总计','8']},550))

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

    def test_counter_goods_preclude_night_payment(self):
        self.trade['goods']=[{'item_id':'paper','item_token':'paper@1','side':'front','owned':True,'label':'报纸','count':1}]
        self.stage.describe_item=Mock(return_value={'label':'报纸'})
        snapshot,_=self.stage.project()
        self.assertNotIn('finish_night',{o['kind'] for o in snapshot['options']})


if __name__=='__main__': unittest.main()
