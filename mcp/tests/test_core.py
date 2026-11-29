import json
from pathlib import Path
import tempfile
import unittest

from pawnshop_mcp.bridge import Game
from pawnshop_mcp.evidence import verify
from pawnshop_mcp.knowledge import Knowledge, build, chunks
from pawnshop_mcp.policy import decide, rules

ID = {'session_id':'s','slot_id':111,'run_id':'r'}

def snap(cash=550, days=6):
    return {'available':True,'identity':ID,'run':{'day_counter':1,'difficulty_id':'normal',
             'start_scenario_id':'apprentice','starting_perk_ids':[],'skip_intro':True,'endless_mode':False},
             'finance':{'cash':cash,'rent_amount_native':200,'rent_cycle_days_remaining':days,
                        'property_paid':False,'mortgage_active':False},
             'obligations':{'property_paid':False,'paying_mortgage':False,'property_buy_price':12000,
                            'rent':{'active':True,'current_total':200,'cycle_days_remaining':days}}}

class PolicyTests(unittest.TestCase):
    def test_reserve_rent(self):
        r=decide(snap()); self.assertEqual(r['cash_excluding_reserve'],350)
        self.assertEqual(r['status'],'trade_priority')

    def test_rent_due(self):
        self.assertEqual(decide(snap(days=0))['status'],'rent_priority')
        self.assertEqual(decide(snap(180,0))['status'],'rent_shortfall')

    def test_cash_ready_is_not_victory(self):
        self.assertEqual(decide(snap(12000))['status'],'buyout_funds_ready')

    def test_property_is_not_ending(self):
        s=snap(); s['obligations']['property_paid']=s['finance']['property_paid']=True
        self.assertEqual(decide(s)['status'],'ownership_observed_not_ending')

    def test_block_wrong_profile(self):
        s=snap(); s['run']['skip_intro']=False
        self.assertEqual(decide(s)['status'],'outside_profile')

    def test_water_dry_plan_and_rent_priority(self):
        s=snap()
        s['run'].update(start_scenario_id='water_merchant',starting_perk_ids=['saving','working_pipes'])
        plan=decide(s)
        self.assertEqual((plan['mode'],plan['status'],plan['suggestions']),
                         ('dry_run','water_route_review',['WATER-01','WATER-02','WATER-03','WATER-04','WATER-05','WATER-06']))
        self.assertEqual(plan['reserve_rent'],200)
        s['finance']['cash']=199
        self.assertEqual(decide(s)['status'],'rent_shortfall')
        s['run']['starting_perk_ids']=['saving']
        self.assertEqual(decide(s)['status'],'outside_profile')

    def test_missing_or_disagreeing_finance(self):
        s=snap(); s['finance']['rent_amount_native']=201
        self.assertEqual(decide(s)['status'],'paused')
        self.assertEqual(decide({'available':False})['status'],'paused')

    def test_all_policy_card_ids_exist(self):
        ids={c['id'] for c in rules()['cards']}
        self.assertEqual(ids,{f'BUY-{i:02}' for i in range(1,9)} | {f'WATER-{i:02}' for i in range(1,7)})
        self.assertTrue(set(decide(snap())['suggestions']) <= ids)

class EvidenceTests(unittest.TestCase):
    def buyout(self):
        return {'kind':'cash_buyout','game_sha256':'a'*64,'bridge_sha256':'b'*64,'identity':ID,
                'before':{'identity':ID,'day':7,'cash':13000,'mortgage_active':False,'property_paid':False,'property_buy_price':12000},
                'after':{'identity':ID,'day':7,'cash':1000,'property_paid':True},
                'action':{'identity':ID,'request_id':'c'*32,'kind':'cash_buyout','reachable':True,'count':1,'price':12000,'receipt_status':'invoked'},
                'native':{'visitor_role':'landlord','document_id':'item-1','document_kind':'property_deed','document_owned':True,
                          'ending':'buyout','ending_observed':True}}

    def test_buyout_shape(self):
        self.assertEqual(verify(self.buyout())['status'],'evidence_consistent')

    def test_cash_or_invoked_not_enough(self):
        v=self.buyout(); v['native']['ending_observed']=False
        self.assertIn('native_ending',verify(v)['not_proven'])

    def test_replay_not_accepted(self):
        v=self.buyout(); v['action']['count']=2
        self.assertIn('current_native_action',verify(v)['not_proven'])

    def test_cross_run_rejected(self):
        v=self.buyout(); v['after']['identity']=ID|{'run_id':'other'}
        self.assertIn('one_bound_run',verify(v)['not_proven'])

    def test_permit_is_not_firearms(self):
        v=self.buyout(); v['kind']=v['action']['kind']='business_permit'; v['after']['firearm_i']=True
        self.assertIn('native_entitlement_changed',verify(v)['not_proven'])

    def test_rent_needs_one_ledger_entry(self):
        v=self.buyout(); v['kind']=v['action']['kind']='rent'; v['action']['price']=200; v['after']['cash']=12800
        v['before'].update(rent={'current_total':200,'cycle_days_remaining':0},rent_cost=0)
        v['after'].update(rent={'arrears':0,'cycle_days_remaining':7},rent_cost=200)
        v['native']['matching_transaction_count']=1
        self.assertEqual(verify(v)['status'],'evidence_consistent')
        v['native']['matching_transaction_count']=2
        self.assertIn('rent_ledger_once',verify(v)['not_proven'])

class FixtureClient:
    def __init__(self): self.ops=[]; self.flip=False
    def heartbeat(self): return ID|{'ready':True,'online':True,'native_dev_mode':False}
    def query_light(self,resource,timeout):
        self.ops.append(('light',resource))
        return {'status':'completed','session_id':'s','data':ID|{'available':True,'data':snap()[resource]}}
    def call(self,operation,args,timeout):
        self.ops.append((operation,args))
        return {'status':'completed','session_id':'s','data':{'obligations':snap()['obligations']}}

