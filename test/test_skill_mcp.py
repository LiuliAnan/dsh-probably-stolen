import json
from pathlib import Path
from types import SimpleNamespace
import asyncio
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

REPO=Path(__file__).resolve().parents[1]
from pawnshop_skill_mcp import skill_mcp as skill

CODE='0'*32
OPTION='open_shop:1'
NATIVE='a-'+'1'*20


class SkillProtocol(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.clock=0
        self.game=Mock(); self.settings=SimpleNamespace(index=self.root/'index.sqlite')
        self.scope={'session_id':'bridge-test','run_id':'fake','slot_id':999}
        self.game.client().heartbeat.return_value={**self.scope,'ready':True,'mod_version':'0.17.8'}
        self.grant={'scope':self.scope,'activation_hash':skill.digest(CODE),'transport':skill.TRANSPORT}
        owner=self.root/'water-attempts'/'999'; owner.mkdir(parents=True)
        skill.write(owner/skill.OWNER_FILE,{'test_root':str(self.root),'scope':self.scope})
        skill.write(self.root/'skill-grant.json',self.grant)
        for name,value in [('permit',{'name':'APIbridge-test-Skill-1234567890','days':1,'equipment_cap':0}),('scope_receipt',self.scope)]:
            mock=patch.object(skill,name,return_value=value);mock.start();self.addCleanup(mock.stop)
        mock=patch.object(skill,'NativeShift');self.head=mock.start().return_value;self.addCleanup(mock.stop)
        self.head.project.return_value=({'day':1},{NATIVE:{'public':{'kind':'open_shop'}}})
        self.head.dispatch.return_value={'status':'verified','kind':'open_shop','receipt_id':'native-fake'}
        self.run=self.factory()
        self.game.reset_mock()

    def factory(self):
        return skill.SkillRun(self.settings,self.root,self.game,lambda:self.clock)

    def claim(self):
        claimed=self.run.observe(activation_code=CODE)
        self.assertEqual(claimed['status'],'authorized');return claimed['lease']

    def ticket(self,lease):
        return self.run.observe(lease)['observation_id']

    def act(self,lease,ticket,option=OPTION):
        return self.run.act(lease,ticket,option,'核对可见状态',skill.DecisionSummary(alternative='无',uncertainty='无'))

    def test_no_grant_no_native_access_and_reference_only_is_safe(self):
        offline=skill.SkillRun(self.settings,game=self.game)
        self.assertEqual(offline.observe(activation_code=CODE)['status'],'reference_only')
        self.assertEqual(offline.act('x','y',OPTION,'test')['code'],'no_live_root_configured')
        self.assertEqual(self.run.observe()['code'],'skill_lease_required')
        self.assertEqual(self.run.observe(activation_code='2'*32)['code'],'invalid_activation_code')
        self.game.client.assert_not_called()
        self.head.dispatch.assert_not_called()

    def test_obsolete_host_grant_is_rejected_before_game_access(self):
        (self.root/'skill-grant.json').write_text(json.dumps(self.grant|{'transport':'dsh_native_mcp'}),encoding='utf-8')
        with self.assertRaisesRegex(skill.Review, 'invalid_skill_scope'):
            self.run.check_scope()
        result=self.run.observe(activation_code=CODE)
        self.assertEqual(result['code'],'native_observation_unavailable')
        self.game.client.assert_not_called()
        self.assertFalse((self.root/'skill-claim.json').exists())

    def test_lease_is_required_and_restart_cannot_resume(self):
        lease=self.claim(); ticket=self.ticket(lease)
        self.assertEqual(self.act('other-session',ticket)['code'],'skill_lease_required')
        self.assertEqual(self.run.observe(activation_code=CODE)['code'],'skill_grant_already_used')
        replacement=self.factory()
        self.assertEqual(replacement.observe(activation_code=CODE)['code'],'skill_grant_already_used')
        self.assertEqual(replacement.observe(lease)['code'],'skill_lease_required')
        self.head.dispatch.assert_not_called()

    def test_tickets_are_single_use_and_audit_does_not_forge_model_identity(self):
        lease=self.claim(); stale=self.ticket(lease); ticket=self.ticket(lease)
        self.assertEqual(self.act(lease,stale)['ticket_state'],'not_latest')
        missing=self.act(lease,ticket,'a-unseen')
        self.assertEqual(missing['code'],'option_not_observed_copy_latest')
        self.assertEqual(missing['available_option_ids'],[OPTION])
        action=self.run.act(lease,ticket,OPTION,f'核对可见状态：{CODE} / {lease}',
            skill.DecisionSummary(alternative=f'无{lease}',uncertainty=f'prefix{CODE}未知'))
        self.assertEqual(action['receipt_id'],'native-fake')
        self.assertEqual(action['next'],'use_new_observation')
        self.assertEqual(action['next_observation']['observation_id'],'obs-3')
        self.head.dispatch.assert_called_once()
        reused=self.act(lease,ticket)
        self.assertEqual(reused['code'],'refresh_observation_required')
        self.assertEqual(reused['ticket_state'],'consumed')
        self.assertEqual(reused['next'],'observe_with_lease')
        evidence=''.join(f.read_text(encoding='utf-8') for f in self.root.glob('skill-audit/**/*.json'))
        self.assertNotIn(lease,evidence);self.assertNotIn(CODE,evidence)
        self.assertNotIn('session_id":"session-',evidence);self.assertIn(skill.TRANSPORT,evidence)

    def test_detail_never_refreshes_or_extends_ticket_and_stays_local(self):
        lease=self.claim()
        ref='i-'+'1'*12
        self.head.project.return_value[0]['inventory']=[{'item_ref':ref,'label':'sample','visible_tooltip':'native detail'}]
        seen=self.run.observe(lease)
        obs=seen['observation_id']
        ticket=self.run.ticket
        self.game.reset_mock()
        result=self.run.inspect_observation(lease,obs,'inventory',ref)
        self.assertEqual((result['status'],result['observation_id']),('observation_detail',obs))
        self.assertEqual(result['value'][0]['visible_tooltip'],'native detail')
        self.assertIs(self.run.ticket,ticket)
        self.assertEqual(self.run.inspect_observation('bad',obs,'inventory',ref)['code'],'skill_lease_required')
        self.assertEqual(self.run.inspect_observation(lease,'obs-99','inventory',ref)['code'],'observation_detail_ticket_stale')
        self.clock=91
        self.assertEqual(self.run.inspect_observation(lease,obs,'inventory',ref)['code'],'observation_detail_ticket_stale')
        self.game.client.assert_not_called()

    def test_action_help_only_labels_current_choices_and_does_not_authorize(self):
        lease=self.claim()
        opened=self.run.observe(lease)
        self.assertEqual(set(opened['snapshot']['action_help']),{'open_shop'})
        unknown=self.act(lease,opened['observation_id'],'finish_night:1')
        self.assertEqual(unknown['code'],'option_not_observed_copy_latest')
        self.head.project.side_effect=[self.head.project.return_value,
            ({'day':1},{'new':{'public':{'kind':'call_guest'}}})]
        out=self.act(lease,opened['observation_id'])
        self.assertEqual(set(out['next_observation']['snapshot']['action_help']),{'call_guest'})
        self.assertIn('不代表',out['next_observation']['snapshot']['action_help']['call_guest'])
        self.head.dispatch.assert_called_once()

    def test_follow_up_failure_preserves_verified_receipt_without_act_retry(self):
        lease=self.claim(); ticket=self.ticket(lease)
        row=({'day':1},{NATIVE:{'public':{'kind':'open_shop'}}})
        self.head.project.side_effect=[row,skill.Review('post-commit read failed')]
        out=self.act(lease,ticket)
        self.assertEqual(out['status'],'verified')
        self.assertEqual(out['next'],'observe_with_lease')
        self.assertNotIn('next_observation',out)
        self.assertEqual(self.act(lease,ticket)['ticket_state'],'consumed')
        self.head.dispatch.assert_called_once()
        self.assertFalse((self.root/'pending').exists())

    def test_follow_up_receives_new_options_from_native_state_not_the_old_ticket(self):
        lease=self.claim(); old=self.ticket(lease)
        open_=({'day':1},{NATIVE:{'public':{'kind':'open_shop'}}})
        next_=({'day':1},{'a-2':{'public':{'kind':'call_guest'}}})
        self.head.project.side_effect=[open_,next_]
        out=self.act(lease,old)
        nxt=out['next_observation']
        self.assertEqual(nxt['snapshot']['options'],[{'kind':'call_guest','option_id':'call_guest:1'}])
        self.assertNotEqual(old,nxt['observation_id'])
        self.assertEqual(self.act(lease,old,'call_guest:1')['ticket_state'],'consumed')
        self.head.dispatch.assert_called_once()

    def test_panel_open_cannot_return_and_close_receipt_shows_return_option(self):
        lease=self.claim(); ref='i-'+'a'*12
        def scene(panel):
            snap={'day':1,'readiness':{'negotiation_open':panel},'counter':[]}
            ops=({'close':{'public':{'kind':'close_trade'}},'buy':{'public':{'kind':'buy_one','item_ref':ref}}} if panel
                 else {'return':{'public':{'kind':'return_item','item_ref':ref}}})
            return snap,ops
        self.head.project.return_value=scene(True)
        ticket=self.ticket(lease)
        refused=self.act(lease,ticket,'return_item:1')
        self.assertEqual(refused['available_option_ids'],['close_trade:1','buy_one:1'])
        self.head.dispatch.assert_not_called()
        self.head.project.side_effect=[scene(True),scene(False),scene(False),({'day':1},{})]
        self.head.dispatch.side_effect=[{'status':'verified','kind':'close_trade','receipt_id':'native-close'},
            {'status':'verified','kind':'return_item','receipt_id':'native-return'}]
        fresh=self.act(lease,ticket,'close_trade:1')['next_observation']
        self.assertEqual(fresh['snapshot']['options'][0]['option_id'],'return_item:1')
        self.assertEqual(self.act(lease,fresh['observation_id'],'return_item:1')['receipt_id'],'native-return')
        self.assertEqual(self.head.dispatch.call_count,2)

    def test_staging_gate_identifies_exact_back_item_when_replacing_a_sale_candidate(self):
        lease=self.claim(); front='i-'+'a'*12; back='i-'+'b'*12
        snap={'day':1,'readiness':{'negotiation_open':False},'counter':[
            {'item_ref':front,'owned':True,'side':'front','label':'报纸'},
            {'item_ref':back,'owned':True,'side':'back','label':'瓶装水（大）'}]}
        self.head.project.return_value=(snap,{'old':{'public':{'kind':'stow_owned','item_ref':front}},
                                               'blocking':{'public':{'kind':'stow_owned','item_ref':back}}})
        seen=self.run.observe(lease)
        self.assertEqual(seen['snapshot']['staging_gate'],{'state':'back_occupied',
            'back_items':[{'item_ref':back,'label':'瓶装水（大）'}],'visible_clear_controls':['stow_owned:2']})
        denied=self.act(lease,seen['observation_id'],'present_for_sale:13')
        self.assertEqual(denied['staging_gate']['visible_clear_controls'],['stow_owned:2'])
        self.head.dispatch.assert_not_called()

    def test_external_stop_during_verified_action_skips_follow_up_read(self):
        lease=self.claim(); ticket=self.ticket(lease)
        self.head.project.reset_mock()
        def finish(_):
            skill.stop(self.root)
            return {'status':'verified','kind':'open_shop','receipt_id':'native-fake'}
        self.head.dispatch.side_effect=finish
        out=self.act(lease,ticket)
        self.assertEqual((out['status'],out['next']),('verified','stop'))
        self.assertNotIn('next_observation',out)
        self.head.project.assert_called_once_with(preflight=True)

    def test_working_capital_combines_direct_and_unrecovered_open_lots(self):
        self.run.purchase_costs={'single':35}
        self.run.wholesale_lots=[{'paid':154,'received':49,'remaining':{'first'}},
                                 {'paid':20,'received':22,'remaining':{'second'}},
                                 {'paid':45,'received':40,'remaining':set()}]
        snap={}
        self.run.attach_trade_facts(snap)
        capital=snap['working_capital']
        self.assertEqual(capital['cash_tied_in_verified_purchases'],35)
        self.assertEqual(capital['combined_unrecovered_cash'],140)
        self.assertEqual(len(capital['wholesale_lots_open']),2)

    def test_purchase_cost_follows_exact_item_and_never_overrides_model(self):
        ref='i-'+'a'*12; other='i-'+'b'*12
        def water(ref,price=None,owned=False):
            return {'item_ref':ref,'label':'同款水','owned':owned,'offer':price,
                    'quote_state':'native_single_quote' if price is not None else 'front_no_single_quote'}
        lease=self.claim()
        self.head.project.return_value=({'day':1,'counter':[water(ref,35),water(other)],'customer':{'visit_ref':'v-supplier'}},
            {NATIVE:{'public':{'kind':'buy_one','item_ref':ref,'price':35}}})
        ticket=self.ticket(lease)
        after=({'day':1,'inventory':[water(ref,owned=True),water(other,owned=True)]}, {})
        self.head.project.side_effect=[self.head.project.return_value,after]
        self.head.dispatch.return_value={'status':'verified','kind':'buy_one','receipt_id':'r',
            'after':{'cash_before':100,'cash_after':65,'price':35}}
        out=self.act(lease,ticket,'buy_one:1')
        one,two=out['next_observation']['snapshot']['inventory']
        self.assertEqual(one['verified_purchase_cost'],35)
        self.assertNotIn('verified_purchase_cost',two)
        self.assertEqual(out['next_observation']['snapshot']['working_capital'],
                         {'verified_unsold_items':1,'cash_tied_in_verified_purchases':35})
        self.head.project.side_effect=None
        self.head.project.return_value=({'day':1,'counter':[water(ref,30,True),water(other)],'customer':{'visit_ref':'v-buyer'}},
            {NATIVE:{'public':{'kind':'sell_one','item_ref':ref,'price':30}}})
        snap=self.run.observe(lease)['snapshot']
        self.assertEqual(snap['counter'][0]['quoted_less_purchase_cost'],-5)
        self.assertEqual(snap['counter'][1]['price_evidence']['state'],'unquoted')
        self.assertEqual(snap['options'][0]['kind'],'sell_one')
        self.head.dispatch.assert_called_once()

    def test_water_lab_preserves_only_the_exact_bottle_quote_in_the_same_visit(self):
        quoted,unquoted='i-quoted','i-same-label-but-other-bottle'
        self.run.record_offers({'customer':{'visit_ref':'v-seller'},'counter':[
            {'item_ref':quoted,'offer':32,'quote_state':'native_single_quote'}]})
        def lab(visit):
            snap={'customer':{'visit_ref':visit},'water_lab':{'candidates':[
                {'item_ref':r,'owned':False,'label':'瓶装水（标准）'} for r in (quoted,unquoted)]}}
            self.run.record_offers(snap)
            self.run.attach_trade_facts(snap)
            return [row['price_evidence'] for row in snap['water_lab']['candidates']]
        first,second=lab('v-seller')
        self.assertEqual(first,{'state':'prior_only','current_native_price':None,'last_seen_same_visit_price':32})
        self.assertEqual(second,{'state':'unquoted','current_native_price':None,'last_seen_same_visit_price':None})
        self.assertEqual(lab('v-different-seller'),[second,second])

    def test_opening_protection_requires_verified_original_report_line(self):
        line='-新开张的店铺暂时不会遭贼，保护期还剩3晚。'
        result=skill.morning_opening_protection({'day':2,'night_report':[line]})
        self.assertEqual(result,{'source':'verified_native_morning_report','report_day':2,'remaining_nights':3})
        self.assertIsNone(skill.morning_opening_protection({'day':2,'night_report':['保险已生效', '保护期新闻']}))
        self.assertIsNone(skill.morning_opening_protection({'day':2,'night_report':[line,line]}))

    def test_missing_decision_is_logged_and_does_not_dispatch(self):
        lease=self.claim(); ticket=self.ticket(lease)
        self.assertEqual(ticket,'obs-1')
        self.assertEqual(self.run.act(lease,ticket,OPTION,'没有摘要')['code'],'public_decision_summary_required')
        self.head.dispatch.assert_not_called()
        guard,=self.root.glob('skill-audit/**/*-skill-rejection.json')
        rejected=json.loads(guard.read_text(encoding='utf-8'))
        self.assertEqual(rejected['current_observation_id'],ticket)
        self.assertEqual(rejected['option_id'],OPTION)
        self.assertNotIn('没有摘要',str(rejected))
        self.assertEqual(self.act(lease,ticket)['status'],'verified')

    def test_decision_evidence_distinguishes_front_value_prior_quote_and_sources(self):
        lease=self.claim()
        ref='i-'+'a'*12
        front={'item_ref':ref,'owned':False,'side':'front','label':'瓶装水','offer':None,
               'quote_state':'front_no_single_quote','visible_tooltip':'预估价值：50',
               'water_appearance':{'available':True,'assessment':'no_obvious_discoloration','declared_label':'优质水'}}
        actual=front|{'side':'back','offer':41,'quote_state':'native_single_quote'}
        def snapshot(visit,item):
            return {'day':1,'cash':100,'customer':{'visit_ref':visit},'counter':[item]}
        choice={NATIVE:{'public':{'kind':'return_item','item_ref':ref}}}
        self.head.project.return_value=(snapshot('v-one',actual),choice)
        self.ticket(lease)
        self.head.project.return_value=(snapshot('v-one',front),choice)
        ticket=self.ticket(lease)
        self.run.remember_sources([{'id':'water:quality'}])
        note=skill.DecisionSummary(alternative='暂不买',uncertainty='品质未测试',sources=['water:quality','invented'],
            deferred_items=[skill.DeferredItem(item_ref=ref,reason=f'品质未测试 {CODE}'),
                            skill.DeferredItem(item_ref='i-'+'b'*12,reason='不在当前柜台')])
        def submit(ticket):
            action=self.run.act(lease,ticket,'return_item:1','先核对可见货品',note)
            f,=(self.root/'skill-audit'/action['dispatch_id']).glob('*-skill-intent.json')
            return json.loads(f.read_text(encoding='utf-8'))['decision']
        recorded=submit(ticket)
        model=recorded['model_summary']; deferred,=model['deferred_items']
        self.assertEqual(deferred['prior_same_visit_offer'],41)
        self.assertEqual(deferred['visible']['price_evidence']['state'],'prior_only')
        self.assertIsNone(deferred['visible']['native_offer'])
        self.assertEqual(deferred['visible']['visible_trade_evidence'],{
            'tooltip_estimated_value':50,'same_batch_reading':None,'same_batch_split_count':None})
        self.assertEqual(deferred['visible']['declared_grade'],'优质水')
        self.assertFalse(deferred['visible']['same_batch_sample_available'])
        self.assertNotIn(CODE,deferred['model_reason'])
        self.assertEqual(model['source_ids'],['water:quality'])
        self.assertEqual(model['unmatched_source_count'],1)
        self.assertEqual(model['unmatched_item_count'],1)
        self.head.project.return_value=(snapshot('v-two',front),choice)
        model=submit(self.ticket(lease))['model_summary']
        self.assertIsNone(model['deferred_items'][0]['prior_same_visit_offer'])
        self.assertEqual(model['deferred_items'][0]['visible']['price_evidence']['state'],'unquoted')

    def test_replay_same_seller_only_quoted_bottle_has_same_visit_price(self):
        # 427 observation: a real 89 quote, followed by three separate 750 mL tooltips.
        visit={'visit_ref':'v-same'}
        observed={'customer':visit,'counter':[{'item_ref':'big','offer':89,'quote_state':'native_single_quote'}]}
        self.run.record_offers(observed)
        unseen=[{'item_ref':ref,'offer':None,'quote_state':'front_no_single_quote','owned':False,
                 'visible_tooltip':f'<color=#123456>预估价值：{estimate}，基础价值：35</color>',
                 'water_memory':{'available':False}}
                for ref,estimate in [('ghost',25),('rust',12),('premium',50)]]
        snapshot={'customer':visit,'counter':unseen}
        self.run.record_offers(snapshot)
        self.run.attach_trade_facts(snapshot)
        for bottle,estimate in zip(unseen,(25,12,50)):
            self.assertEqual(bottle['price_evidence'],{'state':'unquoted',
                'current_native_price':None,'last_seen_same_visit_price':None})
            self.assertEqual(bottle['visible_trade_evidence']['tooltip_estimated_value'],estimate)
            self.assertIsNone(bottle['visible_trade_evidence']['same_batch_reading'])
        self.assertEqual(self.run.visit_offers,{'big':89})

    def test_opening_plan_requires_verified_visible_target_before_dispatch_and_keeps_ticket(self):
        lease=self.claim(); ref='i-'+'a'*12
        self.run.purchase_costs[ref]=10
        self.head.project.return_value=({'day':1,'day_limit':1,'inventory':[
            {'item_ref':ref,'label':'咖啡因药片','storage_group':'stock'},
            {'item_ref':'i-'+'b'*12,'label':'基础水','storage_group':'showcase'}],
            'showcase':{'customer_information':[]}}, {NATIVE:{'public':{'kind':'open_shop'}}})
        seen=self.run.observe(lease)
        ticket=seen['observation_id']
        self.assertEqual(seen['snapshot']['opening_stock'],[{'item_ref':ref,'label':'咖啡因药片',
            'location':'stock','verified_purchase_cost':10}])
        self.assertEqual(self.act(lease,ticket)['code'],'opening_plan_required_or_invalid')
        note=skill.DecisionSummary(alternative='改做药片专场',uncertainty='没读到预览')
        def apply(timing,target,day=None):
            note.opening_plan=skill.OpeningPlan(priority_category='水',item_ref=target,timing=timing,
                target_day=day,condition='只遇到确实有药片需求才拿去询价')
            return self.run.act(lease,ticket,OPTION,'比较两类真实回款',note)
        for args in [('today_display',ref),('today_matching_customer','i-'+'b'*12),('later_opening',ref,2)]:
            self.assertEqual(apply(*args)['code'],'opening_plan_required_or_invalid')
        self.head.dispatch.assert_not_called()
        self.assertFalse((self.root/'pending').exists())
        out=apply('today_matching_customer',ref)
        self.assertEqual(out['status'],'verified')
        self.head.dispatch.assert_called_once()
        intent,=(self.root/'skill-audit'/out['dispatch_id']).glob('*-skill-intent.json')
        decision=json.loads(intent.read_text(encoding='utf-8'))['decision']
        self.assertEqual(decision['opening_plan']['timing'],'today_matching_customer')
        self.assertEqual(decision['opening_context']['forecast_state'],'not_visible_or_no_text')
        self.assertEqual(decision['opening_context']['showcase_items'][0]['label'],'基础水')

    def test_nested_public_reason_accepted_but_conflicting_reasons_do_not_dispatch(self):
        lease=self.claim(); ticket=self.ticket(lease)
        note=skill.DecisionSummary(alternative='无',uncertainty='无',reason='说明这一步做什么')
        conflict=self.run.act(lease,ticket,OPTION,'另一个不一致的理由',note)
        self.assertEqual(conflict['code'],'conflicting_public_reason')
        self.head.dispatch.assert_not_called()
        self.assertEqual(self.run.act(lease,ticket,OPTION,None,note)['status'],'verified')
        self.head.dispatch.assert_called_once()

    def test_unquoted_water_dismissal_requires_supported_review_without_spending_ticket(self):
        lease=self.claim(); ref='i-'+'c'*12
        self.run.seen_trade_panels.add('visit-test')
        snap={'day':1,'cash':350,'customer':{'intent':'SELL','visit_ref':'visit-test','greeting_started':True},
              'readiness':{},'counter':[{'item_ref':ref,'label':'瓶装水（标准）','owned':False,'count':1,
                                        'visible_tooltip':'[水]\n750 ml / 750 ml'}]}
        self.head.project.return_value=(snap,{NATIVE:{'public':{'kind':'dismiss_guest'}},
            'n-stage':{'public':{'kind':'stage_for_quote','item_ref':ref}}})
        self.head.dispatch.return_value={'status':'verified','kind':'dismiss_guest','receipt_id':'native-fake'}
        seen=self.run.observe(lease)
        ticket=seen['observation_id']
        note=skill.DecisionSummary(alternative='询单瓶',uncertainty='未测')
        def dismiss():
            return self.run.act(lease,ticket,'dismiss_guest:1','比较原料与能力',note)
        denied=dismiss()
        self.assertEqual(denied['code'],'supplier_water_review_required')
        self.assertEqual(denied['missing_item_refs'],[ref])
        note.deferred_items=[skill.DeferredItem(item_ref=ref,reason='声称毛利薄',water_basis='single_price',
            evidence_key='single_price',depends_on_price=True)]
        self.assertEqual(dismiss()['code'],'supplier_water_review_required')
        note.deferred_items=[skill.DeferredItem(item_ref=ref,reason='估值134，未测，称利润薄',water_basis='specific_quality_risk',
            evidence_key='water_visible_discoloration',depends_on_price=False)]
        blocked=dismiss()
        self.assertEqual(blocked['code'],'supplier_water_review_required')
        self.assertEqual(blocked['review_evidence'],{ref:[]})
        self.head.dispatch.assert_not_called()
        self.assertFalse((self.root/'pending').exists())
        # Model has now legitimately seen a native quote for this exact candidate.
        self.run.offer_visit=snap['customer']['visit_ref']
        self.run.visit_offers={ref:52}
        ticket=self.run.observe(lease)['observation_id']
        note.deferred_items=[skill.DeferredItem(item_ref=ref,reason='按同件报价比较成本，决定不买',water_basis='single_price',
            evidence_key='single_price',depends_on_price=True)]
        out=dismiss()
        self.assertEqual(out['status'],'verified')
        self.head.dispatch.assert_called_once()

    def test_ticket_ttl_and_preflight_rechecks_option(self):
        lease=self.claim();ticket=self.ticket(lease);self.clock=90
        self.assertEqual(self.act(lease,ticket)['ticket_state'],'expired')
        ticket=self.ticket(lease)
        self.head.project.return_value=({'day':1},{})
        self.assertEqual(self.act(lease,ticket)['code'],'option_changed_refresh')
        self.assertFalse((self.root/'pending').exists())
        self.head.dispatch.assert_not_called()

    def test_preflight_change_refreshes_read_only_without_executing_original_intent(self):
        lease=self.claim(); obs=self.ticket(lease)
        changed=({'day':1},{'fresh':{'public':{'kind':'close_trade'}}})
        self.head.project.side_effect=[changed,changed]
        out=self.act(lease,obs)
        self.assertEqual(out['status'],'rejected_no_dispatch')
        self.assertEqual(out['code'],'option_changed_refresh')
        self.assertEqual(out['next_observation']['snapshot']['options'][0]['option_id'],'close_trade:1')
        self.head.dispatch.assert_not_called()
        self.assertFalse((self.root/'pending').exists())

    def test_stop_during_preflight_never_enters_native_callback(self):
        lease=self.claim(); ticket=self.ticket(lease)
        def read_again(*,preflight):
            skill.stop(self.root)
            return {'day':1},{NATIVE:object()}
        self.head.project.side_effect=read_again
        self.assertEqual(self.act(lease,ticket)['code'],'run_frozen')
        self.head.dispatch.assert_not_called()

    def test_unknown_native_outcome_freezes_and_cannot_be_retried(self):
        lease=self.claim();ticket=self.ticket(lease)
        self.head.dispatch.side_effect=skill.Review('unknown bridge outcome')
        self.assertEqual(self.act(lease,ticket)['status'],'unknown_after_dispatch')
        self.assertTrue((self.root/'pending'/'intent.json').exists())
        result,=self.root.glob('skill-audit/**/*-skill-outcome.json')
        self.assertEqual(json.loads(result.read_text(encoding='utf-8'))['status'],'unknown_after_dispatch')
        self.assertEqual(self.run.observe(lease)['code'],'run_frozen')
        self.assertEqual(self.act(lease,ticket)['code'],'run_frozen')
        self.head.dispatch.assert_called_once()

    def test_dismissal_requires_observed_current_visit_trade_panel(self):
        p=self.run
        visitor={'visit_ref':'v-one','intent':'SELL','arrived':True,'greeting_started':True}
        snap={'customer':visitor,'readiness':{'wait_reason':'ready','counter_goods_complete':True,'negotiation_open':False}}
        options={NATIVE:{'public':{'kind':'dismiss_guest'}}}
        self.assertFalse(p.visit_options(snap,options,remember=True))
        self.assertFalse(visitor['trade_panel_observed'])
        snap['readiness']['negotiation_open']=True
        snap['negotiation']={}
        self.assertFalse(p.visit_options(snap,options))  # preflight is not a model observation
        self.assertTrue(p.visit_options(snap,options,remember=True))
        self.assertTrue(visitor['trade_panel_observed'])
        snap['readiness']['negotiation_open']=False
        visitor['visit_ref']='v-two'
        self.assertFalse(p.visit_options(snap,options,remember=True))

    def test_short_alias_cannot_retarget_a_different_native_action(self):
        lease=self.claim();ticket=self.ticket(lease)
        self.head.project.return_value=({'day':1},{'a-different':{'public':{'kind':'open_shop'}}})
        self.assertEqual(self.act(lease,ticket)['code'],'option_changed_refresh')
        self.head.dispatch.assert_not_called()
        ticket=self.ticket(lease)
        self.assertEqual(self.act(lease,ticket)['status'],'verified')
        self.head.dispatch.assert_called_with({'public':{'kind':'open_shop'}})

    def test_non_verified_outcome_keeps_the_intent_locked(self):
        lease=self.claim();ticket=self.ticket(lease)
        self.head.dispatch.return_value={'status':'inconclusive'}
        self.assertEqual(self.act(lease,ticket)['status'],'unknown_after_dispatch')
        self.assertTrue((self.root/'pending'/'intent.json').exists())
        self.head.dispatch.assert_called_once()

    def test_successful_night_receipt_stops_future_actions(self):
        lease=self.claim();ticket=self.ticket(lease)
        self.head.dispatch.return_value={'status':'verified','kind':'finish_night','receipt_id':'native-fake','after':{'day':2}}
        self.assertEqual(self.act(lease,ticket)['status'],'verified')
        self.assertTrue((self.root/'skill-finished.json').exists())
        self.assertEqual(self.run.observe(lease)['code'],'run_frozen')


    def test_verified_buyout_stops_at_ending_not_a_forged_morning(self):
        self.head.project.return_value=({'day':1},{NATIVE:{'public':{'kind':'buy_property','price':12000}}})
        self.head.dispatch.return_value={'status':'verified','kind':'buy_property','receipt_id':'buyout-1','after':{'ending_id':'buyout'}}
        lease=self.claim(); ticket=self.ticket(lease)
        self.assertEqual(self.act(lease,ticket,'buy_property:1')['next'],'stop')
        self.assertTrue((self.root/'skill-ending.json').exists())
        self.assertFalse((self.root/'skill-finished.json').exists())
        self.assertEqual(self.run.observe(lease)['code'],'run_frozen')
        self.head.dispatch.assert_called_once()

    def test_two_explicitly_authorized_days_only_final_night_freezes(self):
        self.grant['day_limit']=2
        (self.root/'skill-grant.json').write_text(json.dumps(self.grant),encoding='utf-8')
        allowed={'name':'APIbridge-test-Skill-1234567890','days':2,'equipment_cap':0}
        with patch.object(skill,'permit',return_value=allowed):
            lease=self.claim()
            night={NATIVE:{'public':{'kind':'finish_night'}}}
            self.head.project.return_value=({'day':1},night)
            token=self.ticket(lease)
            self.head.project.side_effect=[({'day':1},night),({'day':2,'night_report_open':True},{})]
            self.head.dispatch.return_value={'status':'verified','kind':'finish_night','receipt_id':'night1','after':{'day':2}}
            first=self.act(lease,token,'finish_night:1')
            self.assertEqual(first['next_observation']['snapshot']['day'],2)
            self.assertFalse((self.root/'skill-finished.json').exists())
            self.head.project.side_effect=None
            self.head.project.return_value=({'day':2},night)
            token=self.ticket(lease)
            self.head.dispatch.return_value={'status':'verified','kind':'finish_night','receipt_id':'night2','after':{'day':3}}
            self.assertEqual(self.act(lease,token,'finish_night:1')['next'],'stop')
            self.assertEqual(skill.read(self.root/'skill-finished.json')['after']['day'],3)
            self.assertEqual(self.run.observe(lease)['code'],'run_frozen')

    def test_operator_day_limit_is_bound_to_grant(self):
        forged={'name':'APIbridge-test-Skill-1234567890','days':2,'equipment_cap':0}
        with patch.object(skill,'permit',return_value=forged):
            self.assertEqual(self.run.observe(activation_code=CODE)['code'],'native_observation_unavailable')
        self.game.client.assert_not_called()


class StartupGate(unittest.TestCase):
    def test_wait_only_during_known_startup_and_rejects_existing_run(self):
        client=Mock()
        menu={'scene':'EmporiumMenu','mod_version':'0.17.8','developer_enabled':True}
        client.heartbeat.side_effect=[RuntimeError(skill.MENU_STARTING[0]),menu]
        with patch.object(skill,'sleep') as wait:
            skill.await_idle_menu(client,45)
            wait.assert_called_once()
        client.call.assert_not_called()
        for hb in (menu|{'ready':True},menu|{'load_dialog':{'open':True}},menu|{'native_dev_mode':True}):
            client.heartbeat.side_effect=None
            client.heartbeat.return_value=hb
            with self.assertRaises(skill.Review):
                skill.await_idle_menu(client,0)
        client.call.assert_not_called()


class StdioSkill(unittest.TestCase):
    def test_reference_only_stdio_exposes_only_expected_tools(self):
        def payload(result):
            self.assertFalse(result.isError, result.content)
            if result.structuredContent is not None:
                return result.structuredContent
            return json.loads(next(block.text for block in result.content if block.type=='text'))

        async def check(config):
            params=StdioServerParameters(command=sys.executable,args=['-I','-X','utf8','-m','pawnshop_skill_mcp.skill_mcp','serve','--config',str(config),'--rag-index',str(config.parent/'absent-rag.sqlite')],cwd=str(config.parent))
            async with stdio_client(params) as (read,write):
                async with ClientSession(read,write) as client:
                    await client.initialize()
                    tools={t.name:t for t in (await client.list_tools()).tools}
                    self.assertEqual(set(tools),{'lookup','observe','act'})
                    self.assertTrue(tools['lookup'].annotations.readOnlyHint)
                    self.assertFalse(tools['act'].annotations.readOnlyHint)
                    schema=tools['act'].inputSchema
                    self.assertNotIn('$ref',json.dumps(schema))
                    self.assertNotIn('$defs',schema)
                    note=next(row for row in schema['properties']['decision']['anyOf'] if row['type']=='object')
                    self.assertFalse(note['additionalProperties'])
                    self.assertEqual(set(note['required']),{'alternative','uncertainty'})
                    deferred=note['properties']['deferred_items']['items']
                    self.assertIn('evidence_key',deferred['properties'])
                    self.assertIn('depends_on_price',deferred['properties'])
                    knowledge=await client.call_tool('lookup',{'query':'清洁服务','kind':'rules','topic':'night'})
                    self.assertIn('shop:night-cleaning',str(payload(knowledge)))
                    guide=payload(await client.call_tool('lookup',{'query':'guide-v1.2:p9-12-source','kind':'section'}))['sources'][0]
                    self.assertEqual((guide['page_start'],guide['page_end']),(9,12))
                    self.assertEqual(guide['authority'],'guide_rev116_not_current_observation')
                    self.assertIn('api:stage_for_quote',guide['references'])
                    endpoint=payload(await client.call_tool('lookup',{'query':'api:stage_for_quote','kind':'section'}))['sources'][0]
                    self.assertEqual(endpoint['bridge_operation'],'trade.stage')
                    self.assertIn('不付款',endpoint['conditions'][0])
                    self.assertNotIn('option_id',endpoint)
                    price=payload(await client.call_tool('lookup',{'query':'香烟','scope':'prices'}))['sources'][0]
                    self.assertEqual(price['name'],'一包海明威香烟')
                    self.assertIs(type(price['base_value']),int)
                    self.assertTrue(price['id'].startswith('price:'))
                    missing=payload(await client.call_tool('lookup',{'query':'api:developer.console.execute','kind':'section'}))
                    self.assertNotEqual(missing['status'],'reference')
                    sem=payload(await client.call_tool('lookup',{'query':'设备没把钱转入钱包','kind':'semantic','scope':'api'}))
                    self.assertEqual((sem['status'],sem['retrieval']['vector']),('reference_unavailable','index_missing'))
                    self.assertEqual(sem['sources'],[])
                    matched=payload(await client.call_tool('lookup',{'query':'清洁服务','kind':'search'}))
                    self.assertEqual(matched['retrieval']['mode'],'legacy_lexical')
                    self.assertIn('shop:night-cleaning',str(matched))
                    viewed=await client.call_tool('observe')
                    self.assertEqual(payload(viewed)['status'],'reference_only')
                    detail=await client.call_tool('observe',{'lease':'fake','observation_id':'obs-1','section':'counter'})
                    self.assertEqual(payload(detail)['status'],'reference_only')
                    invalid=await client.call_tool('observe',{'activation_code':'fake','observation_id':'obs-1','section':'counter'})
                    self.assertEqual(payload(invalid)['code'],'invalid_observation_detail')
                    result=await client.call_tool('act',{'lease':'fake','observation_id':'fake','option_id':'fake','reason':'no'})
                    self.assertEqual(payload(result)['code'],'no_live_root_configured')
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp); config=base/'offline.json'
            config.write_text(json.dumps({'wiki':str(base),'index':str(base/'index.sqlite')}),encoding='utf-8')
            asyncio.run(check(config))


    def test_cold_vector_query_over_stdio_with_local_assets(self):
        from pawnshop_skill_mcp.rag import MODEL_REPO, MODEL_REVISION, MODEL_FILES
        rag_index=REPO/'.local'/'rag'/'index.sqlite'
        model_cache=REPO/'.local'/'rag-model'
        snapshot=model_cache/('models--'+MODEL_REPO.replace('/', '--'))/'snapshots'/MODEL_REVISION
        if not rag_index.is_file() or not all((snapshot/file).is_file() for file in MODEL_FILES):
            self.skipTest('Build the optional local RAG to check Windows stdio cold-start')

        async def check(config):
            params=StdioServerParameters(command=sys.executable,args=['-I','-X','utf8','-m','pawnshop_skill_mcp.skill_mcp',
                                                                      'serve','--config',str(config),'--rag-index',str(rag_index),
                                                                      '--rag-model-cache',str(model_cache)],cwd=str(config.parent))
            async with stdio_client(params) as (read,write):
                async with ClientSession(read,write) as client:
                    await client.initialize()
                    # Wait until the transport is reading; the cold bug occurred after a normal section lookup.
                    for args in ({'query':'guide-v1.2:index','kind':'section'},
                                 {'query':'水商开局 幽灵水 铁锈水 原料 分装 净化 试纸','kind':'search','scope':'guide'},
                                 {'query':'刚营业时如何处理颜色和标签不一致的开局水','kind':'semantic','scope':'guide'}):
                        result=await client.call_tool('lookup',args)
                        self.assertFalse(result.isError)
                        if args['kind']!='section':
                            body=result.structuredContent or json.loads(result.content[0].text)
                            self.assertEqual(body['retrieval']['vector'],'used')
                            self.assertTrue(any('vector' in row['matched_by'] for row in body['sources']))
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp); config=base/'offline.json'
            config.write_text(json.dumps({'wiki':str(base),'index':str(base/'index.sqlite')}),encoding='utf-8')
            asyncio.run(asyncio.wait_for(check(config),15))


if __name__=='__main__': unittest.main()
