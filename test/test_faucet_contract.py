from pathlib import Path
import json
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integrations'/'dsh'/'legacy'/'bridge'))
from keeper_route import ShopkeeperShift
from pawnshop_mcp.shift import Review

ROW=json.loads((Path(__file__).parent/'fixtures'/'live-383-water-fill-ordinary.json').read_text(encoding='utf-8'))


def bench(data=ROW):
    item=data['visible_before']['item_id']
    s=ShopkeeperShift.__new__(ShopkeeperShift)
    s.read=Mock(side_effect=[data['visible_before'],data['visible_after']]);s.change=Mock(return_value=data['receipt']);s.visible=Mock(return_value={'item_id':'tap'})
    s.state=Mock(return_value={'state_version':9,'data':[{'item_id':item,'count':1,'container_id':'s','observation':{'token':'native-token'}}]})
    s.args_for=Mock();s.usable=Mock(return_value=True)
    return s,item


class OrdinaryFaucetTests(unittest.TestCase):
    def test_real_ordinary_bottle_receipt_without_graduated_fields(self):
        s,item=bench()
        self.assertNotIn('after_ml',ROW['receipt'])
        self.assertEqual(s.fill_night_measure('s',item,None,{'item_id':'tap'},False),'铁锈水')
        s.change.assert_called_once_with('water.fill',{'item_id':item,'item_token':'native-token','expected_state_version':9})

    def test_fresh_visible_effect_and_native_verification_are_both_mandatory(self):
        for change in (ROW|{'visible_after':ROW['visible_before']},ROW|{'receipt':ROW['receipt']|{'after_ml':500}},
                       ROW|{'receipt':ROW['receipt']|{'verified':False}},ROW|{'visible_after':ROW['visible_after']|{'item_id':'other'}}):
            with self.subTest(change=change), self.assertRaisesRegex(Review,'faucet_output_unverified'):
                s,item=bench(change);s.fill_night_measure('s',item,None,{'item_id':'tap'},False)
                self.assertEqual(s.change.call_count,1)

    def test_nonempty_vessel_is_never_refilled_to_retry_previous_native_action(self):
        s,item=bench(ROW|{'visible_before':ROW['visible_after']})
        with self.assertRaisesRegex(Review,'empty_measuring_bottle'):
            s.fill_night_measure('s',item,None,{'item_id':'tap'},False)
        s.change.assert_not_called()


if __name__=='__main__':
    unittest.main()
