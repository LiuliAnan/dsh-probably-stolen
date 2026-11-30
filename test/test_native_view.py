import json
from pathlib import Path
from runpy import run_path
import sys
import tempfile
import unittest

REPO=Path(__file__).resolve().parents[1]
VIEW=run_path(str(REPO/'pawnshop_skill_mcp'/'native_view.py'))
PREPARE=run_path(str(REPO/'integrations'/'dsh'/'prepare-native-skill.py'))['prepare']
REF='i-'+'1'*12


class ModelView(unittest.TestCase):
    def test_compact_preserves_current_options_price_and_water_evidence(self):
        sample={'tested':'基础水','purity_display':'97%','sample_mode':'strip','source':'native','read_at_ms':123}
        water={'item_ref':REF,'label':'750 mL','count':1,'location':'storage','verified_purchase_cost':20,
               'visible_tooltip':'原版提示'*32,'water_appearance':{'available':True,'declared_label':'基础水','color_family':'clear','tint_rgb':[1,2,3]},
               'water_memory':{'available':True,'split_count':1,'evidence':sample}}
        price={'state':'current','current_native_price':50,'last_seen_same_visit_price':50}
        snap={'cash':100,'options':[{'option_id':'buy_one:1','kind':'buy_one','price':50,'item_ref':REF}],
              'counter':[water|{'price_evidence':price,'refusal':None}], 'inventory':[water],
              'action_help':{'buy_one':'原版操作'}, 'run_context':{'difficulty_id':'current'},
              'supplier_water':{'candidates':[{'item_ref':REF,'review_evidence':[{'key':'actual_quote'}]}]}}
        out={'status':'observed','observation_id':'obs-7','snapshot':snap}
        act={'status':'verified','receipt_id':'native-1','next_observation':out}
        rendered=VIEW['render_action'](act)
        compact=rendered['next_observation']['snapshot']
        self.assertEqual(rendered['receipt_id'],act['receipt_id'])
        self.assertEqual(rendered['next_observation']['view'],VIEW['VIEW'])
        for k in ('options','supplier_water','cash'):
            self.assertEqual(compact[k],snap[k])
        self.assertEqual(compact['counter'][0]['price_evidence'],price)
        self.assertEqual(compact['counter'][0]['visible_tooltip'],water['visible_tooltip'])
        self.assertEqual(compact['inventory'][0]['water_memory']['evidence']['tested'],'基础水')
        self.assertEqual(compact['inventory'][0]['water_memory']['split_count'],1)
        self.assertNotIn('visible_tooltip',compact['inventory'][0])
        self.assertNotIn('action_help',compact)
        self.assertNotIn('run_context',compact)
        self.assertIn('visible_tooltip',out['snapshot']['inventory'][0])
        wire=VIEW['wire_json'](rendered)
        self.assertNotIn('\n',wire)
        self.assertEqual(json.loads(wire),rendered)
        self.assertLess(len(wire),len(json.dumps(act,indent=2,ensure_ascii=False)))

    def test_detail_from_same_observation_is_bounded_and_non_mutating(self):
        snapshot={'inventory':[{'item_ref':f'i-{i:012x}','visible_tooltip':'detail'} for i in range(14)]}
        d=VIEW['detail']
        p=d(snapshot,'obs-7','inventory',None,1)
        self.assertTrue(p['has_more']); self.assertEqual((p['total'],len(p['value'])),(14,8))
        p=d(snapshot,'obs-7','inventory',None,2)
        self.assertFalse(p['has_more']); self.assertEqual(len(p['value']),6)
        v=d(snapshot,'obs-7','inventory',REF,1)
        self.assertEqual(v['state'],'not_visible_in_this_observation')
        v=d(snapshot,'obs-7','inventory','i-000000000000',1)
        self.assertEqual(v['value'][0]['visible_tooltip'],'detail')
        v['value'][0]['visible_tooltip']='mutated'
        self.assertEqual(snapshot['inventory'][0]['visible_tooltip'],'detail')
        self.assertEqual(d(snapshot,'obs-7','counter',None,1)['state'],'not_visible_in_this_observation')
        self.assertEqual(d(snapshot,'obs-7','counter','opaque-token',1)['code'],'invalid_observation_detail')

    def test_compact_clipped_display_is_recovered_only_against_local_audit(self):
        verify=run_path(str(REPO/'integrations'/'dsh'/'verify-native-skill.py'))['recover_clipped_action']
        dispatch='act-'+'1'*32
        snapshot={'options':[{'option_id':f'stage_for_quote:{i}', 'label':'报价'} for i in range(150)]}
        outcome={'status':'verified','kind':'close_trade','after':{'cash':100}}
        original=outcome|{'dispatch_id':dispatch,'next':'use_new_observation','next_observation':{
            'status':'observed','observation_id':'obs-7','snapshot':snapshot}}
        rendered=VIEW['render_action'](original)
        wire=VIEW['wire_json'](rendered)
        head,tail=wire[:1200],wire[-1200:]
        omitted=len(wire.encode())-len(head.encode())-len(tail.encode())
        display=(head+'\n\n[...]\n\n'+tail+f'\n\n(Omitted {omitted} bytes. Full formatted result stored at: '
                 'Z:/not-read. Use read with offset/limit or grep this path to search within it.)')
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); audit=root/dispatch; audit.mkdir()
            (audit/'00001-skill-outcome.json').write_text(json.dumps(outcome|{'at':'test'}),encoding='utf-8')
            self.assertEqual(verify(display,root,{'obs-7':snapshot}),rendered)
            with self.assertRaisesRegex(AssertionError,'fragments diverge'):
                verify(display.replace('"cash":100','"cash":101'),root,{'obs-7':snapshot})

    def test_overlay_limits_only_isolated_route_and_keeps_persistent_core(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); cfg=root/'config.json'; cfg.write_text('{}',encoding='utf-8')
            for qa in (False,True):
                overlay=root/f'{qa}.json'
                PREPARE(Path(sys.executable),cfg,root/'skills',overlay,qa_default_model=qa)
                patch=json.loads(overlay.read_text(encoding='utf-8'))
                server=patch[0]['insert'][0]['config']
                self.assertEqual(server['serverName'],'pawnshop')
                self.assertEqual(server['args'][:8],['-I','-X','utf8','-m','pawnshop_skill_mcp.skill_mcp','serve','--config',str(cfg)])
                canonical=(REPO/'skills'/'pawnshop'/'SKILL.md').read_text(encoding='utf-8')
                installed=(root/'skills'/'pawnshop'/'SKILL.md').read_text(encoding='utf-8')
                self.assertEqual(installed.split('\n---\n',1)[1],canonical.split('\n---\n',1)[1])
                self.assertIn('disable-model-invocation: true',installed)
                rows={x['id']:x for x in patch if 'id' in x}
                if not qa:
                    self.assertEqual(rows,{})
                    continue
                route=rows['agent-default-model']['config']
                self.assertEqual(route,{'provider':'4router','model':'deepseek-v4.1-flash'})
                compaction=rows['compaction-basic']['config']; self.assertTrue(compaction['auto'])
                policy,=compaction['modelPolicies']
                self.assertEqual((policy['provider'],policy['model']),(policy['summarizationProvider'],policy['summarizationModel']))
                self.assertEqual((policy['thresholdRatio'],policy['retainTokens']),(.075,24_000))
                self.assertTrue(rows['tool-pwsh']['disabled'])
                self.assertIn('option_id',rows['system-prompt']['config']['personaSuffix'])


if __name__=='__main__': unittest.main()
