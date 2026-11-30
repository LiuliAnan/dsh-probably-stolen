from pathlib import Path
from runpy import run_path
import unittest

plan=run_path(str(Path(__file__).resolve().parents[1]/'integrations'/'dsh'/'legacy'/'bridge'/'water_blend_bench.py'))['blend_plan']
BASE={'fine_ml':1000,'fine_capacity_ml':2000,'fine_display':'99.39','basic_ml':750,'basic_display':'98.00'}


class BlendBench(unittest.TestCase):
    def test_guide_example_is_backed_off_from_threshold_and_uses_whole_measures(self):
        result=plan(**BASE,max_cycles=100)
        self.assertEqual((result['add_ml'],result['cycles'],result['transfers']), (300,12,24))
        self.assertEqual(result['projected_low_pp'],'99.059')
        self.assertEqual(result['limiting'],['purity'])
        self.assertIs(result['executable'], False)

    def test_small_machine_output_and_true_pure_are_not_blend_feed(self):
        for reading in ('99.01','99.90','100.00'):
            with self.subTest(reading=reading):
                self.assertEqual(plan(**(BASE|{'fine_display':reading}))['add_ml'],0)

    def test_keep_basic_bottles_and_respect_package_space(self):
        self.assertEqual(plan(**(BASE|{'fine_capacity_ml':1058}))['add_ml'],50)
        self.assertEqual(plan(**BASE,reserve_basic_ml=716)['add_ml'],25)
        self.assertEqual(plan(**BASE,reserve_basic_ml=726)['add_ml'],0)
        self.assertEqual(plan(**BASE,measure_ml=5,max_cycles=4)['add_ml'],20)

    def test_do_not_accept_fake_precision_or_fake_meter(self):
        for changes in ({'fine_display':'NaN'},{'fine_display':'99.399'},{'basic_display':98.0},{'measure_ml':50}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                plan(**(BASE|changes))
