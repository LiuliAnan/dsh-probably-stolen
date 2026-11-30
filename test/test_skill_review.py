import json
from pathlib import Path
from runpy import run_path
import tempfile
import unittest


REPO=Path(__file__).resolve().parents[1]
REPORT=run_path(str(REPO/'integrations'/'dsh'/'verify-native-skill.py'))


class SkillReview(unittest.TestCase):
    def test_only_exact_legacy_argument_validation_counts_as_safe_for_parking(self):
        fn=REPORT['legacy_nested_reason_validation_error']
        lines=['Error: Error executing tool act: 2 validation errors for actArguments','reason',
               '  Field required [type=missing, input_value=redacted]', '  Details','decision.reason',
               '  Extra inputs are not permitted [type=extra_forbidden, input_value=redacted]','  Details']
        args=json.dumps({'decision':{'reason':'公开摘要'}})
        self.assertTrue(fn([{'type':'text','text':'\n'.join(lines)}],args))
        self.assertFalse(fn([{'type':'text','text':'Error: Request timed out'}],args))
        self.assertFalse(fn([{'type':'text','text':'\n'.join(lines)}],'{"reason":"already present"}'))

    def test_guest_discovery_uses_first_settled_panel_of_the_same_visit(self):
        fn=REPORT['guest_discoveries']
        def snapshot(ref, greeted, ready, budget):
            return {'customer':{'customer_name':'拾荒客','visit_ref':ref,'intent':'SELLNBUY','greeting_started':greeted},
                    'readiness':{'negotiation_open':True,'wait_reason':ready},'speech':['我正在囤水。'],
                    'negotiation':{'customer_budget':budget,'budget_evidence':'active_panel_explicit_budget_text'}}
        obs={'obs-9':(snapshot('visit',False,'customer_arriving',None),5),
             'obs-10':(snapshot('visit',True,'native_dialogue_and_scheduled_effects',999),6),
             'obs-11':(snapshot('visit',True,'ready',149),7),
             'obs-12':(snapshot('other',True,'ready',170),8)}
        action={'action':'greet','observation_id':'obs-9','model_step':6}
        first,other=fn(obs,[action])
        self.assertEqual(first['greeting_basis'],'explicit_verified_greet')
        self.assertIsNone(first['before']['current_native_budget'])
        self.assertEqual(first['observation_after'],'obs-11')
        self.assertEqual(first['after']['current_native_budget'],149)
        self.assertEqual(other['greeting_basis'],'observed_visit_only')
        self.assertEqual(action['guest_discovery'],first)

    def test_low_water_treatment_is_not_grade_proof_or_other_bottle_cash(self):
        fn=REPORT['supplier_water_cycles']
        item={'item_ref':'ghost','owned':False,'count':1,'label':'瓶装水（标准）',
              'visible_tooltip':'[水]\n750 ml / 750 ml','water_appearance':{'declared_label':'幽灵水'}}
        obs={'obs-1':({'counter':[item]},1)}
        purchase={'action':'buy_one','observation_id':'obs-1','item_ref':'ghost','price':25}
        treatment={'action':'purify_water','item_ref':'ghost','hydra_treatment':{'durability_used':8,'grade_measured_by_this_action':False}}
        other={'action':'sell_one','item_ref':'different','price':40}
        sale={'action':'sell_one','item_ref':'ghost','price':40}
        [cycle]=fn([purchase,treatment,other],obs)
        self.assertIsNone(cycle['sold'])
        self.assertEqual([x['durability_used'] for x in cycle['purified']],[8])
        self.assertIs(cycle['purified'][0]['grade_measured_by_this_action'],False)
        self.assertEqual(fn([purchase,treatment,sale],obs)[0]['sold'],40)
        [mixed]=fn([purchase,treatment,{'action':'pour_water','item_ref':'different','target_ref':'ghost'},sale],obs)
        self.assertIsNone(mixed['sold'])
        self.assertEqual(mixed['contents_changed_by'],'pour_water')

    def test_clipped_action_recovery_requires_both_fragments_and_bound_snapshot(self):
        recover=REPORT['recover_clipped_action']
        ref='act-'+'a'*32
        outcome={'status':'verified','kind':'close_trade','receipt_id':'native'}
        obs={'obs-2':{'long':'原版'*4000}}
        full=outcome|{'dispatch_id':ref,'next':'use_new_observation','next_observation':{
            'status':'observed','observation_id':'obs-2','snapshot':obs['obs-2']}}
        formatted=json.dumps(full,ensure_ascii=False,indent=2)
        head,tail=formatted[:1600],formatted[-1600:]
        omitted=len(formatted.encode())-len(head.encode())-len(tail.encode())
        footer=f'\n\n(Omitted {omitted} bytes. Full formatted result stored at: Z:/nonexistent/PRIVATE.txt. Use read with offset/limit or grep this path to search within it.)'
        preview=head+'\n\n[...]\n\n'+tail+footer
        with tempfile.TemporaryDirectory() as path:
            root=Path(path); folder=root/ref; folder.mkdir()
            file=folder/'00001-skill-outcome.json'
            file.write_text(json.dumps(outcome|{'at':'timestamp'}),encoding='utf-8')
            self.assertEqual(recover(preview,root,obs),full)
            for damaged in (preview.replace('native','another',1),preview.replace(tail,tail.replace('原版','预测',1)),
                            preview.replace(str(omitted),str(omitted+1))):
                with self.assertRaises(AssertionError):
                    recover(damaged,root,obs)
            with self.assertRaises(KeyError):
                recover(preview,root,{})
            file.write_text(json.dumps(outcome|{'at':'timestamp','status':'unknown_after_dispatch'}),encoding='utf-8')
            with self.assertRaises(AssertionError):
                recover(preview,root,obs)

    def test_showcase_review_keeps_blocked_items_and_same_instance_resales_distinct(self):
        item={'item_ref':'bucket','showcase_placement':'native_blocked_for_current_layout'}
        snap={'options':[], 'inventory':[item]}
        def action(kind, ref, day, **extra):
            return {'action':kind,'item_ref':ref,'decision':{'observed':{'day':day}}}|extra
        actions=[action('buy_one','snack',1,price=15,item='snack'),
                 action('display_item','unrelated',1),action('sell_one','unrelated',2,price=18),
                 action('display_item','snack',2),action('sell_one','snack',2,price=20),
                 action('buy_one','other',2,price=9,item='other snack'),action('display_item','other',2)]
        review=REPORT['showcase_checks']([(snap,1),(snap,2)],actions)
        self.assertEqual(review['distinct_instances_with_native_blocked_placement'],1)
        self.assertEqual(review['verified_stock_moves'],3)
        self.assertEqual(review['same_instance_purchase_display_without_sale_receipt'],[
            {'item_ref':'other','item':'other snack','paid':9,'bought_day':2,'displayed_day':2}])
        self.assertEqual(review['same_instance_purchase_display_resale'],[
            {'item_ref':'snack','item':'snack','paid':15,'received':20,'bought_day':1,'displayed_day':2,'sold_day':2}])
        with self.assertRaisesRegex(AssertionError,'blocked instance'):
            REPORT['showcase_checks']([(snap|{'options':[{'kind':'display_item','item_ref':'bucket'}]},1)],[])

    def test_wholesale_display_and_resale_are_traced_to_members_not_allocated_cost(self):
        def action(kind,day,**facts):
            return {'action':kind,'decision':{'observed':{'day':day}}}|facts
        batch=action('buy_wholesale',1,price=80,lot_members=[{'item_ref':'a','item':'食品'}, {'item_ref':'b','item':'日用品'}])
        actions=[batch,action('display_item',2,item_ref='a'), action('display_item',2,item_ref='b'),
                 action('sell_one',3,item_ref='different',price=25),action('sell_one',3,item_ref='a',price=60)]
        facts=REPORT['showcase_checks']([],actions)
        self.assertEqual(facts['same_instance_purchase_display_resale'],[])
        self.assertEqual(facts['wholesale_member_display_resale'],[{'item_ref':'a','item':'食品',
            'bought_day':1,'displayed_day':2,'sold_day':3,'received':60,'paid_for_whole_lot':80}])
        self.assertEqual(facts['wholesale_member_display_without_sale_receipt'],[{'item_ref':'b','item':'日用品',
            'bought_day':1,'displayed_day':2,'paid_for_whole_lot':80}])

    def test_opening_plan_realization_requires_a_later_same_item_sale(self):
        ref='old-snack'
        plan={'priority_category':'食品','item_ref':ref,'timing':'today_display'}
        opening={'tracked_purchases':[{'item_ref':ref,'label':'零食','verified_purchase_cost':15}]}
        prior={'action':'sell_one','item_ref':ref,'price':20,'decision':{'observed':{'day':1}}}
        planned={'action':'open_shop','decision':{'observed':{'day':2},'opening_plan':plan,'opening_context':opening}}
        other=prior|{'item_ref':'different-snack'}
        check=REPORT['opening_plan_checks']
        self.assertIsNone(check([prior,planned,other])[0]['received'])
        success=check([planned,other,prior|{'price':17,'decision':{'observed':{'day':3}}}])[0]
        self.assertEqual((success['day'],success['paid'],success['received'],success['sold_day']),(2,15,17,3))

    def test_unmeasured_high_grade_purchase_flags_explicit_label_not_proven_actual_grade(self):
        buy={'action':'buy_one','item_ref':'bottle','price':50}
        def row(label, measured):
            return buy|{'decision':{'observed':{'day':2,'item':{
                'declared_grade':label,'same_batch_sample_available':measured}}}}
        review=REPORT['unmeasured_high_grade_purchases']([
            buy,row('基础水',False),row('优质水',True),row('优质水',False)])
        self.assertEqual(review,[{'item_ref':'bottle','declared_grade':'优质水','price':50,'day':2}])

    def test_only_the_same_item_can_realize_margin(self):
        events=[{'action':'buy_one','item_ref':'i-1','item':'同款水','price':35},
                {'action':'buy_one','item_ref':'i-2','item':'同款水','price':35},
                {'action':'sell_one','item_ref':'i-1','item':'同款水','price':30},
                {'action':'sell_one','item_ref':'i-3','item':'同款水','price':50}]
        out=REPORT['trade_account'](events)
        self.assertEqual(out['paid_for_inventory'],70)
        self.assertEqual(out['realized_gross_before_other_costs'],-5)
        self.assertEqual(out['cash_tied_in_purchases_not_resold'],35)
        self.assertEqual(out['sale_proceeds_with_unknown_cost'],50)
        self.assertIsNone(REPORT['trade_account'](events[:2])['realized_gross_before_other_costs'])

    def test_negotiation_review_requires_exact_item_visit_and_native_budget(self):
        def row(action, step, ref, **extra):
            return {'action':action,'model_step':step,'item_ref':ref,'visit_ref':'v-first'} | extra
        def quote(step, ref, *, owned, visit='v-first', evidence='active_panel_explicit_budget_text'):
            return ({'customer':{'visit_ref':visit},'readiness':{'negotiation_open':True},
                     'counter':[{'item_ref':ref,'owned':owned,'offer':167 if owned else 41,'quote_state':'native_single_quote'}],
                     'negotiation':{'customer_budget':98,'budget_evidence':evidence}},step)
        pour=row('pour_water',5,'i-jug',target_ref='i-bottle',target_was_empty=True,transferred_ml=750)
        sale=row('sell_one',6,'i-bottle',price=58)
        check=REPORT['negotiation_checks']
        # A small batch can be profitable without ever trying a too-large bottle first.
        cleaned=row('purify_water',6,'i-bottle')
        direct=check([pour,cleaned,sale | {'model_step':8}],[])
        self.assertEqual(direct['same_visit_split_sales'],[
            {'visit_ref':'v-first','source_ref':'i-jug','target_ref':'i-bottle','transferred_ml':750,
             'target_sale':58,'purified_before_sale':True}])
        self.assertFalse(direct['over_budget_splits'])
        self.assertEqual(check([pour,sale],[quote(4,'i-jug',owned=True)])['over_budget_splits'],[
            {'visit_ref':'v-first','source_ref':'i-jug','target_ref':'i-bottle','source_quote':167,
             'budget_at_source_quote':98,'source_price_kind':'native_single_quote','transferred_ml':750,'target_sale':58}])
        refused,step=quote(4,'i-jug',owned=True)
        refused['readiness']['counter_goods_complete']=True
        refused['counter'][0].update(label='水罐',side='back',count=1,offer=None,quote_state='single_quote_not_visible',
                                    refusal='顾客没有剩余的信用点可以花费了')
        refused['negotiation'].update(primary={'label':'出售1物品'},texts=['水罐','167<sprite name="c">',
                                                                        '顾客预算','98<sprite name="c">','总计','167<sprite name="c">'])
        self.assertEqual(check([pour,sale],[(refused,step)])['over_budget_splits'][0]['source_price_kind'],
                         'native_refused_single_item_panel_total')
        refused['readiness']['counter_goods_complete']=False
        self.assertEqual(check([pour,sale],[(refused,step)])['over_budget_splits'],[])
        for invalid in (quote(5,'i-jug',owned=True),quote(4,'i-other',owned=True),quote(4,'i-jug',owned=False),
                        quote(4,'i-jug',owned=True,visit='v-other'),quote(4,'i-jug',owned=True,evidence='not_verified')):
            self.assertEqual(check([pour,sale],[invalid])['over_budget_splits'],[])
        self.assertEqual(check([pour | {'target_was_empty':False},sale],
                               [quote(4,'i-jug',owned=True)])['over_budget_splits'],[])
        for unlinked in ([sale | {'visit_ref':'v-other'}],[row('fill_water',6,'i-bottle'),sale],
                         [sale | {'item_ref':'i-other'}]):
            checked=check([pour,*unlinked],[quote(4,'i-jug',owned=True)])
            self.assertIsNone(checked['over_budget_splits'][0]['target_sale'])
            self.assertFalse(checked['same_visit_split_sales'])
        strip=row('test_water_strip',8,'i-supplier',strip_target_is_seller_goods=True,
                  water_strip_sample={'tested':'幽灵水','purity_display':'97.29%'})
        end=row('dismiss_guest',12,None)
        match=check([strip,row('buy_one',10,'i-other'),end],[quote(7,'i-supplier',owned=False)])['seller_strips'][0]
        self.assertEqual(match['quoted_before_strip'],41)
        self.assertIsNone(match['later_purchase'])
        self.assertTrue(match['visit_ended'])
        batch=row('buy_wholesale',10,None,lot_members=[{'item_ref':'i-other'},{'item_ref':'i-supplier'}])
        self.assertEqual(check([strip,batch,end],[])['seller_strips'][0]['later_purchase'],'buy_wholesale')
        self.assertEqual(check([row('buy_one',6,'i-supplier'),strip | {'strip_target_is_seller_goods':False}],
                               [quote(5,'i-supplier',owned=False)])['seller_strips'],[])

    def test_buyer_strip_before_other_bottles_quote_is_not_backfilled(self):
        visit='v-buyer'
        sample={'action':'test_water_strip','item_ref':'second','visit_ref':visit,'model_step':5,
                'decision':{'observed':{'customer':{'intent':'BUY'}}}}
        sale={'action':'sell_one','item_ref':'second','visit_ref':visit,'model_step':10,'price':40}
        def quote(step,ref):
            return ({'customer':{'visit_ref':visit},'readiness':{'negotiation_open':True},'counter':[
                {'item_ref':ref,'owned':True,'quote_state':'native_single_quote','offer':40}]},step)
        out=REPORT['negotiation_checks']([sample,sale],[quote(4,'first'),quote(6,'second')])['buyer_strips']
        self.assertEqual(out,[{'visit_ref':visit,'item_ref':'second','quoted_before_strip':None,'later_sale':40}])

    def test_obscured_single_quote_in_review_requires_native_exact_count(self):
        check=REPORT['obscured_single_quote']
        ready={'counter_goods_complete':False,'negotiation_open':True}
        def observation(label,available=True,readiness=ready):
            return {'readiness':readiness,'negotiation':{'primary':{'available':available,'label':label}}}
        self.assertEqual(check(observation('购买1物品')),'buy_one')
        self.assertEqual(check(observation('出售 1 件物品')),'sell_one')
        self.assertIsNone(check(observation('购买11物品')))
        self.assertIsNone(check(observation('购买1物品',available=False)))
        self.assertIsNone(check(observation('出售1物品',readiness=ready|{'counter_goods_complete':True})))

    def test_only_same_exact_unmodified_lot_matches_water_history(self):
        sample={'source':'actual_native_water_strip_panel','scan_sequence':1,'tested':'铁锈水','purity_display':'91.14%'}
        memo={'available':True,'historical':True,'current_measurement':False,'split_count':0,
            'scope':'same_observation_session_and_liquid_lot','evidence':sample|{'item_id':'bucket','tool_item_id':'paper'}}
        row={'item_ref':REPORT['short_item_ref']('bucket'),'water_memory':memo}
        check=REPORT['water_memory_matches']
        self.assertTrue(check(row,'paper','bucket',sample))
        self.assertFalse(check(row,'another-strip','bucket',sample))
        self.assertFalse(check(row|{'water_memory':memo|{'split_count':1}},'paper','bucket',sample))
        self.assertFalse(check(row|{'water_memory':memo|{'current_measurement':True}},'paper','bucket',sample))

    def test_embedded_observation_proves_next_step_against_local_audit(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); scope={'session_id':'native-qa','slot_id':999}
            def put(name, obj):
                file=root/name; file.parent.mkdir(parents=True,exist_ok=True)
                file.write_text(json.dumps(obj),encoding='utf-8')
            put('result.json',{'slot':999,'sessionId':'session-qa','pending':False,'finished':False,
                'observations':1,'lookups':0,'followUpObservations':2,'actions':[{'status':'verified'}]*2})
            put('control/permit.json',{'scope':scope}); put('control/new-game/00006-confirmed-scope.json',scope)
            put('control/skill-claim.json',{'scope':scope,'lease_id':'claim'}); put('control/STOP.json',{})
            events=[{'type':'session','id':'session-qa','delegationDepth':0},
                {'type':'user/message','data':{'source':{'kind':'skill-invocation','name':'pawnshop','form':'instructions'}}}]
            model=json.loads((REPO/'integrations'/'dsh'/'model-route.json').read_text(encoding='utf-8'))
            put('overlay.json',[{'id':'agent-default-model','config':model}])
            def call(step, tool, args, out):
                cid=f'call-{step}'; evt={'step':step}
                events.append({'type':'assistant/message','data':evt|{'message':{'source':model,'content':[{
                    'id':cid,'name':'mcp__pawnshop__'+tool,'arguments':json.dumps(args)}]}}})
                events.append({'type':'tool/result','data':evt|{'message':{'toolCallId':cid,'content':[{'text':json.dumps(out)}]}}})
            def observation(i, options):
                obs={'status':'observed','observation_id':f'obs-{i}','snapshot':{'day':1,'cash':100,'customer':{},'options':options,
                     'action_help':{'fill_water':'只解释当前按钮'}}}
                put(f'control/skill-audit/observe-{i}/00001-skill-observation.json',obs|{'lease_id':'claim'})
                return obs
            def option(kind):
                row={'kind':kind,'option_id':kind+':1'}
                return row|{'capacity_ml':450,'item_ref':'i-fixture-sample'} if kind=='fill_water' else row
            def action(i, kind, following):
                dispatch='act-'+str(i)*32; key=f'control/skill-audit/{dispatch}'; opt=option(kind); rid=f'native-{i}'
                args={'option_id':opt['option_id'],'observation_id':f'obs-{i}'}
                fixture=kind=='fill_water'
                operation='water.fill' if fixture else 'action.execute'
                native_args={'item_id':'visible-bottle'} if fixture else {}
                native_data={'verified':True,'fixture':'faucet','item_id':'visible-bottle'} if fixture else {}
                out={'status':'verified','native_operation':operation,'kind':kind,'dispatch_id':dispatch,
                     'receipt_id':rid,'after':{'cash':100,'volume_ml':450} if fixture else {},
                     'next':'use_new_observation','next_observation':following}
                put(key+'/00001-skill-intent.json',args|{'scope':scope,'lease_id':'claim','dispatch_id':dispatch})
                base={'request_id':rid,'operation':operation}
                put(key+'/00002-dispatch-intent.json',base|{'args':native_args,'identity':scope})
                put(key+'/00003-dispatch-receipt.json',base|{'request':{'args':native_args},'session_id':scope['session_id'],
                                                           'data':native_data})
                put(key+'/00004-dispatch-effect.json',base|{'observed':True})
                put(key+'/00005-skill-outcome.json',out)
                call(i+2,'act',args,REPORT['VIEW']['render_action'](out))
            first=observation(1,[option('fill_water')])
            view=REPORT['VIEW']
            call(1,'observe',{},view['render_observation'](first))
            call(2,'observe',{'observation_id':'obs-1','section':'action_help'},
                 view['detail'](first['snapshot'],'obs-1','action_help',None,1))
            action(1,'fill_water',observation(2,[option('call_guest')]))
            action(2,'call_guest',observation(3,[]))
            events.append({'type':'turn/end','data':{'reason':{'kind':'error','error':
                {'code':'MALFORMED_RESPONSE','message':'private-text'}}}})
            j=root/'sessions/synthetic.jsonl'; j.parent.mkdir(); j.write_text('\n'.join(json.dumps(e) for e in events),encoding='utf-8')
            review=REPORT['summarize'](root)
            self.assertEqual(review['model'],model)
            legacy=json.loads((REPO/'integrations'/'dsh'/'legacy'/'reference'/'model-route.json').read_text(encoding='utf-8'))
            put('overlay.json',[{'id':'agent-default-model','config':legacy}])
            with self.assertRaisesRegex(AssertionError,'unexpected host model route'):
                REPORT['summarize'](root)
            put('overlay.json',[{'id':'agent-default-model','config':model}])
            self.assertEqual(review['observation_detail_reads'],1)
            self.assertEqual(review['follow_up_observations'],2)
            self.assertEqual(review['actions'][0]['plumbing_source'],'faucet')
            self.assertEqual(review['terminal_error_code'],'MALFORMED_RESPONSE')
            self.assertNotIn('private-text',REPORT['markdown'](review))
            self.assertIn('历史动作无新版决策摘要',REPORT['markdown'](review))
            self.assertEqual(review['actions'][0]['next_observation_id'],review['actions'][1]['observation_id'])
            run=json.loads((root/'result.json').read_text(encoding='utf-8'))
            run['actions'][1]={'status':'completed'} # legacy DSH preview was cut
            run['followUpObservations']=1
            put('result.json',run)
            recovered=REPORT['summarize'](root)
            self.assertEqual(recovered['cli_preview_actions_recovered'],1)
            self.assertEqual(recovered['nonverified_actions'],{})
            observation(2,[])
            with self.assertRaisesRegex(AssertionError,'local observation diverged'):
                REPORT['summarize'](root)


if __name__=='__main__':
    unittest.main()
