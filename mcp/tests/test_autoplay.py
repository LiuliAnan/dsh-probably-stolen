import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from pawnshop_mcp.autoplay import water_run
from pawnshop_mcp.settings import Settings
from pawnshop_mcp.shift import Review, Shift, StaleActionBeforeDispatch, odin_intro_complete

MENU = {'scene':'EmporiumMenu', 'mod_version':'0.17.8', 'developer_enabled':True, 'session_id':'menu-session'}


class InstalledWorkflowTests(TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        root = Path(tmp)
        self.settings = Settings(root/'wiki', root/'data'/'wiki.sqlite')
        self.game = root/'game'
        self.out = root/'out'
        self.verify = self.enterContext(patch('pawnshop_mcp.autoplay.verify_build'))
        self.game_cls = self.enterContext(patch('pawnshop_mcp.autoplay.Game'))
        self.game_cls.return_value.client.return_value.heartbeat.return_value = MENU
        self.create = self.enterContext(patch('pawnshop_mcp.autoplay.create'))
        self.run = self.enterContext(patch('pawnshop_mcp.autoplay.run'))
        self.build = self.enterContext(patch('pawnshop_mcp.autoplay.build'))
        index = self.enterContext(patch('pawnshop_mcp.autoplay.Knowledge'))
        index.return_value.metadata.return_value = {'schema':'1'}
        self.knowledge = self.enterContext(patch('pawnshop_mcp.autoplay.route_knowledge', return_value={'status':'retrieved'}))

    def test_loaded_game_never_creates_or_runs(self):
        self.game_cls.return_value.client.return_value.heartbeat.return_value = MENU | {'ready':True,'slot_id':12}
        with self.assertRaisesRegex(Review, 'main_menu'):
            water_run(self.settings,self.game,'hash',self.out)
        self.build.assert_not_called()
        self.create.assert_not_called()
        self.run.assert_not_called()

    def test_index_and_existing_audit_are_checked_before_creation(self):
        self.out.mkdir()
        with self.assertRaises(FileExistsError):
            water_run(self.settings,self.game,'hash',self.out)
        self.out.rmdir()
        self.knowledge.return_value = {'status':'partial'}
        with self.assertRaisesRegex(Review,'knowledge'):
            water_run(self.settings,self.game,'hash',self.out)
        self.create.assert_not_called()

    def test_bootstrap_passes_real_receipt_and_defaults_and_does_not_claim_completion(self):
        receipt = self.out/'new'/'00005-new-receipt.json'
        def create(*args, **kwargs):
            receipt.parent.mkdir(parents=True)
            receipt.write_text('{"data":{"slot_id":83}}',encoding='utf8')
            return receipt
        def run(*args, **kwargs):
            dest = self.out/'run'
            dest.mkdir()
            (dest/'00002-water-test-summary.json').write_text(json.dumps({
                'day_results':[{'status':'shift_verified','cash_after':579,'day_after':2},
                               {'status':'needs_review','reason':'unknown_effect'}],
                'counter_cleanup_verified':False, 'verified_rent_payments':[], 'customer_refill_verified':False,
                'staples_same_item_resale_verified':False, 'paid_vendor_purchase_verified':False,
                'sustainability_verified':False}),encoding='utf8')
            return 2
        self.create.side_effect = create
        self.run.side_effect = run
        result = water_run(self.settings,self.game,'hash',self.out,name='APIbridge-test-water-run')
        self.build.assert_called_once_with(self.settings.wiki,self.settings.index)
        self.create.assert_called_once_with(self.settings,'APIbridge-test-water-run',self.out/'new',self.game,'hash',profile='water-merchant')
        self.run.assert_called_once_with(self.settings,receipt,self.game,'hash',self.out/'run',7,
                                         allow_bottled_fallback=True,allow_staple_trading=True,probe_vendor_purchase=False)
        self.assertEqual((result['status'],result['verified_days'],result['reason'],result['last_verified_cash']),
                         ('needs_review',1,'unknown_effect',579))
        self.assertFalse(result['game_completed'])


class DialogueCompletionTests(TestCase):
    def test_odin_truncated_speech_uses_tail_and_owned_visible_card(self):
        trade = {'intent':'DIALOGUE','customer_name':'奥丁·哈拉尔德森','greeting_started':True,
                 'observed_customer_speech':['别按报警器。'],
                 'dialogue_history':['---','奥丁·哈拉尔德森: 拿着这张卡片，有货了给我打电话。'],
                 'goods':[{'owned':True,'label':'名片（绿）','side':'front','count':1}],
                 'readiness':{'counter_goods_complete':True}}
        self.assertTrue(odin_intro_complete(trade))
        for other in ({'goods':[]},{'dialogue_history':trade['dialogue_history']+['---']},
                      {'customer_name':'其他人'},{'readiness':{}}):
            self.assertFalse(odin_intro_complete(trade | other))


class NightServiceReplanTests(TestCase):
    def test_bedroll_replan_needs_same_night_closed_shop_and_control(self):
        bed={'id':'bedroll:4'}
        for shop, new_control, blocked in [({'store_state':0},bed,False),
                                           ({'store_state':1},bed,True),
                                           ({'store_state':0},{'id':'bedroll:5'},True)]:
            with self.subTest(shop=shop,control=new_control):
                shift=Mock()
                shift.stable_choice.side_effect=[({'state_version':41},bed),({'state_version':42},new_control)]
                shift.state.return_value={'data':{'day_counter':4}}
                shift.trade.return_value=shop
                shift.click.side_effect=[StaleActionBeforeDispatch('stale'),None]
                if blocked:
                    with self.assertRaises(Review):
                        Shift.open_night_services(shift,4,lambda:{'available':False})
                    shift.audit.log.assert_not_called()
                else:
                    Shift.open_night_services(shift,4,lambda:{'available':False})
                    shift.audit.log.assert_called_once()
                self.assertEqual(shift.click.call_count,1 if blocked else 2)
