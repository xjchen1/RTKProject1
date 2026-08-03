import unittest

import pandas as pd
import rtk_project.anomaly_analysis as anomaly_analysis

from rtk_project.anomaly_analysis import (
    ANOMALY_COLUMNS,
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

    def test_three_second_gap_merges_and_four_second_gap_splits(self):
        index = pd.date_range("2026-04-16 07:11:31", periods=8, freq="s")
        matched = pd.DataFrame(
            {"distance_m": [6.0, 0.0, 0.0, 7.0, 0.0, 0.0, 0.0, 8.0]},
            index=index,
        )

        result = detect_anomaly_segments("主站", matched)

        self.assertEqual(len(result), 2)
        self.assertEqual(result.iloc[0]["开始时间"], index[0])
        self.assertEqual(result.iloc[0]["结束时间"], index[3])
        self.assertEqual(result.iloc[0]["异常历元数"], 2)
        self.assertEqual(result.iloc[1]["开始时间"], index[7])

    def test_distance_equal_to_threshold_is_not_anomalous(self):
        index = pd.date_range("2026-04-16 07:11:31", periods=2, freq="s")
        matched = pd.DataFrame({"distance_m": [5.0, 5.01]}, index=index)

        result = detect_anomaly_segments("主站", matched)

        self.assertEqual(len(result), 1)
        self.assertEqual(result.iloc[0]["开始时间"], index[1])
        self.assertEqual(result.iloc[0]["异常历元数"], 1)

    def test_no_anomaly_returns_empty_result_with_defined_schema(self):
        index = pd.date_range("2026-04-16 07:11:31", periods=2, freq="s")
        matched = pd.DataFrame({"distance_m": [5.0, 4.0]}, index=index)

        result = detect_anomaly_segments("主站", matched)

        self.assertEqual(result.columns.tolist(), ANOMALY_COLUMNS)
        self.assertEqual(len(result), 0)

    def test_interval_statistics_include_bridged_normal_epochs(self):
        index = pd.date_range("2026-04-16 07:11:31", periods=3, freq="s")
        matched = pd.DataFrame({"distance_m": [6.0, 2.0, 10.0]}, index=index)

        result = detect_anomaly_segments("主站", matched)

        self.assertEqual(result.iloc[0]["区段历元数"], 3)
        self.assertAlmostEqual(result.iloc[0]["距离均值_m"], 6.0)
        self.assertAlmostEqual(result.iloc[0]["距离P95_m"], 9.6)
        self.assertAlmostEqual(result.iloc[0]["距离Max_m"], 10.0)

    def test_requires_nat_free_datetime_index(self):
        non_datetime = pd.DataFrame({"distance_m": [6.0]}, index=pd.Index([1]))
        with self.assertRaisesRegex(ValueError, "matched index must be a NaT-free DatetimeIndex"):
            detect_anomaly_segments("主站", non_datetime)

        with_nat = pd.DataFrame(
            {"distance_m": [6.0, 7.0]},
            index=pd.DatetimeIndex(["2026-04-16 07:11:31", pd.NaT]),
        )
        with self.assertRaisesRegex(ValueError, "matched index must be a NaT-free DatetimeIndex"):
            detect_anomaly_segments("主站", with_nat)


class AnomalySummaryTests(unittest.TestCase):
    def setUp(self):
        start = pd.Timestamp("2026-04-16 07:11:32")
        persistent_start = pd.Timestamp("2026-04-16 07:20:00")
        self.detail = pd.DataFrame(
            [
                {
                    "对象": "主站",
                    "异常类型": "短时异常段",
                    "开始时间": start,
                    "结束时间": start + pd.Timedelta(seconds=2),
                    "区段历元数": 3,
                    "距离Max_m": 8.0,
                },
                {
                    "对象": "主站",
                    "异常类型": "持续异常段",
                    "开始时间": persistent_start,
                    "结束时间": persistent_start + pd.Timedelta(seconds=11),
                    "区段历元数": 12,
                    "距离Max_m": 14.5,
                },
                {
                    "对象": "从站2",
                    "异常类型": "持续异常段",
                    "开始时间": persistent_start - pd.Timedelta(minutes=1),
                    "结束时间": persistent_start - pd.Timedelta(seconds=45),
                    "区段历元数": 16,
                    "距离Max_m": 11.0,
                },
            ]
        )

    def test_summarizes_short_and_persistent_segments_for_all_vehicles(self):
        self.assertTrue(hasattr(anomaly_analysis, "summarize_anomaly_segments"))
        summary = anomaly_analysis.summarize_anomaly_segments(self.detail)

        self.assertEqual(summary["对象"].tolist(), ["主站", "从站1", "从站2"])
        main = summary.set_index("对象").loc["主站"]
        self.assertEqual(int(main["短时异常段数"]), 1)
        self.assertEqual(int(main["持续异常段数"]), 1)
        self.assertEqual(int(main["异常区段历元数"]), 15)
        self.assertEqual(float(main["最大垂直股道距离_m"]), 14.5)

        rover1 = summary.set_index("对象").loc["从站1"]
        self.assertEqual(int(rover1["短时异常段数"]), 0)
        self.assertEqual(int(rover1["持续异常段数"]), 0)
        self.assertEqual(int(rover1["异常区段历元数"]), 0)
        self.assertTrue(pd.isna(rover1["最大垂直股道距离_m"]))

    def test_persistent_intervals_include_only_persistent_rows_and_all_vehicles(self):
        self.assertTrue(hasattr(anomaly_analysis, "persistent_intervals_by_vehicle"))
        intervals = anomaly_analysis.persistent_intervals_by_vehicle(self.detail)

        self.assertEqual(list(intervals), ["主站", "从站1", "从站2"])
        self.assertEqual(
            intervals["主站"],
            [
                (
                    pd.Timestamp("2026-04-16 07:20:00"),
                    pd.Timestamp("2026-04-16 07:20:11"),
                )
            ],
        )
        self.assertEqual(intervals["从站1"], [])
        self.assertEqual(
            intervals["从站2"],
            [
                (
                    pd.Timestamp("2026-04-16 07:19:00"),
                    pd.Timestamp("2026-04-16 07:19:15"),
                )
            ],
        )


if __name__ == "__main__":
    unittest.main()
