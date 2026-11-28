import json
from pathlib import Path
from runpy import run_path
import tempfile
import unittest


REPO=Path(__file__).resolve().parents[1]
REPORT=run_path(str(REPO/'scripts'/'verify-native-skill.py'))


class SkillReview(unittest.TestCase):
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
            model=json.loads((REPO/'reference'/'model-route.json').read_text(encoding='utf-8'))
            def call(step, tool, args, out):
                cid=f'call-{step}'; evt={'step':step}
                events.append({'type':'assistant/message','data':evt|{'message':{'source':model,'content':[{
                    'id':cid,'name':'mcp__pawnshop__'+tool,'arguments':json.dumps(args)}]}}})
                events.append({'type':'tool/result','data':evt|{'message':{'toolCallId':cid,'content':[{'text':json.dumps(out)}]}}})
            def observation(i, options):
                obs={'status':'observed','observation_id':f'obs-{i}','snapshot':{'day':1,'cash':100,'customer':{},'options':options}}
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
                call(i+1,'act',args,out)
            call(1,'observe',{},observation(1,[option('fill_water')]))
            action(1,'fill_water',observation(2,[option('call_guest')]))
            action(2,'call_guest',observation(3,[]))
            events.append({'type':'turn/end','data':{'reason':{'kind':'error','error':
                {'code':'MALFORMED_RESPONSE','message':'private-text'}}}})
            j=root/'sessions/synthetic.jsonl'; j.parent.mkdir(); j.write_text('\n'.join(json.dumps(e) for e in events),encoding='utf-8')
            review=REPORT['summarize'](root)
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
