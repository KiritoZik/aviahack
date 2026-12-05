import unittest

from logistics.evaluation.economics import project


class PilotEconomicsTests(unittest.TestCase):
    def test_presentation_numbers_and_cost_once(self):
        pilot = project("pilot", 200)
        self.assertEqual(pilot.timely_before_kg, 170_000)
        self.assertEqual(pilot.cases[0].logistics_cost_rub, 6_930_000)
        self.assertEqual([case.net_effect_rub for case in pilot.cases], [-2_230_000, -1_520_000])
        scale = project("scale", 2_000)
        self.assertEqual([case.net_effect_rub for case in scale.cases], [-500_000, 6_600_000])
        self.assertEqual([case.emergency_air_kg for case in scale.cases], [80_000, 50_000])

    def test_break_even_is_first_whole_tonne_and_small_cohort_retains_fraction(self):
        for index, case in enumerate(project("scale", 1).cases):
            boundary = case.break_even_cohort_t
            self.assertLess(project("scale", boundary - 1).cases[index].net_effect_rub, 0)
            self.assertGreaterEqual(project("scale", boundary).cases[index].net_effect_rub, 0)
        self.assertEqual(project("pilot", 1).cases[1].replaced_kg, 25)
