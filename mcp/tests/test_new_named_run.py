from copy import deepcopy
from unittest import TestCase

from acceptance.new_named_run import new_selection
from pawnshop_mcp.shift import PROFILE


def catalog():
    return {'scenarios':[{'scenario_id':id,'available':True} for id in ('water_merchant','apprentice')],
            'difficulties':[{'difficulty_id':'normal'}], 'first_run_perks_locked':False,
            'max_perk_points':3, 'base_perk_slots':4,
            'perks':[{'perk_id':id,'point_cost':cost,'slot_delta':0,'incompatible_perk_ids':[]}
                     for id,cost in [('saving',1),('working_pipes',2),('side_street',-1)]]}


class NamedTestProfileTests(TestCase):
    def test_water_merchant_picks_only_reviewed_traits(self):
        menu = catalog()
        original = deepcopy(menu)
        self.assertEqual(new_selection(menu,'water-merchant'),{
            'scenario_id':'water_merchant','difficulty_id':'normal','perk_ids':['saving','working_pipes'],
            'skip_intro':True,'endless_mode':False})
        self.assertEqual(menu,original)

    def test_locked_traits_do_not_change_default_apprentice(self):
        menu = catalog() | {'first_run_perks_locked':True,'perks':[]}
        self.assertEqual(new_selection(menu,'apprentice'),PROFILE)
        with self.assertRaisesRegex(RuntimeError,'locked'):
            new_selection(menu,'water-merchant')

    def test_requires_native_availability_cost_space_and_compatibility(self):
        for bad in [catalog() | {'max_perk_points':2}, catalog() | {'base_perk_slots':1},
                    catalog() | {'difficulties':[]}, catalog() | {'perks':[]},
                    catalog() | {'scenarios':[{'scenario_id':'water_merchant','available':False}]}]:
            with self.assertRaises(RuntimeError):
                new_selection(bad,'water-merchant')
        for changes in ({'point_cost':3}, {'point_cost':True}, {'incompatible_perk_ids':['working_pipes']}):
            bad = catalog()
            bad['perks'][0].update(changes)
            with self.assertRaisesRegex(RuntimeError,'rules_differ'):
                new_selection(bad,'water-merchant')
