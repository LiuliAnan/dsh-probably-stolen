import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from pawnshop_mcp.shift import Audit, Review, Shift, buy_quote_allowed, nightly_total, rent_effect_verified


def night():
    return {'available':True, 'rows':[{'service_id':'INSURANCE_SERVICE','selected':True}],
            'texts':['你的资金','550<sprite name="c" tint=1 >','总计','11<sprite name="c" tint=1 >']}


class ShiftRules(TestCase):
    def test_native_night_budget(self):
        self.assertEqual(nightly_total(night(),550,200),11)
        for cash,rent in [(550,540),(549,0)]:
            with self.assertRaises(Review):
                nightly_total(night(),cash,rent)

    def test_insurance_and_total_required(self):
        for bad in [night()|{'rows':[]}, night()|{'texts':['总计','11']},
                    night()|{'rows':[{'service_id':'INSURANCE_SERVICE','selected':False}]}]:
            with self.assertRaises(Review):
                nightly_total(bad,550,200)

    def test_staple_purchase_reserve_and_turnover_cap(self):
        row = {'label':'一卷厕纸','side':'back','count':1,'owned':False,'offer':15}
        self.assertTrue(buy_quote_allowed(row,260,200,{}))
        for overrides,cash,counts in [({'offer':16},260,{}),({},259,{}),({},260,{'一卷厕纸':2}),
                                      ({'label':'食品券'},999,{}),({'count':2},999,{}),
                                      ({'offer':True},999,{}),({'refusal':'拒收'},999,{})]:
            self.assertFalse(buy_quote_allowed(row|overrides,cash,200,counts))

    def test_same_day_rent_uses_calendar_notice_not_due_counter(self):
        before = {'available':True,'ledger_id':'id','current_day':7,'actual_cash':484,'rent_cost':0,
                  'unexplained_cash_delta':0,'transactions':[]}
        row = {'mode':'rent_payment','verified':True,'price':200,'day':7,'cash_before':484,'cash_after':284}
        paid = before|{'actual_cash':284,'rent_cost':200,'transactions':[row]}
        rent = {'arrears':0,'cycle_days_remaining':0,'calendar_notice_counter':7}
        self.assertTrue(rent_effect_verified(before,paid,rent,200))
        for wrong in [paid|{'transactions':[]},paid|{'transactions':[row,row]},paid|{'ledger_id':'other'}]:
            self.assertFalse(rent_effect_verified(before,wrong,rent,200))
        self.assertFalse(rent_effect_verified(before,paid,rent|{'calendar_notice_counter':0},200))

    def test_stable_choice_waits_for_two_identical_unique_versioned_reads(self):
        shift=Shift(None,None,None)
        decline={'id':'button:51','label':'[不加入]','input':'click'}
        two=[decline,decline|{'id':'button:52'}]
        last={'state_version':16,'data':[decline]}
        shift.state=Mock(side_effect=[{'state_version':14,'data':[decline]},
                                     {'state_version':15,'data':two},last,last])
        shift.change=Mock()
        with patch('pawnshop_mcp.shift.time.sleep'):
            view,button=shift.stable_choice(lambda a,_:a['label']=='[不加入]','not_stable')
        self.assertEqual((view,button),(last,decline))
        self.assertEqual(shift.state.call_count,4)
        shift.change.assert_not_called()

    def test_waits_for_late_morning_report_and_close_surface(self):
        shift = Shift(None,None,None)
        close = {'id':'button:1','label':'关闭窗口（原版按钮）','input':'click'}
        actions = {'state_version':14,'data':[close]}
        shift.read = Mock(side_effect=[{'night_report_open':False}, {'night_report_open':True},
                                      {'night_report_open':False}])
        shift.state = Mock(side_effect=[{'data':[]},actions])
        def click(view, button, proof):
            self.assertEqual((view,button),(actions,close))
            self.assertTrue(proof())
        shift.click = Mock(side_effect=click)
        with patch('pawnshop_mcp.shift.time.sleep'):
            shift.clear_morning_report(2)
        self.assertEqual(shift.read.call_count,3)
        self.assertEqual(shift.state.call_count,2)
        shift.click.assert_called_once()

    def test_no_report_on_fresh_start_and_no_ambiguous_close(self):
        shift = Shift(None,None,None)
        shift.state, shift.click = Mock(), Mock()
        shift.read = Mock(return_value={'night_report_open':False})
        shift.clear_morning_report(1)
        shift.state.assert_not_called()
        shift.read.return_value = {'night_report_open':True}
        close = {'label':'关闭窗口（原版按钮）','input':'click'}
        shift.state.return_value = {'data':[close|{'id':'button:1'},close|{'id':'button:2'}]}
        with self.assertRaisesRegex(Review,'ambiguous_native_morning_report_close'):
            shift.clear_morning_report(2)
        shift.click.assert_not_called()

    def test_unknown_send_logs_one_request_and_no_effect(self):
        scope = {'slot_id':1,'run_id':'r','session_id':'s'}
        class Connector:
            count = 0
            def heartbeat(self):
                return scope|{'mod_version':'0.17.8','ready':True}
            def call(self, op, args, request_id, timeout):
                self.count += 1
                return {'request_id':request_id,'session_id':'s','status':'outcome_unknown','data':{}}
        with tempfile.TemporaryDirectory() as tmp:
            bridge = Connector()
            shift = Shift(bridge,scope,Audit(Path(tmp)))
            with self.assertRaisesRegex(Review,'unverified_dispatch'):
                shift.change('shop.control',{'action':'close'},lambda:self.fail('Unknown effect requires manual review'))
            self.assertEqual(bridge.count,1)
            self.assertEqual({i.name for i in Path(tmp).iterdir()},
                             {'00001-dispatch-intent.json','00002-dispatch-receipt.json'})
