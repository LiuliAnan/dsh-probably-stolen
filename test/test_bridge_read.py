import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('pawnshop_observe',Path(__file__).resolve().parents[1]/'integrations'/'dsh'/'legacy'/'bridge'/'observe.py')
observe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(observe)
ITEM='instance:'+'a'*32+':12'
SCOPE = {'session_id':'fixture','slot_id':4,'run_id':'current'}


class Fixture:
    def __init__(self, day=3, next_day=3, supported=True):
        self.day,self.next_day,self.supported = day,next_day,supported
        self.calls = []

    def water_appearance(self, ident):
        self.calls.append(('appearance',ident))
        return {'available':True,'identity':SCOPE,'color_family':'dark','is_measurement':False}

    def water_memory(self, ident):
        self.calls.append(('memory',ident))
        return {'available':False,'identity':SCOPE,'reason':'no_same_session_sample'}

    def observe(self, name):
        self.calls.append(name)
        data = {'day_counter':self.day if self.calls.count('run')==1 else self.next_day,
                'supported':self.supported} if name=='run' else {'ready':True, 'native_dev_mode':False, **SCOPE}
        if name=='capabilities':
            data = {'operations':['trade.inspect']*20 + ['water.inspect','action.execute'], 'resources':['run']}
        return {'available':True,'identity':SCOPE,'data':data}


def read(game, resource='trade', **kwargs):
    return observe.bridge_read({'op':'bridge_read','resource':resource,**kwargs},game,lambda run:run['supported'])


class BridgeTest(unittest.TestCase):
    def test_valid_read_is_bracketed(self):
        game=Fixture()
        result=read(game,expected={'identity':SCOPE,'day':3})
        self.assertEqual(game.calls,['run','trade','run','heartbeat'])
        self.assertEqual(result['operation'],'trade.inspect')
        self.assertEqual(result['day'],3)
        self.assertTrue(result['available'])

    def test_unsupported_and_changing_run_not_returned(self):
        game=Fixture(supported=False)
        self.assertEqual(read(game)['reason'],'outside_supported_water_profile')
        self.assertEqual(game.calls,['run'])
        game=Fixture(next_day=4)
        self.assertEqual(read(game)['reason'],'bridge_round_scope_changed')
        game=Fixture(day=4)
        self.assertEqual(read(game,expected={'identity':SCOPE,'day':3})['reason'],'bridge_round_scope_changed')
        self.assertEqual(game.calls,['run'])

    def test_capabilities_not_action_permission(self):
        result=read(Fixture(),'capabilities')
        self.assertEqual(result['operation'],'capabilities.list')
        self.assertFalse(result['operations_execution_enabled_here'])
        self.assertEqual(result['data']['operations'][-1],'action.execute')

    def test_water_color_and_memory_are_bracketed_not_a_current_test(self):
        game=Fixture()
        out=read(game,'water_sample',item_id=ITEM,expected={'identity':SCOPE,'day':3})
        self.assertEqual(game.calls,['run',('appearance',ITEM),('memory',ITEM),'run','heartbeat'])
        self.assertEqual(out['data']['appearance']['color_family'],'dark')
        self.assertFalse(out['data']['is_current_purity_test'])
        self.assertFalse(out['data']['memory']['available'])
        self.assertEqual(read(Fixture(next_day=4),'water_sample',item_id=ITEM)['reason'],'bridge_round_scope_changed')
        with self.assertRaisesRegex(ValueError,'invalid_water_item_id'):
            read(Fixture(),'water_sample',item_id='test')
        with self.assertRaisesRegex(ValueError,'invalid_bridge_request'):
            read(Fixture(),'inventory',item_id=ITEM)

    def test_cannot_supply_arbitrary_operation_or_args(self):
        game=Fixture()
        with self.assertRaisesRegex(ValueError,'invalid_bridge_resource'):
            read(game,'trade.sell')
        with self.assertRaisesRegex(ValueError,'invalid_bridge_request'):
            read(game,args={'expected_price':0})
        self.assertEqual(game.calls,[])


if __name__ == '__main__':
    unittest.main()
