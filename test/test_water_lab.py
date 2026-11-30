from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integrations'/'dsh'/'legacy'/'bridge'))
from pawnshop_skill_mcp.water_lab import KIT, STRIP, WaterLab, sample_from_panel, strip_marked_used


class Lab(WaterLab):
    def __init__(self):
        self.rows=[{'item_id':i,'label':label,'count':1,'container_id':cid,'window_id':wid,
                    'observation':{'token':'token-'+i}} for i,label,cid,wid in (
            ('kit',KIT,'stock','stock-window'),('strip-1',STRIP,'kit-bag','kit-window'),
            ('strip-2',STRIP,'kit-bag','kit-window'),('raw','桶装水','stock','stock-window'),
            ('guest-water','瓶装水（标准）','front','front-window'),('friend-water','瓶装水（标准）','other','other-window'),
            ('empty','水罐','stock','stock-window'))]
        self.windows=[]
        self.complete=True
        self.opts=[]
        self.used_strips=set()
        self.reads=[]
        self.open_window={'id':'kit-window','open':True,'owner_item_ids':['kit'],'container_ids':['kit-bag'],
                          'can_close':True,'actions':['window_close:kit']}
        self.sample={'available':True,'kind':'water_strip','tool_item_id':'strip-1','item_id':'raw',
                     'source':'actual_native_water_strip_panel','sample_mode':'single_use_strip_snapshot',
                     'scan_sequence':1,'tested':'实测：铁锈水','labelled':'标签：铁锈水','purity_display':'纯度 93.5%'}
        self.sample_open=False
        self.target_ok=True

    def state(self,key):
        return {'data':{'items': self.rows,'windows':{'entries':self.windows},'containers':[
            {'container_id':'kit-bag','window_id':'kit-window','members':['strip-1','strip-2'],'content_complete':self.complete}]}[key]}

    def read(self,op,args):
        self.reads.append(op)
        if op=='items.targets':
            return {'source_item_id':args['item_id'],'target_item_id':args['target_item_id'],
                    'native_may':True,'native_can':self.target_ok and args['target_item_id']!='empty'}
        if op=='tools.read':
            return self.sample if self.sample_open else {'available':False}
        raise AssertionError(op)

    def trade(self):
        return {'cash':550,'containers':{'stock':'stock'},'goods':[{'item_id':'guest-water','side':'front'}]}

    def describe_item(self,row):
        return row

    def project(self, *, allow=True, preflight=False):
        self.opts=[]
        public={}
        def add(kind,label,op,args,proof,detail,**spec):
            self.opts.append({'kind':kind,'op':op,'args':args,'proof':proof,**detail,**spec})
        actions={'state_version':2,'data':[{'id':'window_close:kit','input':'click','label':'关闭窗口：'+KIT}]}
        self.water_lab(public,add,self.trade(),550,actions,lambda row:row['item_id'],can_open=allow,preflight=preflight)
        return public.get('water_lab',{}), self.opts


class TestWaterLab(unittest.TestCase):
    def test_opens_only_bound_player_kit_and_does_not_measure(self):
        lab=Lab()
        state,[option]=lab.project()
        self.assertEqual(option['kind'],'open_strip_kit')
        self.assertEqual(option['args'],{'item_id':'kit','item_token':'token-kit','open':True})
        self.assertFalse(lab.reads)
        self.assertIsNone(option['proof']())
        lab.windows=[lab.open_window]
        self.assertTrue(option['proof']()['strip_kit_open'])

    def test_full_kit_and_exact_native_target_expose_one_unit_cost(self):
        lab=Lab(); lab.windows=[lab.open_window]
        state,opts=lab.project()
        self.assertEqual(state['fresh_strips'],2)
        self.assertEqual([o['item_ref'] for o in opts if o['kind']=='test_water_strip'],['raw','guest-water'])
        test=next(o for o in opts if o['item_ref']=='raw')
        self.assertEqual(test['strip_cost'],1)
        self.assertEqual(test['args'],{'item_id':'strip-1','item_token':'token-strip-1',
            'target_item_id':'raw','target_item_token':'token-raw'})
        self.assertIsNone(test['proof']())
        lab.sample_open=True
        self.assertEqual(test['proof']()['water_strip_sample']['purity_display'],'纯度 93.5%')
        lab.used_strips.add('strip-1')
        state,opts=lab.project(preflight=True)
        self.assertEqual(state['fresh_strips'],1)
        self.assertEqual(next(o['strip_ref'] for o in opts if o['kind']=='test_water_strip'),'strip-2')
        lab.target_ok=False
        self.assertEqual([o['kind'] for o in lab.project()[1]],['close_strip_kit'])
        lab.target_ok=True; lab.complete=False
        state,opts=lab.project()
        self.assertIsNone(state['fresh_strips'])
        self.assertEqual([o['kind'] for o in opts],['close_strip_kit'])

    def test_result_closes_separately_and_verifies_no_relabel_button(self):
        lab=Lab(); lab.windows=[lab.open_window]
        lab.strip_binding=('strip-1','raw','raw'); lab.sample_open=True
        state,[close]=lab.project(allow=False)
        self.assertEqual(state['state'],'strip_result')
        self.assertEqual(close['args'],{'kind':'water_strip'})
        self.assertIsNone(close['proof']())
        lab.sample_open=False
        self.assertTrue(close['proof']()['strip_panel_closed'])

    def test_original_tooltip_proves_one_fresh_instance_became_used(self):
        a={'item_id':'strip-1','count':1,'text':'<b>'+STRIP+'</b>\n……'}
        b={**a,'text':'<b>'+STRIP+'（已使用）</b>'}
        proof={'source_before':a,'source_after':b}
        self.assertTrue(strip_marked_used(proof,'strip-1'))
        self.assertFalse(strip_marked_used(proof,'another-strip'))
        self.assertFalse(strip_marked_used({**proof,'source_after':a},'strip-1'))

    def test_reject_unbound_or_unrendered_panel(self):
        lab=Lab(); row=lab.sample
        self.assertTrue(sample_from_panel(row,'strip-1','raw'))
        self.assertIsNone(sample_from_panel(row,'strip-1','another'))
        for changed in ({'source':'tooltip'}, {'purity_display':'纯度 …'}, {'scan_sequence':0}, {'sample_mode':'live'}):
            self.assertIsNone(sample_from_panel(row|changed,'strip-1','raw'))


if __name__=='__main__':
    unittest.main()
