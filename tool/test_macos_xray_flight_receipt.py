import unittest

from measure_macos_xray_flight_receipt import LEGS, rss_receipt


class FlightRSSReceiptTests(unittest.TestCase):
    def legs(self, before_arm, traffic_start, peak):
        return [
            {'policy': label, 'flight_recorder': {'rss_before_arm_mib': arm},
             'minutes': [{'rss_start_mib': start}], 'client_rss_peak_mib': high}
            for label, arm, start, high in zip(LEGS, before_arm, traffic_start, peak)
        ]

    def test_pre_arm_budget_catches_growth_hidden_by_absolute_peak_and_post_arm_baseline(self):
        legs = self.legs([310, 280, 330], [310, 294, 330], [313, 296, 333])
        result = rss_receipt(legs)
        self.assertEqual(result['basis'], 'before_arm')
        self.assertEqual(result['peak_growth_delta_mib'], 13)
        self.assertFalse(result['within_budget'])
        self.assertEqual(result['legs'][1]['traffic_only_growth_mib'], 2)

    def test_legacy_reports_use_each_traffic_start(self):
        legs = self.legs([None] * 3, [300, 290, 330], [303, 294, 333])
        result = rss_receipt(legs)
        self.assertEqual(result['basis'], 'traffic_start_legacy')
        self.assertEqual(result['peak_growth_delta_mib'], 1)
        self.assertTrue(result['within_budget'])

    def test_mixed_baselines_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Mixed RSS baselines'):
            rss_receipt(self.legs([300, None, 330], [300, 290, 330], [303, 294, 333]))
