import unittest
from unittest.mock import Mock

from pawnshop_mcp.bridge import Game
from pawnshop_mcp.water_appearance import from_item_detail
from pawnshop_mcp.water_route import WaterShift, VENDOR


ID = 'instance:test:12'
TOKEN = ID + '@2'


def detail(**visual):
    return {'item_id':ID,'item_token':TOKEN,'valid':True,'text':'450 ml / 450 ml', 'water_appearance':{
        'available':True,'source':'native_visible_liquid_overlay','sprite':'small_dark_100','color_family':'dark',
        'tint_rgb':'#69A499','declared_label':'基础水','assessment':'suspected_overlabel',
        'is_measurement':False,'strip_used':False, **visual}}


class VisualWaterTests(unittest.TestCase):
    def test_native_visual_is_returned_but_hidden_fields_are_not_forwarded(self):
        cue = from_item_detail(detail(purity='97.13', actual_grade='幽灵水'), ID, TOKEN)
        self.assertEqual(cue['assessment'],'suspected_overlabel')
        self.assertFalse(cue['strip_used'])
        self.assertFalse(cue['is_measurement'])
        self.assertNotIn('purity', cue)
        self.assertNotIn('actual_grade', cue)

    def test_missing_unbound_or_contradictory_data_is_not_visual_evidence(self):
        for row, ident, token in (
                (detail(), 'another', TOKEN), (detail(), ID, ID + '@3'),
                (detail(is_measurement=True), ID, TOKEN), (detail(sprite='small_hl_100'), ID, TOKEN),
                (detail(sprite='small_blue_100', color_family='blue'), ID, TOKEN),
                (detail(tint_rgb='bad'), ID, TOKEN), (detail() | {'valid':False}, ID, TOKEN)):
            with self.subTest(row=row, ident=ident, token=token):
                self.assertFalse(from_item_detail(row, ident, token)['available'])
        empty = detail() | {'water_appearance':{'available':False,'reason':'empty_container',
                                                'is_measurement':False,'strip_used':False}}
        self.assertEqual(from_item_detail(empty,ID)['reason'],'empty_container')
        self.assertEqual(from_item_detail({'item_id':ID,'valid':True}, ID)['reason'],
                         'native_water_appearance_not_supported')

    def test_native_dark_family_can_be_only_borderline(self):
        cue = from_item_detail(detail(tint_rgb='#68A89D', assessment='ambiguous_dark_tint'), ID, TOKEN)
        self.assertEqual(cue['assessment'],'ambiguous_dark_tint')
        from pawnshop_mcp.water_appearance import SKIP
        self.assertNotIn(cue['assessment'], SKIP)

    def test_read_only_mcp_adapter_checks_run_scope(self):
        client = Mock()
        hb = {'session_id':'s','run_id':'r','slot_id':123,'ready':True,'native_dev_mode':False}
        client.heartbeat.return_value = hb
        client.call.return_value = {'session_id':'s','status':'completed','request_id':'q','data':detail()}
        g = Game(None, test_client=client)
        self.assertEqual(g.water_appearance(ID,TOKEN)['assessment'],'suspected_overlabel')
        client.call.assert_called_once_with('items.detail', {'item_id':ID,'item_token':TOKEN}, timeout=8)
        client.heartbeat.side_effect = [hb, hb | {'run_id':'another'}]
        self.assertEqual(g.water_appearance(ID)['reason'],'observation_identity_changed')

    def test_vendor_discoloration_never_reaches_strip_or_payment(self):
        for result, label in (('suspected_overlabel','基础水'), ('discolored','幽灵水')):
            with self.subTest(result=result):
                shift = Mock(production_pause=None,purchase=None)
                trade = {'customer_name':VENDOR,'containers':{'stock':'stock'},'cash':550,
                         'goods':[{'item_id':ID,'side':'front','label':'瓶装水（小）','owned':False,'count':1}]}
                shift.trade.return_value = trade
                shift.purchase_surface.return_value = trade
                shift.rent.return_value = 200
                shift.read.side_effect = [{'actual_cash':550},detail(assessment=result,declared_label=label)]
                self.assertFalse(WaterShift.offer_purchase(shift,'water-seller'))
                shift.scan.assert_not_called()
                shift.change.assert_not_called()
                args, kw = shift.customer_plan.call_args
                self.assertEqual(args[1:],('skip_discolored_water_without_strip',result))
                self.assertEqual(kw['offered_item_id'], ID)
                self.assertFalse(kw['water_appearance']['strip_used'])
