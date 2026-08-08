import inspect
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
import xarray as xr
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


class CoordinatePassageTests(unittest.TestCase):
    START = (116.51408296, 39.99858623)
    END = (116.51619254, 40.00014143)

    def trajectory(self, times, coordinates):
        return pd.DataFrame(
            {"lon": [point[0] for point in coordinates], "lat": [point[1] for point in coordinates]},
            index=pd.DatetimeIndex(times),
        )

    def point_cross_track_from_start(self, cross_m):
        radius_m = 6371008.8
        reference_lon = (self.START[0] + self.END[0]) / 2.0
        reference_lat = (self.START[1] + self.END[1]) / 2.0
        start_x, start_y = anomaly_analysis._local_xy(
            [self.START[0]], [self.START[1]], reference_lon, reference_lat
        )
        end_x, end_y = anomaly_analysis._local_xy(
            [self.END[0]], [self.END[1]], reference_lon, reference_lat
        )
        vx = end_x[0] - start_x[0]
        vy = end_y[0] - start_y[0]
        length = float(np.hypot(vx, vy))
        point_x = start_x[0] - vy / length * cross_m
        point_y = start_y[0] + vx / length * cross_m
        lon = reference_lon + np.degrees(
            point_x / (radius_m * np.cos(np.radians(reference_lat)))
        )
        lat = reference_lat + np.degrees(point_y / radius_m)
        return float(lon), float(lat)

    def test_finds_same_coordinate_segment_at_different_vehicle_times(self):
        main_times = pd.DatetimeIndex(["2026-04-16 07:18:06", "2026-04-16 07:18:37"])
        rover_times = pd.DatetimeIndex(["2026-04-16 07:21:05", "2026-04-16 07:21:36"])
        main = self.trajectory(main_times, [self.START, self.END])
        rover = self.trajectory(rover_times, [self.START, self.END])

        main_pass = anomaly_analysis.find_coordinate_segment_passes(
            "主站", main, [(1, main_times.min(), main_times.max())], self.START, self.END
        )
        rover_pass = anomaly_analysis.find_coordinate_segment_passes(
            "从站1", rover, [(1, rover_times.min(), rover_times.max())], self.START, self.END
        )

        self.assertEqual(main_pass.iloc[0]["进入时间"], main_times[0])
        self.assertEqual(rover_pass.iloc[0]["进入时间"], rover_times[0])
        self.assertNotEqual(main_pass.iloc[0]["进入时间"], rover_pass.iloc[0]["进入时间"])

    def test_corridor_excludes_lateral_and_longitudinal_outside_points(self):
        midpoint = ((self.START[0] + self.END[0]) / 2, (self.START[1] + self.END[1]) / 2)
        far_lateral = (midpoint[0] + 0.001, midpoint[1] - 0.001)
        beyond_end = (self.END[0] + (self.END[0] - self.START[0]), self.END[1] + (self.END[1] - self.START[1]))

        mask = anomaly_analysis.coordinate_corridor_mask(
            [self.START[0], midpoint[0], far_lateral[0], beyond_end[0]],
            [self.START[1], midpoint[1], far_lateral[1], beyond_end[1]],
            self.START,
            self.END,
        )

        self.assertEqual(mask.tolist(), [True, True, False, False])

    def test_reverse_pass_and_reversed_endpoint_arguments_are_supported(self):
        times = pd.date_range("2026-04-16 07:18:00", periods=2, freq="20s")
        reverse = self.trajectory(times[::-1], [self.START, self.END])

        result = anomaly_analysis.find_coordinate_segment_passes(
            "从站2", reverse, [(2, times.min(), times.max())], self.END, self.START
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(result.iloc[0]["进入时间"], times.min())
        self.assertEqual(result.iloc[0]["离开时间"], times.max())

    def test_sorts_and_deduplicates_time_and_reports_solution_gap(self):
        start = pd.Timestamp("2026-04-16 07:18:00")
        times = [start + pd.Timedelta(seconds=20), start, start, start + pd.Timedelta(seconds=10)]
        coordinates = [self.END, self.START, self.START, ((self.START[0] + self.END[0]) / 2, (self.START[1] + self.END[1]) / 2)]
        trajectory = self.trajectory(times, coordinates)

        result = anomaly_analysis.find_coordinate_segment_passes(
            "主站", trajectory, [(1, start, start + pd.Timedelta(seconds=20))], self.START, self.END
        )

        self.assertEqual(result.iloc[0]["通过历元数"], 3)
        self.assertEqual(result.iloc[0]["定位解最大间隔_s"], 10.0)
        self.assertTrue(result.iloc[0]["是否定位解中断"])

    def test_empty_single_point_and_one_endpoint_only_return_fixed_schema(self):
        start = pd.Timestamp("2026-04-16 07:18:00")
        cases = [
            pd.DataFrame(columns=["lon", "lat"], index=pd.DatetimeIndex([])),
            self.trajectory([start], [self.START]),
            self.trajectory([start, start + pd.Timedelta(seconds=1)], [self.START, self.START]),
        ]
        for trajectory in cases:
            with self.subTest(rows=len(trajectory)):
                result = anomaly_analysis.find_coordinate_segment_passes(
                    "主站", trajectory, [(1, start, start + pd.Timedelta(minutes=1))], self.START, self.END
                )
                self.assertEqual(result.columns.tolist(), anomaly_analysis.COORDINATE_PASS_COLUMNS)
                self.assertTrue(result.empty)

    def test_multiple_visits_choose_a_complete_same_visit_pair(self):
        start = pd.Timestamp("2026-04-16 07:18:00")
        times = [start, start + pd.Timedelta(seconds=20), start + pd.Timedelta(minutes=3), start + pd.Timedelta(minutes=3, seconds=25)]
        trajectory = self.trajectory(times, [self.START, self.END, self.START, self.END])

        result = anomaly_analysis.find_coordinate_segment_passes(
            "主站", trajectory, [(1, times[0], times[-1])], self.START, self.END
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(result.iloc[0]["进入时间"], times[0])
        self.assertEqual(result.iloc[0]["离开时间"], times[1])

    def test_nearby_visits_never_cross_pair_endpoints_between_visits(self):
        start = pd.Timestamp("2026-04-16 07:18:00")
        fraction_20m = 20.0 / 249.0
        near_end = (
            self.END[0] - (self.END[0] - self.START[0]) * fraction_20m,
            self.END[1] - (self.END[1] - self.START[1]) * fraction_20m,
        )
        near_start = (
            self.START[0] + (self.END[0] - self.START[0]) * fraction_20m,
            self.START[1] + (self.END[1] - self.START[1]) * fraction_20m,
        )
        off_corridor = (self.START[0] + 0.002, self.START[1] - 0.002)
        times = [start + pd.Timedelta(seconds=value) for value in [0, 10, 20, 30, 40]]
        trajectory = self.trajectory(
            times, [self.START, near_end, off_corridor, near_start, self.END]
        )

        result = anomaly_analysis.find_coordinate_segment_passes(
            "主站", trajectory, [(1, times[0], times[-1])], self.START, self.END
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(result.iloc[0]["进入时间"], times[0])
        self.assertEqual(result.iloc[0]["离开时间"], times[1])

    def test_short_solution_gap_does_not_split_one_corridor_visit(self):
        start = pd.Timestamp("2026-04-16 07:18:00")
        trajectory = self.trajectory(
            [start, start + pd.Timedelta(seconds=26)], [self.START, self.END]
        )

        result = anomaly_analysis.find_coordinate_segment_passes(
            "从站2",
            trajectory,
            [(1, start, start + pd.Timedelta(seconds=26))],
            self.START,
            self.END,
        )

        self.assertEqual(len(result), 1)
        self.assertTrue(result.iloc[0]["是否完整通过坐标段"])

    def test_visit_gap_boundary_is_inclusive_at_named_35_seconds(self):
        start = pd.Timestamp("2026-04-16 07:18:00")
        at_boundary = self.trajectory(
            [start, start + pd.Timedelta(seconds=35)], [self.START, self.END]
        )
        beyond_boundary = self.trajectory(
            [start, start + pd.Timedelta(seconds=35, milliseconds=1)],
            [self.START, self.END],
        )

        kept = anomaly_analysis.find_coordinate_segment_passes(
            "主站",
            at_boundary,
            [(1, at_boundary.index.min(), at_boundary.index.max())],
            self.START,
            self.END,
        )
        split = anomaly_analysis.find_coordinate_segment_passes(
            "主站",
            beyond_boundary,
            [(1, beyond_boundary.index.min(), beyond_boundary.index.max())],
            self.START,
            self.END,
        )

        self.assertEqual(anomaly_analysis.MAX_VISIT_GAP_S, 35.0)
        self.assertEqual(len(kept), 1)
        self.assertTrue(split.empty)

    def test_endpoint_candidates_still_obey_lateral_corridor_boundary(self):
        start = pd.Timestamp("2026-04-16 07:18:00")
        on_boundary = self.point_cross_track_from_start(20.0)
        outside = self.point_cross_track_from_start(20.001)

        accepted = anomaly_analysis.find_coordinate_segment_passes(
            "主站",
            self.trajectory([start, start + pd.Timedelta(seconds=20)], [on_boundary, self.END]),
            [(1, start, start + pd.Timedelta(seconds=20))],
            self.START,
            self.END,
        )
        rejected = anomaly_analysis.find_coordinate_segment_passes(
            "主站",
            self.trajectory([start, start + pd.Timedelta(seconds=20)], [outside, self.END]),
            [(1, start, start + pd.Timedelta(seconds=20))],
            self.START,
            self.END,
        )

        self.assertEqual(len(accepted), 1)
        self.assertTrue(rejected.empty)

    def test_passage_default_endpoint_extension_is_ten_metres(self):
        segment_length_m = float(
            anomaly_analysis._endpoint_distance_m(
                [self.END[0]], [self.END[1]], self.START
            )[0]
        )
        fraction_15m = 15.0 / segment_length_m
        beyond_start = (
            self.START[0] - (self.END[0] - self.START[0]) * fraction_15m,
            self.START[1] - (self.END[1] - self.START[1]) * fraction_15m,
        )
        default_mask = anomaly_analysis.coordinate_corridor_mask(
            [beyond_start[0]],
            [beyond_start[1]],
            self.START,
            self.END,
        )
        extended_mask = anomaly_analysis.coordinate_corridor_mask(
            [beyond_start[0]],
            [beyond_start[1]],
            self.START,
            self.END,
            endpoint_extension_m=20.0,
        )

        self.assertFalse(default_mask[0])
        self.assertTrue(extended_mask[0])
        self.assertEqual(
            inspect.signature(anomaly_analysis.find_coordinate_segment_passes)
            .parameters["endpoint_extension_m"]
            .default,
            10.0,
        )

    def test_retains_terminal_partial_pass_only_after_substantial_corridor_progress(self):
        start = pd.Timestamp("2026-04-16 07:44:45")
        quarter = (
            self.START[0] + (self.END[0] - self.START[0]) * 0.4,
            self.START[1] + (self.END[1] - self.START[1]) * 0.4,
        )
        trajectory = self.trajectory(
            [start, start + pd.Timedelta(seconds=14)], [self.START, quarter]
        )

        result = anomaly_analysis.find_coordinate_segment_passes(
            "从站1",
            trajectory,
            [(3, start, start + pd.Timedelta(seconds=15))],
            self.START,
            self.END,
        )

        self.assertEqual(len(result), 1)
        self.assertFalse(result.iloc[0]["是否完整通过坐标段"])

    def test_nonterminal_partial_visit_is_not_reported_as_a_passage(self):
        start = pd.Timestamp("2026-04-16 07:30:00")
        progressed = (
            self.START[0] + (self.END[0] - self.START[0]) * 0.4,
            self.START[1] + (self.END[1] - self.START[1]) * 0.4,
        )
        outside = (self.START[0] + 0.002, self.START[1] - 0.002)
        trajectory = self.trajectory(
            [
                start,
                start + pd.Timedelta(seconds=10),
                start + pd.Timedelta(seconds=20),
            ],
            [self.START, progressed, outside],
        )

        result = anomaly_analysis.find_coordinate_segment_passes(
            "主站",
            trajectory,
            [(2, start, start + pd.Timedelta(seconds=20))],
            self.START,
            self.END,
        )

        self.assertTrue(result.empty)

    def test_numeric_tolerances_reject_nonfinite_and_illegal_zero_or_negative_values(self):
        start = pd.Timestamp("2026-04-16 07:18:00")
        trajectory = self.trajectory(
            [start, start + pd.Timedelta(seconds=1)], [self.START, self.END]
        )
        parameter_values = {
            "endpoint_tolerance_m": [np.nan, np.inf, 0.0, -1.0],
            "lateral_buffer_m": [np.nan, np.inf, 0.0, -1.0],
            "endpoint_extension_m": [np.nan, np.inf, 0.0, -1.0],
            "maximum_visit_gap_s": [np.nan, np.inf, 0.0, -1.0],
            "maximum_passage_duration_s": [np.nan, np.inf, 0.0, -1.0],
            "minimum_partial_progress_fraction": [np.nan, np.inf, 0.0, -1.0, 1.0],
        }
        for parameter, values in parameter_values.items():
            for value in values:
                with self.subTest(parameter=parameter, value=value):
                    with self.assertRaisesRegex(ValueError, "finite|positive|fraction"):
                        anomaly_analysis.find_coordinate_segment_passes(
                            "主站",
                            trajectory,
                            [(1, trajectory.index.min(), trajectory.index.max())],
                            self.START,
                            self.END,
                            **{parameter: value},
                        )

        for value in [np.nan, np.inf, 0.0, -1.0]:
            with self.subTest(corridor_buffer=value):
                with self.assertRaisesRegex(ValueError, "finite|positive"):
                    anomaly_analysis.coordinate_corridor_mask(
                        [self.START[0]],
                        [self.START[1]],
                        self.START,
                        self.END,
                        lateral_buffer_m=value,
                    )

    def test_degenerate_segment_and_invalid_trajectory_have_clear_errors(self):
        start = pd.Timestamp("2026-04-16 07:18:00")
        with self.assertRaisesRegex(ValueError, "distinct"):
            anomaly_analysis.coordinate_corridor_mask([self.START[0]], [self.START[1]], self.START, self.START)
        with self.assertRaisesRegex(ValueError, "lon and lat"):
            anomaly_analysis.find_coordinate_segment_passes(
                "主站", pd.DataFrame(index=pd.DatetimeIndex([start])), [(1, start, start)], self.START, self.END
            )


class ContinuityTests(unittest.TestCase):
    def test_reports_missing_epochs_and_max_gap_for_one_hz_data(self):
        times = pd.DatetimeIndex(
            [
                "2026-04-16 07:20:00",
                "2026-04-16 07:20:01",
                "2026-04-16 07:20:04",
                "2026-04-16 07:20:05",
            ]
        )

        result = anomaly_analysis.continuity_metrics(
            times,
            pd.Timestamp("2026-04-16 07:20:00"),
            pd.Timestamp("2026-04-16 07:20:05"),
            1.0,
        )

        self.assertEqual(result["理论历元数"], 6)
        self.assertEqual(result["实际历元数"], 4)
        self.assertEqual(result["缺失历元数"], 2)
        self.assertEqual(result["最大时间间隔_s"], 3.0)
        self.assertEqual(result["中断次数"], 1)

    def test_empty_and_single_epoch_inputs_are_safe(self):
        start = pd.Timestamp("2026-04-16 07:20:00")
        end = pd.Timestamp("2026-04-16 07:20:05")

        empty = anomaly_analysis.continuity_metrics(pd.DatetimeIndex([]), start, end)
        single = anomaly_analysis.continuity_metrics(pd.DatetimeIndex([start]), start, end)

        self.assertEqual(empty["理论历元数"], 6)
        self.assertEqual(empty["实际历元数"], 0)
        self.assertEqual(empty["完整率_pct"], 0.0)
        self.assertEqual(empty["缺失历元数"], 6)
        self.assertEqual(single["理论历元数"], 6)
        self.assertEqual(single["实际历元数"], 1)
        self.assertAlmostEqual(single["完整率_pct"], 100.0 / 6.0)
        self.assertEqual(single["缺失历元数"], 5)

    def test_sorts_and_deduplicates_timestamps(self):
        start = pd.Timestamp("2026-04-16 07:20:00")
        times = pd.DatetimeIndex(
            [start + pd.Timedelta(seconds=2), start, start + pd.Timedelta(seconds=1), start]
        )

        result = anomaly_analysis.continuity_metrics(times, start, start + pd.Timedelta(seconds=2), 1.0)

        self.assertEqual(result["实际历元数"], 3)
        self.assertEqual(result["缺失历元数"], 0)
        self.assertEqual(result["中断次数"], 0)

    def test_keeps_full_requested_window_outside_source_coverage(self):
        coverage_start = pd.Timestamp("2026-04-16 07:20:02")
        times = pd.date_range(coverage_start, periods=4, freq="s")

        result = anomaly_analysis.continuity_metrics(
            times,
            coverage_start - pd.Timedelta(seconds=10),
            coverage_start + pd.Timedelta(seconds=10),
            1.0,
        )

        self.assertEqual(result["有效窗口开始"], coverage_start - pd.Timedelta(seconds=10))
        self.assertEqual(result["有效窗口结束"], coverage_start + pd.Timedelta(seconds=10))
        self.assertEqual(result["理论历元数"], 21)
        self.assertEqual(result["缺失历元数"], 17)

    def test_counts_missing_epochs_at_both_window_boundaries(self):
        start = pd.Timestamp("2026-04-16 07:20:00")
        times = pd.DatetimeIndex(
            [start - pd.Timedelta(seconds=1)]
            + [start + pd.Timedelta(seconds=value) for value in range(1, 5)]
            + [start + pd.Timedelta(seconds=6)]
        )

        result = anomaly_analysis.continuity_metrics(times, start, start + pd.Timedelta(seconds=5), 1.0)

        self.assertEqual(result["理论历元数"], 6)
        self.assertEqual(result["实际历元数"], 4)
        self.assertEqual(result["缺失历元数"], 2)
        self.assertEqual(result["中断次数"], 0)

    def test_respects_subsecond_nominal_interval(self):
        start = pd.Timestamp("2026-04-16 07:20:00")
        times = pd.DatetimeIndex([start, start + pd.Timedelta(seconds=0.5), start + pd.Timedelta(seconds=1.5)])

        result = anomaly_analysis.continuity_metrics(times, start, start + pd.Timedelta(seconds=1.5), 0.5)

        self.assertEqual(result["理论历元数"], 4)
        self.assertEqual(result["缺失历元数"], 1)
        self.assertEqual(result["最大时间间隔_s"], 1.0)
        self.assertEqual(result["中断次数"], 0)

    def test_exactly_two_second_gap_is_not_an_interruption(self):
        start = pd.Timestamp("2026-04-16 07:20:00")
        times = pd.DatetimeIndex([start, start + pd.Timedelta(seconds=2)])

        result = anomaly_analysis.continuity_metrics(times, start, start + pd.Timedelta(seconds=2), 1.0)

        self.assertEqual(result["最大时间间隔_s"], 2.0)
        self.assertEqual(result["中断次数"], 0)
        self.assertEqual(result["缺失历元数"], 1)

    def test_diagnosis_keeps_full_padding_at_source_end(self):
        anomaly_time = pd.Timestamp("2026-04-16 07:45:00")
        detail = pd.DataFrame(
            [
                {
                    "对象": "主站",
                    "异常类型": "短时异常段",
                    "开始时间": anomaly_time,
                    "结束时间": anomaly_time,
                }
            ]
        )
        source_times = pd.date_range(anomaly_time - pd.Timedelta(seconds=30), anomaly_time, freq="s")

        result = anomaly_analysis.diagnose_continuity_windows(
            detail,
            {"主站": pd.DataFrame(index=source_times)},
            {"主站": source_times},
            padding_s=30,
        )

        self.assertEqual(result.iloc[0]["RINEX_理论历元数"], 61)
        self.assertEqual(result.iloc[0]["RINEX_实际历元数"], 31)
        self.assertEqual(result.iloc[0]["RINEX_缺失历元数"], 30)
        self.assertEqual(result.iloc[0]["RINEX_中断次数"], 0)

    def test_q_status_changes_do_not_remove_solution_epochs(self):
        anomaly_time = pd.Timestamp("2026-04-16 07:20:30")
        detail = pd.DataFrame(
            [
                {
                    "对象": "主站",
                    "异常类型": "短时异常段",
                    "开始时间": anomaly_time,
                    "结束时间": anomaly_time,
                }
            ]
        )
        times = pd.date_range(anomaly_time - pd.Timedelta(seconds=30), periods=61, freq="s")
        solution = pd.DataFrame(
            {"Q": ([1] * 20) + ([2] * 20) + ([5] * 21)},
            index=times,
        )

        result = anomaly_analysis.diagnose_continuity_windows(
            detail,
            {"主站": pd.DataFrame(index=times)},
            {"主站": solution},
        )

        self.assertEqual(result.iloc[0]["定位解_实际历元数"], 61)
        self.assertEqual(result.iloc[0]["定位解_缺失历元数"], 0)
        self.assertEqual(result.iloc[0]["连续性结论"], "RINEX和定位解均连续")

    def test_complete_late_main_solution_avoids_false_end_of_formal_segment_interruptions(self):
        detail = pd.DataFrame(
            [
                {
                    "对象": "主站",
                    "异常类型": "短时异常段",
                    "开始时间": pd.Timestamp("2026-04-16 07:44:37"),
                    "结束时间": pd.Timestamp("2026-04-16 07:44:38"),
                },
                {
                    "对象": "主站",
                    "异常类型": "短时异常段",
                    "开始时间": pd.Timestamp("2026-04-16 07:44:44"),
                    "结束时间": pd.Timestamp("2026-04-16 07:44:44"),
                },
            ]
        )
        times = pd.date_range("2026-04-16 07:44:07", "2026-04-16 07:45:14", freq="s")
        full_solution = pd.DataFrame({"Q": [5] * len(times)}, index=times)

        result = anomaly_analysis.diagnose_continuity_windows(
            detail,
            {"主站": pd.DataFrame(index=times)},
            {"主站": full_solution},
        )

        self.assertEqual(result["定位解_缺失历元数"].tolist(), [0, 0])
        self.assertEqual(result["连续性结论"].tolist(), ["RINEX和定位解均连续"] * 2)

    def test_empty_diagnosis_has_fixed_columns(self):
        result = anomaly_analysis.diagnose_continuity_windows(pd.DataFrame(), {}, {})

        self.assertEqual(result.columns.tolist(), anomaly_analysis.CONTINUITY_DIAGNOSIS_COLUMNS)

    def test_distinguishes_all_rinex_and_solution_continuity_outcomes(self):
        anomaly_start = pd.Timestamp("2026-04-16 07:20:02")
        anomaly_end = pd.Timestamp("2026-04-16 07:20:04")
        detail = pd.DataFrame(
            [
                {
                    "对象": "主站",
                    "异常类型": "持续异常段",
                    "开始时间": anomaly_start,
                    "结束时间": anomaly_end,
                }
            ]
        )
        window_start = anomaly_start - pd.Timedelta(seconds=30)
        window_end = anomaly_end + pd.Timedelta(seconds=30)
        continuous = pd.date_range(window_start, window_end, freq="s")
        interrupted = continuous.delete(slice(20, 24))

        cases = [
            (continuous, interrupted, "RINEX连续，但定位解中断"),
            (interrupted, interrupted, "RINEX与定位解均中断"),
            (continuous, continuous, "RINEX和定位解均连续"),
            (interrupted, continuous, "RINEX中断，但定位解连续"),
        ]
        for rinex_times, solution_times, expected in cases:
            with self.subTest(expected=expected):
                rinex = {"主站": pd.DataFrame(index=rinex_times)}
                solution = {"主站": pd.DatetimeIndex(solution_times)}
                result = anomaly_analysis.diagnose_continuity_windows(detail, rinex, solution, padding_s=30)
                self.assertEqual(result.iloc[0]["连续性结论"], expected)

    def test_empty_window_is_not_reported_as_continuous(self):
        timestamp = pd.Timestamp("2026-04-16 07:20:00")
        detail = pd.DataFrame(
            [
                {
                    "对象": "主站",
                    "异常类型": "短时异常段",
                    "开始时间": timestamp,
                    "结束时间": timestamp,
                }
            ]
        )

        result = anomaly_analysis.diagnose_continuity_windows(
            detail,
            {"主站": pd.DataFrame(index=pd.DatetimeIndex([]))},
            {"主站": pd.DatetimeIndex([])},
        )

        self.assertEqual(result.iloc[0]["连续性结论"], "RINEX与定位解均中断")

    def test_common_satellites_use_only_shared_epochs(self):
        shared = pd.date_range("2026-04-16 07:20:00", periods=2, freq="s")
        base = pd.DataFrame(
            {"observed_sats": [("G09",), ("G01", "G02", "R01"), ("G01", "G03")]},
            index=shared.insert(0, shared[0] - pd.Timedelta(seconds=1)),
        )
        rover = pd.DataFrame(
            {"observed_sats": [("G02", "R01"), ("G01", "G03", "C01"), ("G09",)]},
            index=shared.append(pd.DatetimeIndex([shared[-1] + pd.Timedelta(seconds=1)])),
        )

        result = anomaly_analysis.common_satellite_metrics(base, rover, shared.min(), shared.max())

        self.assertEqual(result["共同卫星历元数"], 2)
        self.assertEqual(result["共同卫星数最小"], 2)
        self.assertEqual(result["共同卫星数中位数"], 2.0)

    def test_build_rinex_summary_has_unique_ordered_stable_columns(self):
        times = pd.DatetimeIndex(["2026-04-16 07:20:01", "2026-04-16 07:20:00"])
        satellites = ["G01", "R01", "C01"]
        dataset = xr.Dataset(
            {
                "C1C": (("time", "sv"), [[1.0, np.nan, 3.0], [1.0, 2.0, np.nan]]),
                "D1C": (("time", "sv"), [[-10.0, -20.0, -30.0], [-11.0, np.nan, -31.0]]),
                "S1C": (("time", "sv"), [[35.0, 40.0, 45.0], [29.0, 50.0, 45.0]]),
            },
            coords={"time": times, "sv": satellites},
        )

        start = pd.Timestamp("2026-04-16 07:19:30")
        end = pd.Timestamp("2026-04-16 07:20:30")
        with patch("georinex.load", return_value=dataset) as load_rinex:
            result = anomaly_analysis.build_rinex_epoch_summary("fake.obs", start, end)

        load_rinex.assert_called_once_with(
            "fake.obs",
            tlim=(start.to_pydatetime(), end.to_pydatetime()),
        )

        self.assertTrue(result.index.is_monotonic_increasing)
        self.assertTrue(result.index.is_unique)
        self.assertEqual(
            result.columns.tolist(),
            [
                "observed_sats",
                "satellite_count",
                "gps_count",
                "glo_count",
                "bds_count",
                "snr_median_dbhz",
                "snr_p10_dbhz",
                "gps_l1_doppler_usable_count",
            ],
        )
        self.assertEqual(result.loc[times[0], "gps_l1_doppler_usable_count"], 1)
        self.assertEqual(result.loc[times[1], "gps_l1_doppler_usable_count"], 0)
        self.assertEqual(result.loc[times[0], "satellite_count"], 3)
        self.assertEqual(result.loc[times[0], "gps_count"], 1)
        self.assertEqual(result.loc[times[0], "glo_count"], 1)
        self.assertEqual(result.loc[times[0], "bds_count"], 1)
        self.assertAlmostEqual(result.loc[times[0], "snr_median_dbhz"], 40.0)


if __name__ == "__main__":
    unittest.main()
