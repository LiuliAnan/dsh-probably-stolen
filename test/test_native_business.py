import sys
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integrations'/'dsh'/'legacy'/'bridge'))
from pawnshop_skill_mcp.native_actions import NativeShift as ModelShift, item_ref, exact_pre_callback_rejection, Review
from pawnshop_skill_mcp.authorization import write
from pawnshop_skill_mcp.native_actions import display_credit_after
from pawnshop_skill_mcp.production_options import ProductionOptions, PURIFIER
from pawnshop_skill_mcp.trade_evidence import budget_blocked_item, BUDGET_REFUSAL


def row(iid,label,container='stock'):
    return {'item_id':iid,'label':label,'container_id':container,'count':1,'observation':{'token':'tok-'+iid}}


class Workbench(unittest.TestCase):
    def setUp(self):
        self.bench=ProductionOptions()
        self.bench.trade=Mock(return_value={'cash':100})
        self.text={'raw':'6000 mL / 6000 mL','bottle':'0 mL / 450 mL','tool':'耐久度：75/300'}
        self.bench.native_detail=lambda a: {'text':self.text.get(a['item_id'])}
        self.bench.native_target=lambda a: (a['item_id'],a['target_item_id']) in {
            ('raw','bottle'),('tool','raw'),('bottle','tap'),('raw','sink')}
        self.items={'data':[row('raw','桶装水'),row('bottle','瓶装水（小）'),row('tool',PURIFIER),
                            row('tap','水龙头','fixture'),row('sink','排水口','fixture')],'state_version':7}
        self.options={}

    def project(self):
        def add(kind,label,op,args,proof,extra,**bindings):
            self.options[kind]=(op,args,proof,extra,bindings)
        self.snapshot={}
        self.bench.production_options(self.snapshot,add,{'containers':{'stock':'stock'}},100,item_ref,view=self.items)

    def test_each_operation_is_independent_and_native_volume_is_checked(self):
        self.project()
        self.assertEqual(set(self.options),{'fill_water','drain_water','pour_water','purify_water'})
        op,args,verify,extra,_=self.options['pour_water']
        self.assertEqual((op,args['item_id'],args['target_item_id'],extra['transferred_ml']),('items.use','raw','bottle',450))
        self.assertFalse(verify())
        self.text.update(raw='5550 mL / 6000 mL',bottle='450 mL / 450 mL')
        self.assertEqual(verify()['transferred_ml'],450)
        self.bench.trade.return_value={'cash':99}
        self.assertFalse(verify())

    def test_projection_reuses_only_same_exact_item_token_and_never_effect_proof(self):
        detail=self.bench.native_detail=Mock(side_effect=self.bench.native_detail)
        cache={}
        args={'item_id':'raw','item_token':'tok-raw'}
        self.bench.detail_for_projection(args,cache)
        add=Mock()
        self.bench.production_options({},add,{'containers':{'stock':'stock'}},100,item_ref,view=self.items,details=cache)
        detail.assert_any_call(args)
        self.assertEqual([c.args[0] for c in detail.call_args_list].count(args),1)
        next(c.args[4] for c in add.call_args_list if c.args[0]=='pour_water')()
        detail.assert_any_call({'item_id':'raw'})  # effect proof queries current state, not snapshot detail
        self.bench.detail_for_projection(args | {'item_token':'new-token'},cache)
        detail.assert_any_call(args | {'item_token':'new-token'})
        self.bench.detail_for_projection(args,{})
        self.assertEqual([c.args[0] for c in detail.call_args_list].count(args),2)

    def test_durability_is_not_a_verified_grade(self):
        self.project()
        _,_,verify,extra,_=self.options['purify_water']
        self.assertEqual(extra['durability_cost'],60)
        self.text['tool']='耐久度：15/300'
        self.assertFalse(verify()['post_process_grade_verified'])
        self.options.clear(); self.project()
        self.assertNotIn('purify_water',self.options)

    def test_unknown_or_ambiguous_volume_is_not_invented(self):
        self.text['bottle']='未显示精度'
        self.project()
        self.assertNotIn('pour_water',self.options)
        self.assertNotIn('fill_water',self.options)


    def test_label_picker_exposes_native_choices_but_does_not_choose_for_model(self):
        grades=['铁锈水','幽灵水','基础水','优质水']
        q={'rows':[{'category':'水质','selected':1,'options':grades}],'quote_id':'original'}
        self.bench.label_binding=('bottle',item_ref(row('bottle','瓶装水')),'基础水')
        self.bench.label_quote=Mock(return_value=q)
        add=Mock()
        self.assertTrue(self.bench.label_panel({},add,100))
        choices=[c.args for c in add.call_args_list if c.args[0]=='set_water_label']
        self.assertEqual([c[5]['printed_grade'] for c in choices],['铁锈水','基础水','优质水'])
        self.assertEqual([c[5]['matches_same_batch'] for c in choices],[False,True,False])
        selection=choices[1]
        self.assertFalse(selection[4]())
        q['rows'][0]['selected']=2
        self.text['bottle']='450 mL / 450 mL\n[已检测] 基础水\n[标签] 幽灵水'
        self.assertFalse(selection[4](), 'measurement text cannot substitute for the actual printed tag')
        self.text['bottle']='450 mL / 450 mL\n[标签] 基础水'
        self.assertEqual(selection[4]()['labelled_grade'],'基础水')


