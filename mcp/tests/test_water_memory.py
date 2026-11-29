import unittest
from unittest.mock import Mock

from pawnshop_mcp.water_memory import read_item_water_memory
from pawnshop_mcp.water_route import VENDOR, WaterShift, reusable_raw


class WaterMemoryTests(unittest.TestCase):
    def sample(self, purity='90.86%', grade='铁锈水', splits=2, allowance=.004):
        return {'item_id':'raw','valid':True,'water_memory':{'available':True,'historical':True,
            'current_measurement':False,'scope':'same_observation_session_and_liquid_lot','split_count':splits,
            'rounding_allowance_pp':allowance,'evidence':{'item_id':'raw','available':True,
            'kind':'water_strip','tool_item_id':'strip','scan_sequence':2,'source':'actual_native_water_strip_panel',
            'sample_mode':'single_use_strip_snapshot','tested':grade,'labelled':grade,'purity_display':purity}}}

    def test_use_verified_lot_remainder_as_history(self):
        row = reusable_raw(self.sample(),'raw')
        self.assertTrue(row['historical'])
        self.assertFalse(row['current_measurement'])
        self.assertEqual(row['strip_id'],'strip')
        self.assertEqual(row['grade'],'铁锈水')

    def test_boundary_and_wrong_container_require_new_result(self):
        self.assertIsNone(reusable_raw(self.sample(purity='90.01%'),'raw'))
        self.assertIsNone(reusable_raw(self.sample(),'different'))
        row = self.sample(purity='90.00%', splits=0, allowance=0)
        self.assertIsNotNone(reusable_raw(row,'raw'))

    def test_mutation_or_reload_history_never_certifies_current_batch(self):
        row = self.sample()
        evidence = row['water_memory']['evidence']
        row['water_memory'] = {'available':False,'reason':'liquid_changed_since_sample'}
        row['knowledge'] = {'item_id':'raw','records':[{'evidence':evidence}]}
        self.assertIsNone(reusable_raw(row,'raw'))
        self.assertEqual(read_item_water_memory(row,'raw')['history_only'][0]['tested'],'铁锈水')
        row['water_memory']['reason'] = 'no_same_session_sample'
        self.assertIsNone(reusable_raw(row,'raw'))

    def test_label_only_reuses_bound_sample_and_reads_real_label(self):
        label = '750 ml / 750 ml\n[标签] 基础水'
        detail = self.sample(purity='98.00%', grade='基础水', splits=0, allowance=0) | {'text':label}
        quote = {'item_id':'raw','quote_id':'fresh','kind':'condition_labels','rows':[{'category':'水质纯度',
                 'options':['优质水（价值：+50%）','基础水（价值：0%）','幽灵水（价值：-33%）']}]}
        profile = {'item_id':'raw','grade':'基础水','label':'幽灵水','purity':'98.00','strip_id':'strip','scan_sequence':2}
        shift = Mock()
        shift.info.return_value = label.replace('基础水','幽灵水')
        shift.read.side_effect = [quote, detail]
        shift.change.side_effect = [{}, {'open':False}]
        fixed = WaterShift.label_bottle(shift, profile, 'labeler', 'box')
        self.assertEqual(fixed['label'], '基础水')
        shift.scan.assert_not_called()
        shift.read.side_effect = [quote, detail | {'text':label.replace('[标签]', '[已检测]')}]
        shift.change.side_effect = [{}, {'open':False}]
        WaterShift.label_bottle(shift, profile, 'labeler', 'box')
        shift.scan.assert_called_once_with('raw', 'box')

    def test_already_sampled_vendor_bottle_does_not_cost_another_strip(self):
        shift = Mock(production_pause=None,purchase=None)
        trade = {'customer_name':VENDOR,'containers':{'stock':'stock'},'cash':550,
                 'goods':[{'item_id':'raw','side':'front','label':'瓶装水（小）','owned':False,'count':1}]}
        shift.trade.return_value = trade
        shift.purchase_surface.return_value = trade
        shift.rent.return_value = 200
        detail = self.sample(purity='98.10%', grade='基础水', splits=0, allowance=0) | {'text':'450 ml / 450 ml'}
        shift.read.side_effect = [{'actual_cash':550},detail]
        self.assertFalse(WaterShift.offer_purchase(shift,'seller'))
        shift.scan.assert_not_called()
        shift.change.assert_not_called()
