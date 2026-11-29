import http.client
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from pawnshop_mcp.decision_trace import DecisionTrace
from pawnshop_mcp.trace_store import TraceStore
from pawnshop_mcp.trace_web import TraceServer

SCOPE = {'session_id': 'test-session', 'slot_id': 340, 'run_id': 'test-run'}


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')


def fixture(root):
    run = root / 'record' / 'run'
    write(run / '00001-water-test-scope.json', {'scope': SCOPE,
          'creation_receipt': {'data': {'name': '隔离测试档'}}})
    return run


class StoreTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.run = fixture(self.root)
        self.store = TraceStore(self.root)
        self.id = self.store.runs()[0]['id']

    def timeline(self):
        return self.store.timeline(self.id)

    def test_partial_and_native_invoked_never_mean_success(self):
        req = {'request_id': 'test', 'operation': 'trade.sell'}
        day = self.run / 'day-1'
        write(day / '00001-dispatch-intent.json', req)
        incomplete = day / '00002-dispatch-receipt.json'
        incomplete.write_text('{"status":', encoding='utf-8')
        self.assertEqual(len(self.timeline()['events']), 2)
        write(incomplete, req | {'status': 'invoked'})
        result = self.timeline()
        self.assertEqual(len(result['events']),3)
        self.assertEqual(result['events'][-1]['outcome'],'pending')
        self.assertEqual(result['stats']['sales'],0)
        write(day / '00003-result.json', {'status':'needs_review','reason':'effect_not_verified:trade.sell:test'})
        result=self.timeline()
        self.assertTrue(all(e['outcome']=='unverified' for e in result['events'] if e['request_id']=='test'))
        self.assertEqual(result['stats']['status'],'review')

    def test_cross_day_receipt_requires_matching_effect(self):
        req = {'request_id': 'test', 'operation': 'items.move'}
        for d in (1,2):
            write(self.run / f'day-{d}' / '00001-dispatch-receipt.json', req | {'status':'invoked'})
        write(self.run / 'day-2/00002-dispatch-effect.json', req | {'observed':True})
        events = self.timeline()['events']
        receipts = {e['day']:e['outcome'] for e in events if e['name']=='dispatch-receipt'}
        self.assertEqual(receipts,{1:'pending',2:'verified'})

    def test_mcp_plan_joins_only_identical_session_slot_and_run(self):
        trace=DecisionTrace(self.root)
        for i, scope in enumerate((SCOPE, SCOPE | {'slot_id':341}, SCOPE | {'run_id':'other'}, SCOPE | {'session_id':'other'}, None)):
            trace.record('mcp-plan-start',{'decision_id':str(i),'route':'water_merchant'})
            trace.record('mcp-plan',{'decision_id':str(i),'identity':scope,'status':'paused'})
        self.store = TraceStore(self.root)
        timeline = self.timeline()
        audit_hits = [e for e in timeline['events'] if e['source']=='mcp']
        self.assertEqual({e['decision_id'] for e in audit_hits},{'0'})
        self.assertEqual({e['name'] for e in audit_hits},{'mcp-plan-start','mcp-plan'})
        self.assertEqual(self.store.detail(self.id,audit_hits[1]['id'])['data']['identity'],SCOPE)
        other = next(r['id'] for r in self.store.runs() if r['kind']=='mcp')
        self.assertEqual(len(self.store.timeline(other)['events']),10)

    def test_event_evidence_replay_and_cleanup_totals(self):
        day=self.run/'day-1'
        write(day/'00001-water-customer-bottles.json',{'sale_path':'held_for_refill_review','candidates':[{'capacity_ml':450,'measured_ml':0}]})
        write(day/'00002-water-counter-clear-verified.json',{'status':'verified','remaining_items':[],'moved_item_ids':['report']})
        write(day/'00003-result.json',{'status':'shift_verified','day_before':1,'day_after':2,'cash_after':579,'night_ui_total':11})
        t=self.timeline()
        bottle=next(e for e in t['events'] if e['name']=='water-customer-bottles')
        self.assertIn('跳过本单',bottle['detail'])
        self.assertEqual(t['stats'] | {'last_at':None},{'day':2,'cash':579,'sales':0,'cleanups':1,'status':'open','last_at':None})
        self.assertEqual(self.store.detail(self.id,bottle['id'])['data']['sale_path'],'held_for_refill_review')

    def test_production_observations_explain_stock_and_power(self):
        day=self.run/'day-6'
        write(day/'00001-water-morning-inventory.json',{'day':6,'cash':635,'rent_reserve':200,
              'bottles':[{'ml':200},{'ml':0}],'certified_unsold':[],'fresh_strips':0,'purifier_durability':47})
        write(day/'00002-water-production-paused.json',{'reason':'not_enough_fresh_strips'})
        write(day/'00003-water-printer-verified.json',{'energy_before':17,'energy_after':13,
              'capacity_ml':450,'cash_delta':0})
        events={e['name']:e for e in self.timeline()['events']}
        self.assertIn('未用试纸 0',events['water-morning-inventory']['detail'])
        self.assertEqual(events['water-production-paused']['status'],'warning')
        self.assertIn('17 → 13 kJ',events['water-printer-verified']['detail'])

    def test_customer_decision_is_indexed_by_visit_id_not_just_display_name(self):
        day=self.run/'day-3'
        write(day/'00001-water-customer-assessment.json',{'customer_id':'customer:21','customer_name':'星际客',
              'operation':'submit_sale','reason':'native_quote_and_grade_verified','minimum_grade':'基础水',
              'native_budget':91,'quote':25,'interests':['水'],'restrictions':['种类多样']})
        write(day/'00002-water-customer-outcome.json',{'customer_id':'customer:22','customer_name':'星际客',
              'outcome':'dismiss_verified'})
        e=[x for x in self.timeline()['events'] if x['customer_name']=='星际客']
        self.assertEqual([x['customer_id'] for x in e],['customer:21','customer:22'])
        self.assertIn('预算 91',e[0]['detail'])
        self.assertIn('报价 25',e[0]['detail'])
        self.assertIn('限制 种类多样',e[0]['detail'])
        self.assertIn('送客',e[1]['detail'])

    def test_illegal_path_is_never_cataloged(self):
        write(self.run / 'private.json', {'secret':'synthetic'})
        write(self.run / '99999-config.json', {'secret':'synthetic'})
        self.assertEqual(len(self.timeline()['events']),1)
        self.assertIsNone(self.store.load(self.root.parent / 'nonexistent-file.json'))