class Wholesale(unittest.TestCase):
    def test_requires_entire_visible_unowned_lot_at_native_price(self):
        trade={'intent':'SELL','wholesale_total':42,'wholesale':{'available':True},'readiness':{'negotiation_open':True}}
        goods=[{'item_id':str(i),'label':'瓶装水','count':1,'owned':False,'side':'back'} for i in range(2)]
        visible=Mock()
        shift=ModelShift(Mock(),{},Mock(),Path('.'),'shift')
        for full,staged,cash in ((False,goods,100),(True,goods[:-1],100),(True,goods,41)):
            shift.wholesale_option(visible,trade,'visitor',cash,full,True,True,goods,staged)
        visible.assert_not_called()
        shift.wholesale_option(visible,trade,'visitor',100,True,True,True,goods,goods)
        self.assertEqual(visible.call_args.args[2:4],('trade.wholesale',{'customer_id':'visitor','expected_price':42}))
        self.assertEqual(visible.call_args.kwargs['binding_goods'],['0','1'])


class BudgetEvidence(unittest.TestCase):
    def test_budget_needs_exact_unique_original_label_and_credit_text(self):
        money='98<sprite name="c" tint=1 >'
        self.assertEqual(display_credit_after(['顾客预算',money], '顾客预算'),98)
        self.assertIsNone(display_credit_after(['你的资金',money], '顾客预算'))
        self.assertIsNone(display_credit_after(['顾客预算','98%'], '顾客预算'))
        self.assertIsNone(display_credit_after(['顾客预算',money,'顾客预算',money], '顾客预算'))


    def test_refusal_panel_total_is_not_an_executable_offer(self):
        neg={'texts':['水罐','167<sprite name="c" tint=1 >','顾客预算','98<sprite name="c" tint=1 >',
                      '总计','167<sprite name="c" tint=1 >'],
             'customer_budget':98,'budget_evidence':'active_panel_explicit_budget_text',
             'primary':{'label':'出售1物品'}}
        good={'item_ref':'i-jug','label':'水罐','owned':True,'count':1,'side':'back','offer':None,
              'refusal':BUDGET_REFUSAL}
        self.assertEqual(budget_blocked_item(neg,[good]),{'item_ref':'i-jug','displayed_total':167,
            'customer_budget':98,'source':'native_refused_single_item_panel_total','executable':False})
        for invalid in (neg | {'customer_budget':None},neg | {'customer_budget':167},
                        neg | {'texts':neg['texts'] + ['总计']},neg | {'primary':{'label':'出售2物品'}}):
            self.assertIsNone(budget_blocked_item(invalid,[good]))
        for invalid in ([good | {'offer':98}],[good | {'refusal':'不想要这个物品'}],[good,good],
                        [good | {'label':'另一只水罐'}],[good | {'owned':False}]):
            self.assertIsNone(budget_blocked_item(neg,invalid))


class VisitProduction(unittest.TestCase):
    def test_arrived_guest_can_wait_for_owned_water_packaging_only_off_panel(self):
        shift=ModelShift(Mock(),{},Mock(),Path('.'),'shift')
        shift.production_enabled=True
        shift.inventory_options=Mock()
        shift.production_options=Mock()
        shift.read=Mock(return_value={})
        shift.state=Mock(return_value={'data':[],'complete':True,'state_version':3})
        trade={'arrived':True,'greeting_started':True,'can_dismiss':False,'intent':'BUY','primary':{'available':False}}
        ready={'can_greet':False,'can_close_trade':True,'can_arrange':True,'negotiation_open':False}
        def show(r,*,blocking=False):
            shift.shift_options({},Mock(),Mock(),trade,{},1,1,'same-buyer',500,r,[],True,True,blocking,False,False)
        show(ready)
        shift.production_options.assert_called_once()
        shift.production_options.reset_mock()
        show(ready,blocking=True)
        show(ready|{'negotiation_open':True})
        shift.production_options.assert_not_called()


