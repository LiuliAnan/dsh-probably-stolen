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
        self.assertEqual(self.act(lease,ticket,'a-unseen')['code'],'option_not_observed_copy_latest')
        action=self.run.act(lease,ticket,OPTION,f'核对可见状态：{CODE} / {lease}',
            skill.DecisionSummary(alternative=f'无{lease}',uncertainty=f'prefix{CODE}未知'))
        self.assertEqual(action['receipt_id'],'native-fake')
        self.assertEqual(action['next'],'observe_with_lease')
        self.head.dispatch.assert_called_once()
        reused=self.act(lease,ticket)
        self.assertEqual(reused['code'],'refresh_observation_required')
        self.assertEqual(reused['ticket_state'],'consumed')
        self.assertEqual(reused['next'],'observe_with_lease')
        evidence=''.join(f.read_text(encoding='utf-8') for f in self.root.glob('skill-audit/**/*.json'))
        self.assertNotIn(lease,evidence);self.assertNotIn(CODE,evidence)
        self.assertNotIn('session_id":"session-',evidence);self.assertIn(skill.TRANSPORT,evidence)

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

    def test_ticket_ttl_and_preflight_rechecks_option(self):
        lease=self.claim();ticket=self.ticket(lease);self.clock=90
        self.assertEqual(self.act(lease,ticket)['ticket_state'],'expired')
        ticket=self.ticket(lease)
        self.head.project.return_value=({'day':1},{})
        self.assertEqual(self.act(lease,ticket)['code'],'option_changed_refresh')
        self.assertFalse((self.root/'pending').exists())
        self.head.dispatch.assert_not_called()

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