class HttpTests(unittest.TestCase):
    def setUp(self):
        directory=TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root=Path(directory.name)
        self.run=fixture(root)
        self.server=TraceServer(root,port=0)
        self.addCleanup(self.server.server_close)
        self.port=self.server.server_port
        worker=Thread(target=self.server.serve_forever,kwargs={'poll_interval':0.01},daemon=True)
        worker.start()
        self.addCleanup(worker.join,2)
        self.addCleanup(self.server.shutdown)

    def request(self, route, method='GET', headers=None):
        c=http.client.HTTPConnection('127.0.0.1',self.port,timeout=3)
        try:
            c.request(method,route,headers=headers or {})
            out=c.getresponse()
            return out.status, dict(out.getheaders()),out.read()
        finally:
            c.close()

    def test_assets_loopback_only_and_guards(self):
        self.assertEqual(self.server.server_address[0],'127.0.0.1')
        code,headers,data=self.request('/')
        self.assertEqual(code,200)
        self.assertIn('水商决策台'.encode(),data)
        self.assertIn("frame-ancestors 'none'",headers['Content-Security-Policy'])
        self.assertEqual(self.request('/api/runs',headers={'Host':'external.invalid'})[0],403)
        self.assertEqual(self.request('/api/runs',method='POST')[0],405)
        self.assertEqual(self.request('/api/timeline?run=..%2Fconfig.json')[0],400)
        self.assertEqual(self.request('/api/event?run='+'0'*24+'&id='+'0'*24)[0],404)
        self.assertEqual(self.request('/config.json')[0],404)

    def test_etag_changes_when_new_audit_record_arrives(self):
        code,_,data=self.request('/api/runs')
        self.assertEqual(code,200)
        route='/api/timeline?run='+json.loads(data)['runs'][0]['id']
        code,headers,body=self.request(route)
        self.assertEqual(code,200)
        self.assertEqual(self.request(route,headers={'If-None-Match':headers['ETag']})[0],304)
        write(self.run/'day-1/00001-water-counter-clear-intent.json',{'items':[]})
        code,changed,body=self.request(route,headers={'If-None-Match':headers['ETag']})
        self.assertEqual(code,200)
        self.assertNotEqual(headers['ETag'],changed['ETag'])
        self.assertIn('落闸前清点'.encode(),body)


if __name__=='__main__':
    unittest.main()