class GameTests(unittest.TestCase):
    def test_plan_only_observes(self):
        c=FixtureClient(); g=Game(None,test_client=c)
        self.assertEqual(decide(g.route_snapshot())['status'],'trade_priority')
        self.assertEqual(c.ops,[('light','run'),('light','finance'),('business.inspect',{}),('light','run')])

    def test_generic_operation_is_not_allowed(self):
        c=FixtureClient()
        with self.assertRaises(ValueError): Game(None,test_client=c).observe('action.execute')
        self.assertEqual(c.ops,[])

    def test_inventory_and_containers_publish_only_fixed_complete_read_projections(self):
        for requested, native in (('inventory','items'),('containers','containers')):
            with self.subTest(resource=requested):
                c=FixtureClient()
                row={'item_id':'bottle'} if native=='items' else {'id':'stock','content_complete':False}
                body={'available':True,'session_id':'s','identity_scope':'native','state_version':4,
                      'resource':native,'complete':True,'total':1,'data':[row]}
                def observe(op,args,timeout):
                    c.ops.append((op,args))
                    return {'status':'completed','session_id':'s','data':body}
                c.call=observe
                result=Game(None,test_client=c).observe(requested)
                self.assertTrue(result['available'])
                self.assertEqual(result['identity'],ID)
                self.assertEqual(result['data']['data'],[row])
                self.assertEqual(c.ops,[('state.query',{'resource':native,'limit':512})])

    def test_visible_projection_fails_closed_on_truncation_or_identity_change(self):
        valid={'available':True,'session_id':'s','identity_scope':'native','state_version':4,
               'resource':'items','complete':True,'total':0,'data':[]}
        c=FixtureClient()
        g=Game(None,test_client=c)
        for changed in ({'complete':False},{'total':1},{'session_id':'other'},
                        {'identity_scope':None},{'state_version':True},{'resource':'containers'}):
            with self.subTest(changed=changed):
                c.call=lambda op,args,timeout: {'status':'completed','session_id':'s','data':valid|changed}
                r=g.observe('inventory')
                self.assertFalse(r['available'])
                self.assertEqual(r['reason'],'incomplete_or_unbound_visible_projection')
        c.call=lambda op,args,timeout: {'status':'completed','session_id':'s','data':valid}
        heartbeats=iter([ID|{'ready':True},ID|{'ready':True,'run_id':'another-run'}])
        c.heartbeat=lambda:next(heartbeats)
        self.assertEqual(g.observe('inventory')['reason'],'observation_identity_changed')

    def test_native_developer_mode_stops_game_read(self):
        c=FixtureClient(); c.heartbeat=lambda:ID|{'ready':True,'native_dev_mode':True}
        self.assertEqual(Game(None,test_client=c).observe('run')['reason'],'native_developer_mode')
        self.assertFalse(c.ops)

    def test_failed_heartbeat_stops_before_call(self):
        c=FixtureClient()
        def offline(): raise RuntimeError('offline')
        c.heartbeat=offline
        self.assertFalse(Game(None,test_client=c).observe('run')['available'])
        self.assertEqual(c.ops,[])

class WikiTests(unittest.TestCase):
    def test_chunks_keep_exact_range_and_remove_related_links(self):
        self.assertEqual(chunks('---\na: b\n---\n# 标题\n内容\n\n相关文章\n-----\n示例'), [('标题',5,5,'内容')])

    def test_index_search_local_hash(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d)/'mirror'; (r/'markdown').mkdir(parents=True)
            (r/'markdown'/'page.md').write_text('# 房契\n现金买断店铺',encoding='utf8')
            p={'slug':'zh-hans/guides/page','markdown':'markdown/page.md','section':'guides','title':'买断',
               'url':'https://example.invalid/guides/page/'}
            (r/'manifest.json').write_text(json.dumps({'generatedDate':'2026-11-22','pages':[p]}),encoding='utf8')
            dest=Path(d)/'index.sqlite'; self.assertEqual(build(r,dest)['chunks'],1)
            k=Knowledge(dest); result=k.search('房契 买断')[0]
            self.assertEqual(result['line_start'],2)
            self.assertEqual(len(result['sha256']),64)
            self.assertEqual(k.get(result['id'])['body'],'现金买断店铺')
            with self.assertRaises(ValueError): build(r,r/'no.sqlite')

    def test_index_fails_closed_if_any_manifest_path_escapes(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d)
            (r/'manifest.json').write_text(json.dumps({'generatedDate':'2026-11-22','pages':[{'slug':'p','markdown':'../secret.md'}]}),encoding='utf8')
            with self.assertRaises(ValueError): build(r,r.parent/'not-produced.sqlite')

class TerminalChoiceTests(unittest.TestCase):
    def test_visible_zh_cash_choice(self):
        from pawnshop_mcp.terminal import select_buyout
        row={'id':'button:17','input':'click','label':'[买下店铺（12000信用点）]'}
        self.assertIs(select_buyout([row],12000),row)

    def test_other_choice_and_duplicate_are_rejected(self):
        from pawnshop_mcp.terminal import select_buyout
        row={'id':'button:17','input':'click','label':'[买下店铺（12000信用点）]'}
        for rows,price in [([row],11999), ([row,row],12000),
                           ([row|{'label':'[支付租金（12000信用点）]'}],12000),
                           ([row|{'input':'text'}],12000)]:
            with self.subTest(rows=rows,price=price), self.assertRaises(RuntimeError): select_buyout(rows,price)

if __name__=='__main__': unittest.main()
