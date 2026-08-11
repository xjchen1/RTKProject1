from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch

import matplotlib.image as mpimg
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


def snapshot_delivery_tree(*roots):
    snapshot = {}
    for root in roots:
        root = Path(root)
        if not root.exists():
            continue
        files = sorted(candidate for candidate in root.rglob("*") if candidate.is_file())
        for path in files:
            stat = path.stat()
            snapshot[str(path.resolve())] = (
                stat.st_size,
                stat.st_mtime_ns,
                hashlib.sha256(path.read_bytes()).hexdigest(),
            )
    return snapshot


class AnomalyReportIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project_root = Path(__file__).resolve().parents[1]
        cls.source = (cls.project_root / "generate_环形道_formal_motion_report.py").read_text(encoding="utf-8")

    def test_report_uses_detected_anomalies_without_manual_interval_identifier(self):
        self.assertNotIn("FOCUS_EXCLUSION_INTERVALS", self.source)
        self.assertIn("detect_anomaly_segments", self.source)
        self.assertIn("detect_anomaly_segments(", self.source)

    def test_anomaly_outputs_have_a_dedicated_report_directory(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")

        self.assertEqual(report.ANOMALY_REPORT_DIR, report.UTM_FORMAL_ROOT / "anomaly_analysis")

    def test_formal_report_main_uses_utm_matching_and_official_station_helpers(self):
        source = self.source
        main_source = source[
            source.index("def main() -> int:") : source.index("def configure_matplotlib")
        ]

        self.assertIn("build_fixed_utm_track", main_source)
        self.assertIn("match_trajectory_to_utm_track", main_source)
        self.assertIn("full_matched_by_vehicle", main_source)
        self.assertNotIn("match_trajectory_to_map(", main_source)
        self.assertIn("utm_track.loop_length_m", main_source)

    def test_formal_downstream_calculations_use_official_station(self):
        source = self.source
        speed = source[
            source.index("def compute_projected_speed_series") : source.index(
                "def speed_summary_row"
            )
        ]
        mileage = source[
            source.index("def build_formal_mileage_diff_outputs") : source.index(
                "def load_mileage_diff_detail"
            )
        ]

        self.assertIn("compute_official_projected_speed", speed)
        self.assertNotIn("project_to_loop(", speed)
        self.assertIn("build_official_mileage_detail", mileage)
        self.assertNotIn("project_to_loop(", mileage)

    def test_report_text_declares_utm_and_official_station_without_legacy_terms(self):
        source = self.source
        report_source = source[
            source.index("def build_report(") : source.index("def lap_rows(")
        ]

        self.assertIn("EPSG:32650", report_source)
        self.assertIn("第 5 列正式累计里程", report_source)
        self.assertIn("垂直轨道方向误差", report_source)
        self.assertIn("公式（6）：S_match", report_source)
        self.assertNotIn("垂直股道距离", report_source)
        self.assertNotIn("局部东-北坐标系", report_source)
        self.assertNotIn("长度约 8352.675 m", report_source)

    def test_report_uses_user_explanation_order_and_four_google_earth_figures(self):
        report_source = self.source[
            self.source.index("def build_report(") : self.source.index("def lap_rows(")
        ]

        for phrase in (
            "为什么采用这个统计口径",
            "图表怎么看",
            "结果说明",
            "需要注意的是",
        ):
            self.assertIn(phrase, report_source)
        for filename in (
            "电子地图与三车轨迹_GoogleEarth总览.jpg",
            "主站_剔除异常后_GoogleEarth.png",
            "从站1_剔除异常后_GoogleEarth.png",
            "从站2_剔除异常后_GoogleEarth.png",
        ):
            self.assertIn(filename, report_source)
        self.assertNotIn("三车投影后速度共同中值识别", report_source)
        self.assertNotIn("重点核查", report_source)

    def test_report_section_order_and_terms_match_anomaly_revision(self):
        source = self.source
        expected_sections = [
            '"## 3. 异常数据分析"',
            '"## 4. 方法与数学模型"',
            '"## 5. 轨迹地图匹配结果"',
            '"## 6. 速度特征与速度档划分"',
            '"## 7. moving base RTK 基线验证结果"',
            '"## 8. 累计里程差与沿线相对位置"',
            '"## 9. 讨论与注意事项"',
        ]
        offsets = [source.index(section) for section in expected_sections]

        self.assertEqual(offsets, sorted(offsets))
        self.assertNotIn("重点" + "核查段", source)
        self.assertNotIn("重点及" + "短时异常", source)
        self.assertNotIn("focus_", source)
        self.assertNotIn("exclusion", source)
        self.assertIn("全部异常段", source)
        self.assertIn("持续异常段", source)

    def test_report_section_uses_dynamic_diagnostics_and_relative_artifacts(self):
        source = self.source
        anomaly_start = source.index('"## 3. 异常数据分析"')
        algorithm_start = source.index('"## 4. 方法与数学模型"')
        section = source[anomaly_start:algorithm_start]

        for token in (
            "anomaly_summary_rows(",
            "continuity_conclusion_text(",
            "coordinate_passage_conclusion_text(",
            "coordinate_passage_rows(",
            "anomaly_analysis/环形道_正式运动段_全部异常段明细.csv",
            "anomaly_analysis/环形道_正式运动段_异常段_RINEX与定位解连续性.csv",
            "anomaly_analysis/环形道_遮挡候选坐标段_三车每圈通过诊断.csv",
        ):
            self.assertIn(token, section)
        self.assertNotIn("139 个异常段", source)
        self.assertNotIn("完整的 9 次通过", source)

    def test_anomaly_summary_rows_are_derived_from_runtime_frame(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        summary = pd.DataFrame(
            [
                {"对象": "主站", "短时异常段数": 3, "持续异常段数": 2, "异常区段历元数": 17, "最大垂直股道距离_m": 9.25},
                {"对象": "从站1", "短时异常段数": 4, "持续异常段数": 0, "异常区段历元数": 8, "最大垂直股道距离_m": 7.5},
                {"对象": "从站2", "短时异常段数": 5, "持续异常段数": 1, "异常区段历元数": 21, "最大垂直股道距离_m": 12.0},
            ]
        )

        rows = report.anomaly_summary_rows(summary)

        self.assertEqual(rows[0], ["主站", "3", "2", "5", "17", "9.250"])
        self.assertEqual(rows[2], ["从站2", "5", "1", "6", "21", "12.000"])

    def test_continuity_conclusion_counts_runtime_rows_without_new_categories(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        diagnosis = pd.DataFrame(
            {
                "RINEX_中断次数": [0, 2, 0],
                "RINEX_缺失历元数": [0, 1, 0],
                "定位解_中断次数": [1, 0, 0],
                "定位解_缺失历元数": [1, 0, 0],
            }
        )

        text = report.continuity_conclusion_text(diagnosis)

        self.assertIn("共 3 个异常段", text)
        self.assertIn("RINEX 原始观测中断 1 段", text)
        self.assertIn("定位解中断 1 段", text)
        self.assertIn("诊断项", text)
        self.assertIn("不改变短时异常段/持续异常段分类", text)

    def test_coordinate_passage_text_excludes_discovery_from_replication_counts(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        passages = pd.DataFrame(
            [
                {"对象": "主站", "圈次": 3, "样本性质/验证角色": "发现样本", "是否定位解中断": True, "是否异常段重叠": True, "是否完整通过坐标段": True},
                {"对象": "从站1", "圈次": 1, "样本性质/验证角色": "重复验证样本", "是否定位解中断": True, "是否异常段重叠": False, "是否完整通过坐标段": True},
                {"对象": "从站2", "圈次": 1, "样本性质/验证角色": "重复验证样本", "是否定位解中断": False, "是否异常段重叠": True, "是否完整通过坐标段": False},
            ]
        )

        text = report.coordinate_passage_conclusion_text(passages)

        self.assertIn("全部 3 次通过中 2 次定位解中断", text)
        self.assertIn("独立重复验证 2 次", text)
        self.assertIn("其中 1 次定位解中断、1 次与异常段重叠", text)
        self.assertIn("1 次完整通过、1 次末端截断", text)
        self.assertIn("发现样本不计入独立重复验证", text)

    def test_dataframe_contract_parses_supported_boolean_forms_strictly(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        values = pd.Series([True, False, 1, 0, " true ", "FALSE", "是", "否", "1", "0"])

        parsed = report.strict_boolean_series(values, "test_helper", "测试布尔列")

        self.assertEqual(parsed.tolist(), [True, False, True, False, True, False, True, False, True, False])

    def test_dataframe_contract_rejects_nan_and_unknown_boolean_with_context(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        for bad in [np.nan, "unknown", 2]:
            with self.subTest(value=bad):
                with self.assertRaises(ValueError) as raised:
                    report.strict_boolean_series(
                        pd.Series([bad], index=[17]),
                        "coordinate_passage_rows",
                        "是否定位解中断",
                    )
                message = str(raised.exception)
                self.assertIn("coordinate_passage_rows", message)
                self.assertIn("是否定位解中断", message)
                self.assertIn("17", message)
                self.assertIn(repr(bad), message)

    def test_dataframe_contract_handles_empty_frames_and_reports_missing_columns(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")

        self.assertEqual(report.anomaly_summary_rows(pd.DataFrame()), [])
        self.assertEqual(report.coordinate_passage_rows(pd.DataFrame()), [])
        self.assertIn("无记录，无法评价", report.continuity_conclusion_text(pd.DataFrame()))
        self.assertIn("无记录，无法评价", report.coordinate_passage_conclusion_text(pd.DataFrame()))

        for helper, call_target in [
            ("anomaly_summary_rows", lambda: report.anomaly_summary_rows(pd.DataFrame([{"对象": "主站"}]))),
            ("coordinate_passage_rows", lambda: report.coordinate_passage_rows(pd.DataFrame([{"对象": "主站"}]))),
            ("continuity_conclusion_text", lambda: report.continuity_conclusion_text(pd.DataFrame([{"对象": "主站"}]))),
        ]:
            with self.subTest(helper=helper):
                with self.assertRaises(ValueError) as raised:
                    call_target()
                self.assertIn(helper, str(raised.exception))
                self.assertIn("缺少列", str(raised.exception))

    def test_coordinate_helpers_do_not_treat_false_strings_as_true(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        passages = pd.DataFrame(
            [
                {
                    "对象": "主站",
                    "圈次": 1,
                    "进入时间": "2026-04-16 07:20:00",
                    "离开时间": "2026-04-16 07:20:05",
                    "是否定位解中断": "False",
                    "RINEX完整率_pct": 100.0,
                    "最大d_perp_m": 4.0,
                    "是否异常段重叠": "否",
                    "是否完整通过坐标段": "1",
                    "样本性质/验证角色": "重复验证样本",
                }
            ]
        )

        row = report.coordinate_passage_rows(passages)[0]
        conclusion = report.coordinate_passage_conclusion_text(passages)

        self.assertEqual(row[4], "否")
        self.assertEqual(row[7], "否")
        self.assertEqual(row[8], "完整")
        self.assertIn("0 次定位解中断", conclusion)

    def test_generated_markdown_artifact_matches_runtime_data_and_structure(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        if not report.BASE_SINGLE_POS.exists():
            self.skipTest("project report source data is unavailable")
        delivery_roots = (
            report.REPORT_ROOT,
            report.FORMAL_MAP_FIG_DIR,
            report.FORMAL_FIG_DIR,
            report.MAP_VALIDATION_FIG_DIR,
        )
        delivery_before = snapshot_delivery_tree(*delivery_roots)
        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            report_root = output_root / "reports"
            anomaly_dir = report_root / "anomaly_analysis"
            formal_map_dir = report_root / "formal_motion_map_validation"
            formal_baseline_dir = report_root / "formal_motion_baseline_validation"
            map_validation_dir = report_root / "map_validation"
            formal_fig_dir = output_root / "figures" / "formal_motion_baseline_validation"
            formal_map_fig_dir = output_root / "figures" / "formal_motion_map_validation"
            map_validation_fig_dir = output_root / "figures" / "map_validation"
            source_template_fig_dir = report_root / "source_template_figures"
            report_md = report_root / "report.md"
            report_docx = report_root / "report.docx"
            with (
                patch.object(report, "REPORT_ROOT", report_root),
                patch.object(report, "ANOMALY_REPORT_DIR", anomaly_dir),
                patch.object(report, "FORMAL_MAP_DIR", formal_map_dir),
                patch.object(report, "FORMAL_MAP_FIG_DIR", formal_map_fig_dir),
                patch.object(report, "FORMAL_BASELINE_DIR", formal_baseline_dir),
                patch.object(report, "FORMAL_FIG_DIR", formal_fig_dir),
                patch.object(report, "MAP_VALIDATION_DIR", map_validation_dir),
                patch.object(report, "MAP_VALIDATION_FIG_DIR", map_validation_fig_dir),
                patch.object(report, "SOURCE_TEMPLATE_FIG_DIR", source_template_fig_dir),
                patch.object(report, "REPORT_MD", report_md),
                patch.object(report, "REPORT_DOCX", report_docx),
                patch.object(report, "markdown_to_docx"),
                patch.object(report, "validate_final_report_artifacts") as validate_artifacts,
                patch.object(report, "ProcessPoolExecutor", ThreadPoolExecutor),
            ):
                self.assertEqual(report.main(), 0)
            validate_artifacts.assert_called_once_with(report_md, report_docx)
            markdown = report_md.read_text(encoding="utf-8")
            detail = pd.read_csv(anomaly_dir / "环形道_正式运动段_全部异常段明细.csv")
            summary = pd.read_csv(anomaly_dir / "环形道_正式运动段_异常段汇总.csv")
            passage_stats = pd.read_csv(
                anomaly_dir / "环形道_遮挡候选坐标段_重复验证统计.csv"
            ).set_index("统计口径")

        self.assertEqual(snapshot_delivery_tree(*delivery_roots), delivery_before)
        headings = [line for line in markdown.splitlines() if line.startswith("#")]
        self.assertEqual(
            headings,
            [
                "# 环形道正式运动段电子地图匹配实验报告",
                "## 1. 实验目的",
                "## 2. 实验数据与分析范围",
                "## 3. 异常数据分析",
                "### 3.1 RINEX原始观测与定位解连续性",
                "### 3.2 固定经纬度遮挡候选段空间重复性",
                "## 4. 方法与数学模型",
                "## 5. 轨迹地图匹配结果",
                "## 6. 速度特征与速度档划分",
                "## 7. moving base RTK 基线验证结果",
                "## 8. 累计里程差与沿线相对位置",
                "## 9. 讨论与注意事项",
            ],
        )
        short_count = int((detail["异常类型"] == "短时异常段").sum())
        persistent_count = int((detail["异常类型"] == "持续异常段").sum())
        self.assertIn(
            f"共识别 {len(detail)} 个异常段，其中短时异常段 {short_count} 个、持续异常段 {persistent_count} 个",
            markdown,
        )
        self.assertIn(f"共 {len(detail)} 个异常段，分别检查前后各 30 s 窗口", markdown)
        self.assertIn("同一时刻三辆车所在位置不同", markdown)
        self.assertIn("发现样本不计入独立重复验证", markdown)
        for _, row in summary.iterrows():
            total = int(row["短时异常段数"] + row["持续异常段数"])
            self.assertIn(
                f"| {row['对象']} | {int(row['短时异常段数'])} | {int(row['持续异常段数'])} | {total} | {int(row['异常区段历元数'])} |",
                markdown,
            )
        independent = passage_stats.loc["独立重复验证"]
        self.assertIn(
            f"独立重复验证 {int(independent['样本数'])} 次，其中 {int(independent['定位解中断数'])} 次定位解中断、{int(independent['异常段重叠数'])} 次与异常段重叠",
            markdown,
        )
        for relative_path in (
            "anomaly_analysis/环形道_正式运动段_异常距离时序与分类.png",
            "anomaly_analysis/环形道_正式运动段_异常空间分布.png",
            "anomaly_analysis/环形道_正式运动段_RINEX与定位解连续性诊断.png",
            "anomaly_analysis/环形道_正式运动段_全部异常段明细.csv",
            "anomaly_analysis/环形道_正式运动段_异常段_RINEX与定位解连续性.csv",
            "anomaly_analysis/环形道_遮挡候选坐标段_三车每圈通过诊断.csv",
        ):
            self.assertIn(relative_path, markdown)
        self.assertNotIn("重点" + "核查段", markdown)
        self.assertEqual(sum(line.startswith("![") for line in markdown.splitlines()), 22)
        self.assertEqual(sum(line.startswith("| ---") for line in markdown.splitlines()), 10)

    def test_persistent_highlights_are_derived_from_supplied_intervals(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        self.assertTrue(hasattr(report, "persistent_highlight_intervals"))
        intervals_by_vehicle = {
            "主站": [(pd.Timestamp("2026-04-16 07:20:00"), pd.Timestamp("2026-04-16 07:20:11"))],
            "从站1": [],
            "从站2": [],
        }

        highlights = report.persistent_highlight_intervals(intervals_by_vehicle, ["主站"])

        self.assertEqual(len(highlights), 1)
        self.assertEqual(highlights[0][0:2], intervals_by_vehicle["主站"][0])
        self.assertEqual(highlights[0][3], "主站持续异常段")

    def test_pure_speed_axes_do_not_render_persistent_anomaly_bands(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        intervals = {
            "主站": [(pd.Timestamp("2026-04-16 07:20:00"), pd.Timestamp("2026-04-16 07:20:11"))],
            "从站1": [],
            "从站2": [],
        }
        speed_stages = pd.DataFrame(
            [
                {"开始时间": report.START, "目标速度_kmh": 30},
                {"开始时间": "2026-04-16 07:26:17", "目标速度_kmh": 50},
            ]
        )
        fig, axes = plt.subplots(2, 1)
        try:
            report.decorate_speed_axes(axes, speed_stages, intervals)
            for ax in axes:
                labels = ax.get_legend_handles_labels()[1]
                self.assertEqual(len(ax.patches), 1)
                self.assertFalse(any("异常" in label or "核查" in label for label in labels))
        finally:
            plt.close(fig)

    def test_diagnostic_plot_functions_keep_persistent_anomaly_bands(self):
        source = self.source
        diagnostic_functions = [
            "plot_cumulative_mileage_diff_time",
            "plot_formal_baseline_length",
            "plot_formal_baseline_length_speed",
            "plot_formal_baseline_en_residuals",
        ]
        for name in diagnostic_functions:
            start = source.index(f"def {name}(")
            next_function = source.find("\ndef ", start + 1)
            function_source = source[start : next_function if next_function >= 0 else len(source)]
            self.assertIn("add_persistent_highlights(", function_source, name)

    def test_analysis_scope_speed_panel_does_not_add_persistent_anomaly_bands(self):
        source = self.source
        start = source.index("def plot_analysis_scope(")
        next_function = source.index("\ndef ", start + 1)

        self.assertNotIn("add_persistent_highlights(", source[start:next_function])

    def test_legacy_persistent_highlight_helpers_are_removed(self):
        update_source = (
            self.project_root / "update_环形道_speed_metric_figures.py"
        ).read_text(encoding="utf-8")
        combined_source = self.source + update_source

        self.assertNotIn("focus_highlight_intervals", combined_source)
        self.assertNotIn("add_focus_highlights", combined_source)

    def test_joint_baseline_diagnostic_loads_and_renders_persistent_intervals(self):
        update_source = (
            self.project_root / "update_环形道_speed_metric_figures.py"
        ).read_text(encoding="utf-8")
        start = update_source.index("def plot_baseline_length_with_doppler(")
        next_function = update_source.index("\ndef ", start + 1)
        function_source = update_source[start:next_function]

        self.assertIn("load_persistent_intervals()", function_source)
        self.assertIn("report.add_persistent_highlights(", function_source)

    def test_build_anomaly_outputs_detects_filters_and_writes_all_vehicles(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        self.assertTrue(hasattr(report, "build_anomaly_outputs"))
        index = pd.date_range("2026-04-16 07:11:31", periods=19, freq="s")
        main_distances = [0.0, 6.0, 0.0, 7.0, 0.0, 0.0, 0.0] + [8.0] * 12
        matched_by_vehicle = {
            "主站": pd.DataFrame({"distance_m": main_distances, "Q": 5}, index=index),
            "从站1": pd.DataFrame({"distance_m": [1.0] * len(index), "Q": 2}, index=index),
            "从站2": pd.DataFrame({"distance_m": [2.0] * len(index), "Q": 2}, index=index),
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            anomaly_dir = Path(temp_dir) / "anomaly_analysis"
            with (
                patch.object(report, "ANOMALY_REPORT_DIR", anomaly_dir),
                patch.object(report, "ROOT", Path(temp_dir)),
                patch.object(report, "plot_map_validation"),
                patch.object(report, "plot_anomaly_sensitivity_improvement"),
            ):
                summary, detail, filtered, intervals = report.build_anomaly_outputs(matched_by_vehicle, [])

            main_summary = summary.set_index("对象").loc["主站"]
            detected_main = report.detect_anomaly_segments("主站", matched_by_vehicle["主站"])
            expected_removed = int(report.anomaly_mask(index, detected_main).sum())
            self.assertEqual(int(main_summary["短时异常段数"]), 1)
            self.assertEqual(int(main_summary["持续异常段数"]), 1)
            self.assertEqual(int(main_summary["异常区段历元数"]), expected_removed)
            self.assertEqual(int(main_summary["剔除历元数"]), expected_removed)
            self.assertEqual(detail["异常类型"].tolist(), ["短时异常段", "持续异常段"])
            self.assertEqual(filtered["主站"].index.tolist(), index[[0, 4, 5, 6]].tolist())
            self.assertEqual(len(matched_by_vehicle["主站"]) - len(filtered["主站"]), expected_removed)
            self.assertEqual(intervals["主站"], [(index[7], index[18])])
            self.assertTrue((anomaly_dir / "环形道_正式运动段_全部异常段明细.csv").exists())
            self.assertTrue((anomaly_dir / "环形道_正式运动段_异常段汇总.csv").exists())
            for vehicle in ["主站", "从站1", "从站2"]:
                self.assertTrue((anomaly_dir / f"{vehicle}_正式运动段_剔除异常段_matched_points.csv").exists())

    def test_build_anomaly_outputs_keeps_stable_all_vehicle_no_anomaly_results(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        index = pd.date_range("2026-04-16 07:11:31", periods=3, freq="s")
        matched_by_vehicle = {
            vehicle: pd.DataFrame({"distance_m": [1.0, 2.0, 3.0], "Q": 5}, index=index)
            for vehicle in ["主站", "从站1", "从站2"]
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            with (
                patch.object(report, "ANOMALY_REPORT_DIR", Path(temp_dir) / "anomaly_analysis"),
                patch.object(report, "ROOT", Path(temp_dir)),
                patch.object(report, "plot_map_validation"),
                patch.object(report, "plot_anomaly_sensitivity_improvement"),
            ):
                summary, detail, filtered, intervals = report.build_anomaly_outputs(matched_by_vehicle, [])

        self.assertTrue(detail.empty)
        self.assertEqual(detail.columns.tolist(), report.detect_anomaly_segments("主站", matched_by_vehicle["主站"]).columns.tolist())
        self.assertEqual(summary["对象"].tolist(), ["主站", "从站1", "从站2"])
        self.assertEqual(summary["短时异常段数"].tolist(), [0, 0, 0])
        self.assertEqual(summary["持续异常段数"].tolist(), [0, 0, 0])
        self.assertEqual(summary["异常区段历元数"].tolist(), [0, 0, 0])
        self.assertTrue(summary["最大垂直股道距离_m"].isna().all())
        self.assertEqual(intervals, {"主站": [], "从站1": [], "从站2": []})
        self.assertEqual({vehicle: len(frame) for vehicle, frame in filtered.items()}, {"主站": 3, "从站1": 3, "从站2": 3})

    def test_enrich_rinex_diagnosis_adds_quality_and_shared_satellite_metrics(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        start = pd.Timestamp("2026-04-16 07:20:00")
        diagnosis = pd.DataFrame(
            [
                {
                    "对象": "从站1",
                    "异常类型": "持续异常段",
                    "异常开始": start,
                    "异常结束": start + pd.Timedelta(seconds=1),
                    "连续性结论": "RINEX和定位解均连续",
                }
            ]
        )
        index = pd.date_range(start - pd.Timedelta(seconds=30), periods=62, freq="s")
        base = pd.DataFrame(
            {
                "observed_sats": [("G01", "G02", "R01")] * len(index),
                "satellite_count": [3] * len(index),
                "gps_count": [2] * len(index),
                "glo_count": [1] * len(index),
                "bds_count": [0] * len(index),
                "snr_median_dbhz": [42.0] * len(index),
                "snr_p10_dbhz": [36.0] * len(index),
                "gps_l1_doppler_usable_count": [2] * len(index),
            },
            index=index,
        )
        rover = pd.DataFrame(
            {
                "observed_sats": [("G02", "R01", "C01")] * len(index),
                "satellite_count": [3] * len(index),
                "gps_count": [1] * len(index),
                "glo_count": [1] * len(index),
                "bds_count": [1] * len(index),
                "snr_median_dbhz": [38.0] * len(index),
                "snr_p10_dbhz": [32.0] * len(index),
                "gps_l1_doppler_usable_count": [1] * len(index),
            },
            index=index,
        )

        solution = pd.DataFrame(
            {
                "Q": ([1] * 20) + ([2] * 20) + ([5] * 22),
                "ns": [9] * len(index),
                "ratio": [2.5] * len(index),
            },
            index=index,
        )
        result = report.enrich_rinex_diagnosis(
            diagnosis,
            {"主站": base, "从站1": rover},
            {"从站1": solution},
        )

        row = result.iloc[0]
        self.assertEqual(row["观测卫星数最小"], 3)
        self.assertEqual(row["SNR中位数_dBHz"], 38.0)
        self.assertEqual(row["Doppler可用卫星数最小"], 1)
        self.assertEqual(row["共同卫星历元数"], 62)
        self.assertEqual(row["共同卫星数最小"], 2)
        self.assertEqual(row["GPS卫星数最小"], 1)
        self.assertEqual(row["Doppler可解率_pct"], 0.0)
        self.assertEqual(row["定位解质量历元数"], 62)
        self.assertEqual(row["定位解Fix历元数"], 20)
        self.assertEqual(row["定位解Float历元数"], 20)
        self.assertEqual(row["定位解Single历元数"], 22)
        self.assertEqual(row["定位解卫星数最小"], 9)
        self.assertEqual(row["定位解卫星数分布"], "9:62")
        self.assertEqual(row["定位解ratio有效历元数"], 62)
        self.assertEqual(row["定位解ratio中位数"], 2.5)

    def test_main_diagnosis_keeps_common_satellite_fields_empty(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        start = pd.Timestamp("2026-04-16 07:20:00")
        diagnosis = pd.DataFrame(
            [{"对象": "主站", "异常类型": "短时异常段", "异常开始": start, "异常结束": start}]
        )
        index = pd.date_range(start - pd.Timedelta(seconds=30), periods=61, freq="s")
        summary = pd.DataFrame(
            {
                "observed_sats": [("G01",)] * len(index),
                "satellite_count": [1] * len(index),
                "gps_count": [1] * len(index),
                "glo_count": [0] * len(index),
                "bds_count": [0] * len(index),
                "snr_median_dbhz": [40.0] * len(index),
                "snr_p10_dbhz": [35.0] * len(index),
                "gps_l1_doppler_usable_count": [1] * len(index),
            },
            index=index,
        )
        solution = pd.DataFrame({"Q": 5, "ns": 8, "ratio": 0.0}, index=index)

        result = report.enrich_rinex_diagnosis(
            diagnosis,
            {"主站": summary},
            {"主站": solution},
        )

        self.assertTrue(pd.isna(result.iloc[0]["共同卫星历元数"]))
        self.assertTrue(pd.isna(result.iloc[0]["共同卫星数最小"]))
        self.assertTrue(pd.isna(result.iloc[0]["共同卫星数中位数"]))

    def test_loads_unfiltered_solution_epochs_for_full_padded_scope(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        start = pd.Timestamp(report.START) - pd.Timedelta(seconds=31)
        end = pd.Timestamp(report.END) + pd.Timedelta(seconds=31)
        index = pd.date_range(start, end, freq="s")
        base = pd.DataFrame({"Q": [5] * len(index), "ns": 8, "ratio": 0.0}, index=index)
        rover1 = pd.DataFrame({"Q": ([1, 2, 5] * ((len(index) // 3) + 1))[: len(index)], "ns": 8, "ratio": 2.0}, index=index)
        rover2 = rover1.copy()

        with (
            patch.object(report, "load_llh_solution", return_value=base) as load_llh,
            patch.object(report, "load_baseline_solution", side_effect=[rover1, rover2]) as load_baseline,
        ):
            result = report.load_continuity_solution_frames()

        load_llh.assert_called_once_with(report.BASE_SINGLE_POS, status_filter="all")
        self.assertEqual(
            load_baseline.call_args_list,
            [
                call(report.BASELINE_1, status_filter="all"),
                call(report.BASELINE_2, status_filter="all"),
            ],
        )
        expected_start = pd.Timestamp(report.START) - pd.Timedelta(seconds=30)
        expected_end = pd.Timestamp(report.END) + pd.Timedelta(seconds=30)
        self.assertEqual(result["主站"].index.min(), expected_start)
        self.assertEqual(result["主站"].index.max(), expected_end)
        self.assertEqual(set(result["从站1"]["Q"]), {1, 2, 5})

    def test_empty_anomaly_output_skips_rinex_and_writes_readable_header(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        with tempfile.TemporaryDirectory() as temp_dir:
            with (
                patch.object(report, "ANOMALY_REPORT_DIR", Path(temp_dir)),
                patch.object(report, "build_rinex_epoch_summary") as build_summary,
            ):
                result, summaries = report.build_rinex_continuity_outputs(pd.DataFrame(), {})

            written = pd.read_csv(Path(temp_dir) / "环形道_正式运动段_异常段_RINEX与定位解连续性.csv")

        build_summary.assert_not_called()
        self.assertTrue(result.empty)
        self.assertEqual(summaries, {})
        self.assertEqual(written.columns.tolist(), report.RINEX_DIAGNOSIS_OUTPUT_COLUMNS)

    def test_report_writes_rinex_and_solution_continuity_csv(self):
        self.assertIn("环形道_正式运动段_异常段_RINEX与定位解连续性.csv", self.source)

    def test_loads_named_coordinate_segment_from_project_kml(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")

        start, end = report.load_occlusion_coordinate_segment()

        self.assertAlmostEqual(start[0], 116.51408296)
        self.assertAlmostEqual(start[1], 39.99858623)
        self.assertAlmostEqual(end[0], 116.51619254)
        self.assertAlmostEqual(end[1], 40.00014143)
        self.assertIn("outputs/环形道/kml/diagnostics/截图坐标段_电子地图匹配.kml", self.source)
        self.assertIn("截图原始坐标段_主站实际轨迹", self.source)

    def test_coordinate_passage_enrichment_uses_unfiltered_solution_timestamps(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        start = pd.Timestamp("2026-04-16 07:20:00")
        end = start + pd.Timedelta(seconds=5)
        passages = pd.DataFrame(
            [
                {
                    "对象": "主站",
                    "圈次": 1,
                    "进入时间": start,
                    "离开时间": end,
                    "通过时长_s": 5.0,
                    "通过历元数": 4,
                    "走廊内有效历元数": 4,
                    "定位解最大间隔_s": 3.0,
                    "是否定位解中断": True,
                    "起点最近距离_m": 1.0,
                    "终点最近距离_m": 2.0,
                    "是否完整通过坐标段": True,
                }
            ]
        )
        full_index = pd.date_range(start, end, freq="s")
        rinex = pd.DataFrame(
            {
                "gps_l1_doppler_usable_count": [6, 5, 4, 5, 6, 5],
            },
            index=full_index,
        )
        # Changing Q never removes an otherwise continuous solution epoch.
        solutions = pd.DataFrame(
            {"Q": [1, 2, 5, 1, 2, 5], "ns": 9, "ratio": 2.5}, index=full_index
        )
        matched = pd.DataFrame({"distance_m": [1, 2, 7, 8, 2, 1]}, index=full_index)
        anomalies = pd.DataFrame(
            [
                {
                    "对象": "主站",
                    "异常类型": "短时异常段",
                    "开始时间": start + pd.Timedelta(seconds=2),
                    "结束时间": start + pd.Timedelta(seconds=3),
                }
            ]
        )
        doppler = pd.DataFrame({"doppler_speed_kmh": [30, 31, 32, 33, 34, 35]}, index=full_index)

        result = report.enrich_coordinate_passages(
            passages,
            {"主站": rinex},
            {"主站": solutions},
            {"主站": matched},
            anomalies,
            {"主站": doppler},
        )

        row = result.iloc[0]
        self.assertEqual(row["Doppler中位速度_kmh"], 32.5)
        self.assertEqual(row["RINEX完整率_pct"], 100.0)
        self.assertEqual(row["Doppler可用卫星数最小"], 4)
        self.assertEqual(row["最大d_perp_m"], 8.0)
        self.assertTrue(row["是否异常段重叠"])
        self.assertEqual(row["重叠异常类型"], "短时异常段")
        self.assertEqual(row["定位解最大间隔_s"], 1.0)
        self.assertFalse(row["是否定位解中断"])
        self.assertEqual(row["定位解Q分布"], "Q1:2;Q2:2;Q5:2")
        self.assertEqual(row["样本性质/验证角色"], "重复验证样本")

    def test_report_writes_coordinate_passage_diagnostics_under_anomaly_directory(self):
        self.assertIn("环形道_遮挡候选坐标段_三车每圈通过诊断.csv", self.source)
        self.assertIn("ANOMALY_REPORT_DIR", self.source)

    def test_all_vehicle_lap_mileage_uses_main_formal_start_station_as_common_zero(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        index = pd.date_range(report.START, periods=2, freq="s")
        matched = {
            "主站": pd.DataFrame({"official_station_m": [10.0, 11.0]}, index=index),
            "从站1": pd.DataFrame({"official_station_m": [30.0, 31.0]}, index=index),
            "从站2": pd.DataFrame({"official_station_m": [95.0, 96.0]}, index=index),
        }
        utm_track = type("Track", (), {"loop_length_m": 100.0})()

        common_zero = report.main_formal_start_station(matched)
        rows = {
            vehicle: report.compute_lap_rows(
                vehicle, vehicle_matched, utm_track, common_zero
            )
            for vehicle, vehicle_matched in matched.items()
        }

        self.assertEqual(common_zero, 10.0)
        self.assertEqual(rows["主站"][0]["累计里程_m"], 0.0)
        self.assertEqual(rows["从站1"][0]["累计里程_m"], 20.0)
        self.assertEqual(rows["从站2"][0]["累计里程_m"], -15.0)

    def test_no_anomaly_coordinate_path_loads_rinex_once_and_does_not_key_error(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        start = pd.Timestamp("2026-04-16 07:18:00")
        index = pd.date_range(start, periods=2, freq="s")
        rinex = pd.DataFrame(
            {"gps_l1_doppler_usable_count": [5, 5]}, index=index
        )
        loaded = {"主站": rinex}

        with patch.object(
            report, "load_formal_rinex_summaries", return_value=loaded
        ) as loader:
            summaries = report.ensure_coordinate_rinex_summaries({}, {"主站": "mock.obs"})
            same_summaries = report.ensure_coordinate_rinex_summaries(
                summaries, {"主站": "mock.obs"}
            )

        self.assertIs(summaries, loaded)
        self.assertIs(same_summaries, loaded)
        loader.assert_called_once_with({"主站": "mock.obs"})

        passages = pd.DataFrame(
            [
                {
                    "对象": "主站",
                    "圈次": 1,
                    "进入时间": index[0],
                    "离开时间": index[1],
                    "通过时长_s": 1.0,
                    "通过历元数": 2,
                    "走廊内有效历元数": 2,
                    "定位解最大间隔_s": 1.0,
                    "是否定位解中断": False,
                    "起点最近距离_m": 0.0,
                    "终点最近距离_m": 0.0,
                    "是否完整通过坐标段": True,
                }
            ]
        )
        solution = pd.DataFrame({"Q": [5, 5]}, index=index)
        matched = pd.DataFrame({"distance_m": [1.0, 2.0]}, index=index)
        doppler = pd.DataFrame({"doppler_speed_kmh": [30.0, 30.0]}, index=index)
        result = report.enrich_coordinate_passages(
            passages,
            summaries,
            {"主站": solution},
            {"主站": matched},
            pd.DataFrame(),
            {"主站": doppler},
        )

        self.assertEqual(len(result), 1)
        self.assertFalse(result.iloc[0]["是否异常段重叠"])

    def test_discovery_sample_is_excluded_from_independent_recurrence_statistics(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        rows = []
        for vehicle in ["主站", "从站1", "从站2"]:
            for lap in [1, 2, 3]:
                rows.append(
                    {
                        "对象": vehicle,
                        "圈次": lap,
                        "是否定位解中断": True,
                        "是否异常段重叠": (vehicle, lap)
                        not in {("主站", 2), ("从站2", 2), ("从站2", 3)},
                        "是否完整通过坐标段": not (vehicle == "从站1" and lap == 3),
                    }
                )
        passages = report.assign_coordinate_sample_roles(pd.DataFrame(rows))

        discovery = passages[passages["样本性质/验证角色"] == "发现样本"]
        summary = report.coordinate_recurrence_summary(passages).set_index("统计口径")

        self.assertEqual(discovery[["对象", "圈次"]].values.tolist(), [["主站", 3]])
        self.assertEqual(int(summary.loc["全部坐标段通过", "样本数"]), 9)
        self.assertEqual(int(summary.loc["独立重复验证", "样本数"]), 8)
        self.assertEqual(int(summary.loc["独立重复验证", "定位解中断数"]), 8)
        self.assertEqual(int(summary.loc["独立重复验证", "异常段重叠数"]), 5)

    def test_real_main_third_pass_best_matches_kml_endpoints(self):
        report = importlib.import_module("generate_环形道_formal_motion_report")
        pieces = report.load_electronic_map(report.MAP_DIR)
        utm_track = report.build_fixed_utm_track(pieces, report.ORDERED_PIECES, epsg=32650)
        main = report.filter_time_range(
            report.load_llh_solution(report.BASE_SINGLE_POS, status_filter="single"),
            report.FULL_START,
            report.END,
        )
        main_matched = report.match_trajectory_to_utm_track(main, utm_track)
        matched = {"主站": main_matched}
        common_zero = report.main_formal_start_station(matched)
        windows = report._lap_windows_for_trajectory(
            "主站", main_matched, utm_track, common_zero
        )
        start_lonlat, end_lonlat = report.load_occlusion_coordinate_segment()
        passages = report.find_coordinate_segment_passes(
            "主站", main, windows, start_lonlat, end_lonlat
        )

        source = report.identify_kml_source_pass(passages)
        third = passages[passages["圈次"] == 3].iloc[0]

        self.assertEqual(len(passages), 3)
        self.assertEqual(source, ("主站", 3))
        self.assertLess(float(third["起点最近距离_m"]), 1e-6)
        self.assertLess(float(third["终点最近距离_m"]), 0.001)


class AnomalyArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = importlib.import_module("generate_环形道_formal_motion_report")
        cls.report.configure_matplotlib()
        cls.source = Path(cls.report.__file__).read_text(encoding="utf-8")

    def test_anomaly_artifact_names_are_declared(self):
        for name in (
            "环形道_正式运动段_异常距离时序与分类.png",
            "环形道_正式运动段_异常空间分布.png",
            "环形道_正式运动段_RINEX与定位解连续性诊断.png",
        ):
            self.assertIn(name, self.source)

    def test_spatial_plot_selects_only_epochs_strictly_over_five_metres(self):
        index = pd.date_range("2026-04-16 07:20:00", periods=5, freq="s")
        # The middle 2 m epoch is bridged into one merged anomaly segment but is
        # not itself a d_perp > 5 m anomalous epoch.
        matched = pd.DataFrame(
            {
                "distance_m": [5.0, 6.0, 2.0, 7.0, np.nan],
                "lon": [116.0, 116.1, 116.2, 116.3, 116.4],
                "lat": [40.0, 40.1, 40.2, 40.3, 40.4],
            },
            index=index,
        )

        points = self.report.strict_anomaly_epoch_points(matched)

        self.assertEqual(points.index.tolist(), [index[1], index[3]])

    def test_three_anomaly_figures_are_word_sized_and_nonempty(self):
        report = self.report
        index = pd.date_range(report.START, periods=12, freq="s")
        matched_by_vehicle = {
            vehicle: pd.DataFrame(
                {
                    "distance_m": np.linspace(1.0, 8.0, len(index)),
                    "lon": np.linspace(116.51, 116.52, len(index)) + offset,
                    "lat": np.linspace(39.99, 40.00, len(index)),
                },
                index=index,
            )
            for vehicle, offset in {"主站": 0.0, "从站1": 0.0001, "从站2": 0.0002}.items()
        }
        detail = pd.DataFrame(
            [
                {
                    "对象": vehicle,
                    "异常类型": "短时异常段" if vehicle != "从站2" else "持续异常段",
                    "开始时间": index[7],
                    "结束时间": index[-1],
                }
                for vehicle in matched_by_vehicle
            ]
        )
        reference = [
            report.MapPiece(
                name="固定轨道中心线",
                lon=np.array([116.51, 116.52]),
                lat=np.array([39.99, 40.00]),
                alt=np.zeros(2),
                columns=[],
            )
        ]
        diagnosis_rows = []
        for vehicle in matched_by_vehicle:
            for segment_number in range(1, 48):
                diagnosis_rows.append(
                    {
                        "对象": vehicle,
                        "异常开始": index[0] + pd.Timedelta(seconds=segment_number),
                        "RINEX_完整率_pct": 100.0,
                        "定位解_完整率_pct": 90.0,
                        "RINEX_最大时间间隔_s": 1.0,
                        "定位解_最大时间间隔_s": 3.0,
                    }
                )
        diagnosis = pd.DataFrame(diagnosis_rows)

        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(report, "ANOMALY_REPORT_DIR", Path(temp_dir)):
                paths = [
                    report.plot_anomaly_distance_series(matched_by_vehicle, detail),
                    report.plot_anomaly_spatial_distribution(reference, matched_by_vehicle),
                    report.plot_continuity_diagnosis(diagnosis),
                ]
            for output in paths:
                image = mpimg.imread(output)
                self.assertGreaterEqual(image.shape[0], 1000)
                self.assertGreaterEqual(image.shape[1], 1600)
                self.assertGreater(output.stat().st_size, 20_000)

    def test_empty_continuity_diagnosis_still_writes_a_readable_figure(self):
        report = self.report
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(report, "ANOMALY_REPORT_DIR", Path(temp_dir)):
                output = report.plot_continuity_diagnosis(pd.DataFrame())

            self.assertTrue(output.exists())
            self.assertGreater(output.stat().st_size, 10_000)

    def test_continuity_legend_uses_first_nonempty_vehicle_axes(self):
        report = self.report
        diagnosis = pd.DataFrame(
            {
                "对象": ["从站1", "从站1"],
                "异常开始": pd.date_range("2026-04-16 07:20:00", periods=2, freq="min"),
                "RINEX_完整率_pct": [100.0, 95.0],
                "定位解_完整率_pct": [90.0, 80.0],
                "RINEX_最大时间间隔_s": [1.0, 2.0],
                "定位解_最大时间间隔_s": [3.0, 4.0],
            }
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            with (
                patch.object(report, "ANOMALY_REPORT_DIR", Path(temp_dir)),
                patch.object(report.plt, "close"),
            ):
                report.plot_continuity_diagnosis(diagnosis)
                figure = report.plt.gcf()
        try:
            labels = [text.get_text() for text in figure.legends[0].get_texts()]
            self.assertEqual(
                labels,
                [
                    "RINEX完整率",
                    "定位解完整率",
                    "100% 基线",
                    "RINEX最大间隔",
                    "定位解最大间隔",
                ],
            )
        finally:
            plt.close(figure)

    def test_continuity_segment_axis_starts_at_one_without_zero_tick(self):
        report = self.report
        segment_count = 5
        diagnosis = pd.DataFrame(
            {
                "对象": ["从站1"] * segment_count,
                "异常开始": pd.date_range(
                    "2026-04-16 07:20:00", periods=segment_count, freq="min"
                ),
                "RINEX_完整率_pct": [100.0] * segment_count,
                "定位解_完整率_pct": [90.0] * segment_count,
                "RINEX_最大时间间隔_s": [1.0] * segment_count,
                "定位解_最大时间间隔_s": [3.0] * segment_count,
            }
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            with (
                patch.object(report, "ANOMALY_REPORT_DIR", Path(temp_dir)),
                patch.object(report.plt, "close"),
            ):
                report.plot_continuity_diagnosis(diagnosis)
                figure = report.plt.gcf()
        try:
            rover1_top = figure.axes[1]
            rover1_bottom = figure.axes[4]
            self.assertEqual(rover1_top.get_xlim(), (0.5, segment_count + 0.5))
            self.assertEqual(rover1_bottom.get_xlim(), (0.5, segment_count + 0.5))
            self.assertNotIn(0.0, rover1_bottom.get_xticks().tolist())
            self.assertTrue(all(not label.get_visible() for label in rover1_top.get_xticklabels()))
        finally:
            plt.close(figure)


class MarkdownDocxContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = importlib.import_module("generate_环形道_formal_motion_report")

    def test_missing_markdown_image_fails_with_line_and_resolved_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            markdown = root / "report.md"
            markdown.write_text("# 标题\n\n![缺图](images/missing.png)\n", encoding="utf-8")
            with self.assertRaises(FileNotFoundError) as raised:
                self.report.markdown_to_docx(markdown, root / "report.docx")

        message = str(raised.exception)
        self.assertIn("第3行", message)
        self.assertIn("images/missing.png", message)

    def test_markdown_to_docx_keeps_template_style_but_removes_old_body(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            template = root / "template.docx"
            source = self.report.Document()
            source.styles["Normal"].font.name = "SimSun"
            source.sections[0].left_margin = self.report.Inches(1.25)
            source.add_paragraph("必须被清除的旧正文")
            source.save(template)
            markdown = root / "report.md"
            markdown.write_text("# 新标题\n\n新正文\n", encoding="utf-8")
            output = root / "output.docx"

            self.report.markdown_to_docx(
                markdown,
                output,
                template_path=template,
            )
            result = self.report.Document(output)

        body = "\n".join(paragraph.text for paragraph in result.paragraphs)
        self.assertEqual(result.styles["Normal"].font.name, "SimSun")
        self.assertEqual(result.sections[0].left_margin, self.report.Inches(1.25))
        self.assertNotIn("必须被清除的旧正文", body)
        self.assertIn("新正文", body)

    def test_markdown_table_rejects_inconsistent_column_count_with_context(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            markdown = root / "report.md"
            markdown.write_text(
                "# 标题\n\n| A | B |\n| --- | --- |\n| only-one |\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError) as raised:
                self.report.markdown_to_docx(markdown, root / "report.docx")

        message = str(raised.exception)
        self.assertIn("表1", message)
        self.assertIn("第5行", message)
        self.assertIn("期望2列", message)
        self.assertIn("实际1列", message)

    def test_wide_markdown_table_uses_landscape_and_repeatable_unsplit_rows(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            markdown = root / "report.md"
            header = "| " + " | ".join(f"列{i}" for i in range(1, 11)) + " |"
            separator = "| " + " | ".join("---" for _ in range(10)) + " |"
            values = "| " + " | ".join(str(i) for i in range(1, 11)) + " |"
            markdown.write_text(
                "# 标题\n\n" + header + "\n" + separator + "\n" + values + "\n\n表后正文\n",
                encoding="utf-8",
            )
            docx_path = root / "report.docx"
            self.report.markdown_to_docx(markdown, docx_path)
            document = self.report.Document(docx_path)

        self.assertEqual(len(document.sections), 3)
        self.assertEqual(document.sections[1].orientation, self.report.WD_ORIENT.LANDSCAPE)
        self.assertEqual(document.sections[2].orientation, self.report.WD_ORIENT.PORTRAIT)
        rows = document.tables[0].rows
        self.assertTrue(rows[0]._tr.xpath("./w:trPr/w:tblHeader"))
        self.assertTrue(all(row._tr.xpath("./w:trPr/w:cantSplit") for row in rows))

    def test_short_nine_column_table_remains_in_portrait_section(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            markdown = root / "report.md"
            header = "| " + " | ".join(f"列{i}" for i in range(1, 10)) + " |"
            separator = "| " + " | ".join("---" for _ in range(9)) + " |"
            values = "| " + " | ".join(str(i) for i in range(1, 10)) + " |"
            markdown.write_text(
                "# 标题\n\n" + header + "\n" + separator + "\n" + values + "\n",
                encoding="utf-8",
            )
            docx_path = root / "report.docx"
            self.report.markdown_to_docx(markdown, docx_path)
            document = self.report.Document(docx_path)

        self.assertEqual(len(document.sections), 1)
        self.assertEqual(document.sections[0].orientation, self.report.WD_ORIENT.PORTRAIT)

    def test_table_escapes_pipes_backslashes_and_newlines_and_docx_restores_them(self):
        markdown_table = self.report.table(
            ["名称", "说明"],
            [[r"A\B|C", "第一行\n第二行"]],
        )
        self.assertIn(r"A\\B\|C", markdown_table)
        self.assertIn("第一行<br>第二行", markdown_table)

        document = self.report.Document()
        self.report.add_markdown_table(document, markdown_table.splitlines(), table_number=2, first_line_number=10)

        self.assertEqual(document.tables[0].cell(1, 0).text, r"A\B|C")
        self.assertEqual(document.tables[0].cell(1, 1).text, "第一行\n第二行")


if __name__ == "__main__":
    unittest.main()
