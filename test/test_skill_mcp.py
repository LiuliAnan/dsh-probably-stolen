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
sys.path.insert(0,str(REPO/'bridge'))
import skill_mcp as skill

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
        skill.write(owner/'dsh-owner.json',{'test_root':str(self.root),'scope':self.scope})
        skill.write(self.root/'skill-grant.json',self.grant)
        for name,value in [('permit',{'name':'APIbridge-test-DSH-Skill-1234567890','days':1,'equipment_cap':0}),('scope_receipt',self.scope)]:
            mock=patch.object(skill,name,return_value=value);mock.start();self.addCleanup(mock.stop)
        mock=patch.object(skill,'ModelShift');self.head=mock.start().return_value;self.addCleanup(mock.stop)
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
        allowed={'name':'APIbridge-test-DSH-Skill-1234567890','days':2,'equipment_cap':0}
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
        forged={'name':'APIbridge-test-DSH-Skill-1234567890','days':2,'equipment_cap':0}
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
            params=StdioServerParameters(command=sys.executable,args=['-I','-X','utf8',str(REPO/'bridge'/'skill_mcp.py'),'serve','--config',str(config)])
            async with stdio_client(params) as (read,write):
                async with ClientSession(read,write) as client:
                    await client.initialize()
                    tools={t.name:t for t in (await client.list_tools()).tools}
                    self.assertEqual(set(tools),{'lookup','observe','act'})
                    self.assertTrue(tools['lookup'].annotations.readOnlyHint)
                    self.assertFalse(tools['act'].annotations.readOnlyHint)
                    knowledge=await client.call_tool('lookup',{'query':'清洁服务','kind':'rules','topic':'night'})
                    self.assertIn('shop:night-cleaning',str(payload(knowledge)))
                    viewed=await client.call_tool('observe')
                    self.assertEqual(payload(viewed)['status'],'reference_only')
                    result=await client.call_tool('act',{'lease':'fake','observation_id':'fake','option_id':'fake','reason':'no'})
                    self.assertEqual(payload(result)['code'],'no_live_root_configured')
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp); config=base/'offline.json'
            config.write_text(json.dumps({'wiki':str(base),'index':str(base/'index.sqlite')}),encoding='utf-8')
            asyncio.run(check(config))


if __name__=='__main__': unittest.main()