class FixtureVersion(unittest.TestCase):
    def test_only_exact_original_pre_callback_rejection_is_refreshable(self):
        scope={'session_id':'original'}
        args={'item_id':'bottle','item_token':'original-token','expected_state_version':1}
        option={'operation':'water.fill','args':args}
        error=Review('unverified_dispatch:water.fill:one:rejected:stale_state')
        with TemporaryDirectory() as tmp:
            path=Path(tmp); audit=Mock(path=path)
            write(path/'01-dispatch-intent.json',{'operation':'water.fill','request_id':'one','identity':scope,'args':args})
            reply={'operation':'water.fill','request_id':'one','session_id':'original','request':{'args':args},
                   'status':'rejected','data':{'error':'stale_state'}}
            write(path/'02-dispatch-receipt.json',reply)
            self.assertTrue(exact_pre_callback_rejection(audit,scope,option,error))
            self.assertFalse(exact_pre_callback_rejection(audit,scope,option,Review('lost callback result')))
            self.assertFalse(exact_pre_callback_rejection(audit,{'session_id':'another'},option,error))
            self.assertFalse(exact_pre_callback_rejection(audit,scope,option|{'args':args|{'item_id':'different'}},error))


class ShowcaseCapacity(unittest.TestCase):
    def test_only_the_original_stock_capacity_rejection_can_refresh(self):
        from pawnshop_skill_mcp.showcase_evidence import ERROR, REFRESH
        scope={'session_id':'session','slot_id':423}
        op='showcase.move'
        args={'action':'stock','item_id':'bucket','item_token':'exact','count':1,'container_id':'shelf'}
        option={'operation':op,'args':args}
        sent={'operation':op,'request_id':'rid','identity':scope,'args':args}
        request={'operation':op,'request_id':'rid','session_id':'session','args':args}
        receipt=request|{'request':request,'status':'rejected','data':{'error':ERROR,'error_type':'InvalidOperationException'}}
        error=Review(f'unverified_dispatch:{op}:rid:rejected:{ERROR}')
        with TemporaryDirectory() as tmp:
            path=Path(tmp); audit=Mock(path=path)
            write(path/'01-dispatch-intent.json',sent)
            receipt_file=path/'02-dispatch-receipt.json'
            def check(reply, observed=option, failure=error):
                # write() is append-only; reset only the temporary test fixture file.
                receipt_file.unlink(missing_ok=True)
                write(receipt_file,reply)
                return exact_pre_callback_rejection(audit,scope,observed,failure)
            self.assertEqual(check(receipt),REFRESH)
            self.assertIsNone(check(receipt|{'status':'outcome_unknown'}))
            self.assertIsNone(check(receipt|{'request':None}))
            self.assertIsNone(check(receipt|{'request':request|{'session_id':'other'}}))
            self.assertIsNone(check(receipt|{'data':{'error':'native_slot_routes_to_other_inventory'}}))
            self.assertIsNone(check(receipt,option|{'args':args|{'container_id':'other'}}))
            self.assertIsNone(check(receipt,option,Review('network timeout')))
            write(path/'03-dispatch-effect.json',{'observed':True})
            self.assertIsNone(check(receipt))

    def test_projection_suppresses_only_exact_native_negative_and_rechecks_selected_item(self):
        stock='stock'; shelf='shelf'
        shift=ModelShift(Mock(),{},Mock(),Path('.'),'shift')
        shift.production_enabled=True
        shift.state=Mock(return_value={'data':[row('bucket','bucket'),row('bar','bar'),row('unknown','unknown')]})
        shift.describe_item=lambda item,**_: {'label':item['label']}
        def read(op,query=None):
            if op=='showcase.inspect':
                return {'container_id':shelf,'container':{'content_complete':True}}
            assert op=='storage.accepts'
            if query['item_id']=='unknown':
                # An unrelated negative must not suppress this item.
                return query|{'item_id':'other','placement_available':False,'mutation_performed':False}
            return query|{'placement_available':query['item_id']!='bucket','mutation_performed':False}
        shift.read=Mock(side_effect=read)
        def project(preflight=False):
            view={}; added=[]
            shift.inventory_options(view,lambda *parts: added.append(parts[3]),{'containers':{'stock':stock}},2,None,[],preflight)
            return view,[r['item_id'] for r in added]
        view,options=project()
        self.assertEqual(options,['bar','unknown'])
        self.assertEqual(view['showcase']['customer_forecast_state'],'not_visible_or_no_text')
        self.assertEqual(view['inventory'][0]['showcase_placement'],'native_blocked_for_current_layout')
        self.assertNotIn('showcase_placement',view['inventory'][-1])
        shift.preflight_kind='display_item'
        shift.preflight_item_ref=item_ref(row('bar','bar'))
        shift.read.reset_mock()
        self.assertEqual(project(True)[1],['bar'])
        self.assertEqual([c.args[1]['item_id'] for c in shift.read.call_args_list if c.args[0]=='storage.accepts'],['bar'])


if __name__=='__main__':
    unittest.main()
