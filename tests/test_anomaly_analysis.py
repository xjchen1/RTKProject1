import unittest

import pandas as pd

from rtk_project.anomaly_analysis import (
    AnomalyRules,
    anomaly_mask,
    detect_anomaly_segments,
)


class AnomalySegmentationTests(unittest.TestCase):
    def test_merges_high_distance_epochs_with_gap_at_most_three_seconds(self):
        index = pd.date_range("2026-04-16 07:11:31", periods=8, freq="s")
        matched = pd.DataFrame(
            {"distance_m": [0.0, 6.0, 0.0, 7.0, 0.0, 0.0, 0.0, 8.0]},
            index=index,
        )

        result = detect_anomaly_segments("主站", matched)

        self.assertEqual(len(result), 2)
        self.assertEqual(result.iloc[0]["开始时间"], index[1])
        self.assertEqual(result.iloc[0]["结束时间"], index[3])
        self.assertEqual(result.iloc[0]["异常历元数"], 2)
        self.assertEqual(result.iloc[0]["区段历元数"], 3)

    def test_ten_seconds_is_short_and_more_than_ten_is_persistent(self):
        index = pd.date_range("2026-04-16 07:11:31", periods=26, freq="s")
        matched = pd.DataFrame({"distance_m": 0.0}, index=index)
        matched.loc[index[0:11], "distance_m"] = 6.0
        matched.loc[index[14:26], "distance_m"] = 7.0

        result = detect_anomaly_segments("从站2", matched)

        self.assertEqual(result["异常类型"].tolist(), ["短时异常段", "持续异常段"])
        self.assertEqual(result["持续时间_s"].tolist(), [10.0, 11.0])

    def test_anomaly_mask_covers_full_merged_interval(self):
        index = pd.date_range("2026-04-16 07:11:31", periods=5, freq="s")
        matched = pd.DataFrame({"distance_m": [0.0, 6.0, 0.0, 7.0, 0.0]}, index=index)
        detail = detect_anomaly_segments("主站", matched)

        mask = anomaly_mask(index, detail)

        self.assertEqual(mask.tolist(), [False, True, True, True, False])


if __name__ == "__main__":
    unittest.main()
