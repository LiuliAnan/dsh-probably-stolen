from pathlib import Path
from runpy import run_path
import unittest


review = run_path(str(Path(__file__).resolve().parents[1] /'integrations'/'dsh'/'verify-native-skill.py'))
RetrievalAudit = review['RetrievalAudit']


class RetrievalAuditTest(unittest.TestCase):
    def test_matches_are_not_inferred_from_actual_vector_execution(self):
        audit = RetrievalAudit()
        audit.record({'status': 'reference', 'sources': [{'id':'api:fill_water'}]}, 10)
        audit.record({'status': 'reference', 'retrieval': {'mode':'hybrid', 'vector':'used'},
                      'sources': [{'id':'api:fill_water', 'matched_by':['lexical']}]}, 20)
        audit.record({'status': 'reference_unavailable', 'retrieval': {'mode':'semantic', 'vector':'unavailable'}}, 30)
        audit.record({'status': 'reference', 'retrieval': {'mode':'semantic', 'vector':'used'}, 'sources': [
            {'id':'pdf-v1.2:p03-1', 'matched_by':['vector'], 'text':'private payload'},
            {'id':'value with spaces', 'matched_by':['vector']},
        ]}, 40)
        audit.record_error([{'type':'text','text':'Error: Request timed out'}])
        audit.record_error([{'type':'text','text':'private diagnostic'}])
        summary = audit.summary()
        self.assertEqual(summary['errors'], {'timeout':1,'other':1})
        self.assertNotIn('private diagnostic', str(summary))
        self.assertEqual(summary['vector_searches'], 2)
        self.assertEqual(summary['searches_with_vector_matches'], 1)
        self.assertEqual(summary['semantic_searches_with_vector_matches'], 1)
        self.assertEqual(summary['results'][-1]['vector_source_ids'], ['pdf-v1.2:p03-1'])
        self.assertNotIn('private payload', str(summary))

    def test_link_requires_returned_source_before_action_call(self):
        audit = RetrievalAudit()
        for seq in (10, 30):
            audit.record({'status':'reference','retrieval':{'mode':'hybrid','vector':'used'},
                          'sources':[{'id':'api:fill_water','matched_by':['vector','lexical']}]}, seq)
        action = {'action':'fill_water','dispatch_id':'act-1',
                  'decision':{'model_summary':{'source_ids':['api:fill_water','api:drain_water']}}}
        audit.link_verified(action, 10)
        audit.link_verified(action, 20)
        self.assertEqual(audit.summary()['verified_actions_citing_vector_sources'], [
            {'action':'fill_water','dispatch_id':'act-1','sources':[{'source_id':'api:fill_water','lookup':1}]}
        ])


class SupplierQuoteCoverageTest(unittest.TestCase):
    def test_same_label_and_other_visits_do_not_inherit_a_quote_or_purchase(self):
        def snapshot(visit, native):
            return {'day':1,'customer':{'visit_ref':visit,'intent':'SELLNBUY','customer_name':'拾荒客'},'counter':[
                {'label':'能量棒','item_ref':'first','owned':False,'offer':7,
                 'quote_state':'native_single_quote' if native else 'front_no_single_quote'},
                {'label':'能量棒','item_ref':'second','owned':False,'offer':None}]}
        rows=review['supplier_quote_coverage']([(snapshot('a', True), 1), (snapshot('b', False), 2)], [
            {'action':'buy_one','visit_ref':'a','item_ref':'first','price':7},
        ])
        self.assertEqual([(row['native_quotes'],row['buy_one']) for row in rows],
                         [([7],7),([],None),([],None),([],None)])
