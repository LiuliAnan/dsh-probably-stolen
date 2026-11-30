import json
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integrations'/'dsh'/'legacy'/'bridge'))
import operating_policy as economy
import field_policy as field
from keeper_route import ShopkeeperShift
from water_diagnostics import SCANNER, SOURCE, aqua_sample, same_lot
from pawnshop_mcp.shift import Review

ROW={'available':True,'source':SOURCE,'sample_mode':'live_refresh','tool_item_id':'scan','item_id':'bottle',
     'scan_sequence':2,'tested':'[已检测]\n99.01%\n优质水','labelled':'[已贴标] 铁锈水',
     'components':[{'name':'化学污染物','amount_display':'7.43mL','percent_display':'0.99'}]}


def memo(row=ROW, *, splits=0):
    return {'valid':True,'item_id':'bottle','water_memory':{'available':True,'historical':True,
        'current_measurement':False,'scope':'same_observation_session_and_liquid_lot',
        'split_count':splits,'rounding_allowance_pp':.01 if splits else 0,'evidence':row}}


class AquaBench(ShopkeeperShift):
    def __init__(self):
        self.items=[{'item_id':'someone-elses','label':SCANNER,'container_id':'front','count':1},
                    {'item_id':'scan','label':SCANNER,'container_id':'stock','count':1}]
        self.audit=Mock();self.aquascan_reads=0;self.open=False;self.ops=[]
    def state(self,k):return {'data':self.items}
    def field_strip_inventory(self,stock):return None,0
    def read(self,op,args):
        assert op=='water.inspect' and args=={'item_id':'bottle'}
        return ROW | {'available':self.open}
    def apply(self, tool, target, proof):
        self.ops.append((tool,target));self.open=True
        assert proof()
    def change(self, op,args,proof):
        self.ops.append(op);self.open=False
        assert proof()


class DiagnosticTests(unittest.TestCase):
    def test_localized_native_binding_and_components_not_grade_proxy(self):
        self.assertEqual(aqua_sample(ROW,'scan','bottle')['grade'],'优质水')
        self.assertEqual(aqua_sample(ROW,'scan','bottle')['components'],ROW['components'])
        invalid=(ROW|{'item_id':'other'},ROW|{'source':'guide'},ROW|{'tested':'[已检测] 99.01% 纯水'},
                 ROW|{'tested':'[已检测] 99.01% 99.00% 优质水'},ROW|{'tested':'[已检测] 优质水'})
        for row in invalid:
            with self.subTest(row=row), self.assertRaises(Review):aqua_sample(row,'scan','bottle')

    def test_real_scanner_bought_from_jackson_reading(self):
        row=json.loads((Path(__file__).parent/'fixtures'/'live-382-jackson-aquascan.json').read_text(encoding='utf-8'))['data']
        sample=aqua_sample(row,row['tool_item_id'],row['item_id'])
        self.assertEqual((sample['grade'],sample['purity'],sample['label']),('基础水','98.00','基础水'))
        self.assertTrue(sample['components'])

    def test_owned_reusable_tool_works_with_zero_strips_and_panel_is_closed(self):
        s=AquaBench()
        self.assertEqual(s.field_retail_test_supply('stock'),(None,True))
        with patch('keeper_route.time.sleep'):
            result=s.field_measure('bottle',None,'stock')
        self.assertFalse(result['current_measurement'])
        self.assertEqual(s.ops,[('scan','bottle'),'water.close'])
        self.assertEqual(s.aquascan_reads,1)
        s.items.pop()
        self.assertEqual(s.field_retail_test_supply('stock'),(None,False))
        with self.assertRaisesRegex(Review,'tool_no_longer_exposed'):s.field_measure('bottle',None,'stock')

    def test_verified_scanner_only_removes_strip_cost_for_its_own_finished_bottle(self):
        s=aqua_sample(ROW,'scan','bottle')
        lot={'origin':'starter','amount_ml':750,'strips_used':0,'product':s,'final_id':'bottle'}
        a=economy.sale_economics(economy.DEFAULT,lot,5,57,unreserved_cash=100)
        self.assertTrue(a['allowed']);self.assertEqual(a['direct_cost_inputs']['test_estimate'],0)
        self.assertFalse(economy.sale_economics(economy.DEFAULT,lot|{'final_id':'other'},5,57,unreserved_cash=100)['allowed'])

    def test_memory_is_historical_and_never_covers_split_or_changed_lot(self):
        s=aqua_sample(ROW,'scan','bottle');lot={'final_id':'bottle','product':s}
        self.assertTrue(field.carryover_matches(memo(),lot))
        self.assertFalse(same_lot(memo(splits=1),'bottle'))
        self.assertFalse(field.carryover_matches(memo(ROW|{'scan_sequence':3}),lot))

    def test_sizes_skip_only_a_provably_impossible_floor(self):
        batch={'origin':'starter','amount_ml':2000,'strips_used':1,'product':{'grade':'优质水'}}
        self.assertEqual(economy.lowest_affordable_quote(economy.DEFAULT,batch),140)
        self.assertEqual(economy.lowest_affordable_quote(economy.DEFAULT,batch|{'amount_ml':750}),53)
        smaller=batch | {'product':{'grade':'基础水'},'amount_ml':750}
        self.assertEqual(economy.lowest_affordable_quote(economy.DEFAULT,smaller),38)
