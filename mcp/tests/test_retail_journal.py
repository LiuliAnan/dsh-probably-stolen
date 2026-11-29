import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from acceptance.retail_journal import assess
from pawnshop_mcp.shift import PROFILE


class RetailJournalTests(TestCase):
    def make_scope(self, root):
        day1 = root/'day-1'
        day1.mkdir(parents=True)
        scope = {'scope':{'slot_id':987,'session_id':'session','run_id':'run'},
                 'retail':True, 'purchases':True, 'build_sha256':'build',
                 'policy_sha256':{'shift':'before','retail':'before'},
                 'new_game':{'data':{'selection':PROFILE}}}
        (day1/'00001-test-scope.json').write_text(json.dumps(scope),encoding='utf8')
        return day1, scope

    def test_reject_policy_drift_and_cross_run_receipt(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)/'987'
            day1, scope = self.make_scope(root)
            day2 = root/'day-2'
            day2.mkdir()
            ledger = {'ledger_id':'ledger', 'available':True, 'current_day':2,
                      'opening_day':1, 'opening_cash':550, 'actual_cash':539, 'expected_cash':539,
                      'cash_reconciled':True, 'unexplained_cash_delta':0, 'sales_income':0,
                      'purchases_cost':0, 'nightly_cycle_delta':-11, 'rent_cost':0, 'transactions':[]}
            (day1/'00002-retail-opening-display.json').write_text('{"category":"food","stock":[]}',encoding='utf8')
            (day1/'00003-result.json').write_text(json.dumps({'status':'shift_verified','day_before':1,
                'day_after':2,'cash_after':539,'ledger':ledger}),encoding='utf8')
            (day2/'00002-result.json').write_text('{"status":"needs_review"}',encoding='utf8')
            dscope = day2/'00001-test-scope.json'
            dscope.write_text(json.dumps(scope),encoding='utf8')
            summary = assess(root,2)
            self.assertEqual(summary['consecutive_closed_days'],1)
            self.assertFalse(summary['checks']['first_week_paid_and_closed'])
            self.assertFalse(summary['checks']['buyout_verified'])
            for drift in ({'policy_sha256':{'shift':'different'}},{'purchases':False},{'new_game':{}},
                          {'scope':scope['scope']|{'run_id':'another'}}):
                dscope.write_text(json.dumps(scope|drift),encoding='utf8')
                with self.assertRaisesRegex(ValueError,'unbound scope'):
                    assess(root,2)
