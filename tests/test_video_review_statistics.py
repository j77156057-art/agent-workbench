import unittest

from agent_runtime import video_review_statistics as stats


class VideoReviewStatisticsTests(unittest.TestCase):
    def test_wilson_interval_known_ranges(self):
        interval = stats.wilson_interval(8, 10)
        self.assertLess(interval["lower"], 0.5)
        self.assertGreater(interval["upper"], 0.9)
        perfect = stats.wilson_interval(10, 10)
        self.assertAlmostEqual(perfect["upper"], 1.0)
        self.assertGreater(perfect["lower"], 0.7)
        wider = stats.wilson_interval(8, 10, confidence=0.99)
        self.assertLess(wider["lower"], interval["lower"])
        self.assertGreater(wider["upper"], interval["upper"])
        self.assertIsNone(stats.wilson_interval(0, 0))
        with self.assertRaises(ValueError):
            stats.wilson_interval(2, 1)
        with self.assertRaises(ValueError):
            stats.wilson_interval(True, 1)

    def test_fleiss_kappa_perfect_and_disagreement(self):
        self.assertEqual(stats.fleiss_kappa_from_counts([3, 0, 0]), 1.0)
        self.assertAlmostEqual(stats.fleiss_kappa_from_counts([2, 0, 1]), -0.5)
        self.assertAlmostEqual(stats.fleiss_kappa_from_counts([1, 1, 1]), -0.5)
        self.assertIsNone(stats.fleiss_kappa_from_counts([1, 0, 0]))

    def test_pooled_and_macro_fleiss_kappa(self):
        self.assertEqual(
            stats.pooled_fleiss_kappa([[3, 0, 0], [0, 3, 0]]),
            1.0,
        )
        self.assertAlmostEqual(
            stats.pooled_fleiss_kappa([[3, 0, 0], [2, 1, 0]]),
            -0.2,
        )
        self.assertAlmostEqual(
            stats.macro_fleiss_kappa([[3, 0, 0], [2, 1, 0]]),
            0.25,
        )
        self.assertIsNone(stats.pooled_fleiss_kappa([]))
        with self.assertRaises(ValueError):
            stats.pooled_fleiss_kappa([[True, 0, 0]])


if __name__ == "__main__":
    unittest.main()
