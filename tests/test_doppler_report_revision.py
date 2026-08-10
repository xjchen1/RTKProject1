import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch

import matplotlib.pyplot as plt
import pandas as pd

import compute_环形道_doppler_velocity as doppler
import generate_环形道_formal_motion_report as formal_report
import update_环形道_speed_metric_figures as speed_figures


class DopplerReportRevisionTests(unittest.TestCase):
    def _load_persistent_intervals_from(self, anomaly_dir: Path):
        with patch.object(speed_figures.report, "ANOMALY_REPORT_DIR", anomaly_dir):
            return speed_figures.load_persistent_intervals()

    def test_scope_figure_keeps_each_vehicle_doppler_speed_separate(self):
        index = pd.date_range("2026-04-16 07:11:31", periods=5, freq="s")
        doppler_by_vehicle = {
            "主站": pd.DataFrame({"doppler_speed_kmh": [10, 20, 30, 40, 50]}, index=index),
            "从站1": pd.DataFrame({"doppler_speed_kmh": [11, 21, 31, 41, 51]}, index=index),
            "从站2": pd.DataFrame({"doppler_speed_kmh": [12, 22, 32, 42, 52]}, index=index),
        }

        plotted = speed_figures.build_vehicle_doppler_plot_series(doppler_by_vehicle)

        self.assertEqual(list(plotted.columns), ["主站", "从站1", "从站2"])
        self.assertEqual(plotted.loc[index[2], "主站"], 30)
        self.assertEqual(plotted.loc[index[2], "从站1"], 31)
        self.assertEqual(plotted.loc[index[2], "从站2"], 32)

    def test_doppler_model_formulas_are_in_algorithm_section(self):
        source = Path(formal_report.__file__).read_text(encoding="utf-8")
        algorithm_start = source.index('"## 4. 方法与数学模型"')
        doppler_formula = source.index('"Doppler 速度的基本观测方程')
        next_section = source.index('"## 5. 轨迹地图匹配结果"')

        self.assertLess(algorithm_start, doppler_formula)
        self.assertLess(doppler_formula, next_section)
        self.assertEqual(source.count('"Doppler 速度的基本观测方程'), 1)

    def test_revision_outputs_use_reports_root(self):
        self.assertEqual(
            speed_figures.REVISION_OUTPUT_DIR,
            Path(speed_figures.ROOT) / "outputs" / "环形道" / "reports",
        )

    def test_report_references_revised_figures_from_isolated_utm_formal_tree(self):
        source = Path(formal_report.__file__).read_text(encoding="utf-8")

        self.assertIn(
            '"![实验时段划分与沿线相对位置零点](utm_formal/figures/speed/环形道_实验时段划分与沿线相对位置零点_三车Doppler速度.png)"',
            source,
        )
        self.assertIn(
            '"![正式运动段基线长度与Doppler速度随时间变化](utm_formal/figures/baseline_validation/环形道_正式运动段基线长度与Doppler速度随时间变化.png)"',
            source,
        )

    def test_scope_speed_marks_have_no_anomaly_band_or_legend(self):
        fig, ax = plt.subplots()
        try:
            speed_figures.add_time_marks(ax)
            labels = ax.get_legend_handles_labels()[1]

            self.assertEqual(len(ax.patches), 2)
            self.assertFalse(any("异常" in label or "核查" in label for label in labels))
        finally:
            plt.close(fig)

    def test_doppler_comparison_has_no_anomaly_band_or_legend(self):
        index = pd.date_range("2026-04-16 07:11:31", periods=5, freq="s")
        frame = pd.DataFrame(
            {
                "time": index,
                "speed_kmh": [30.0, 31.0, 32.0, 33.0, 34.0],
                "position_speed_kmh_5epoch_median": [30.0, 31.0, 32.0, 33.0, 34.0],
                "doppler_speed_kmh": [29.0, 30.0, 31.0, 32.0, 33.0],
                "doppler_speed_kmh_5epoch_median": [29.0, 30.0, 31.0, 32.0, 33.0],
            }
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            for vehicle in ["主站", "从站1", "从站2"]:
                frame.to_csv(output_dir / f"{vehicle}_GNSS_Doppler速度与位置差分速度对比.csv", index=False)
            with (
                patch.object(doppler, "REPORT_DIR", output_dir),
                patch.object(doppler, "FIG_DIR", output_dir),
                patch.object(doppler.plt, "close"),
            ):
                doppler.plot_comparison()
                figure = doppler.plt.gcf()
        try:
            for ax in figure.axes:
                labels = ax.get_legend_handles_labels()[1]
                self.assertEqual(len(ax.patches), 0)
                self.assertFalse(any("异常" in label or "核查" in label for label in labels))
        finally:
            plt.close(figure)

    def test_persistent_interval_loader_returns_fixed_empty_contract_for_missing_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            result = self._load_persistent_intervals_from(Path(temp_dir))

        self.assertEqual(result, {"主站": [], "从站1": [], "从站2": []})

    def test_persistent_interval_loader_returns_fixed_empty_contract_for_zero_byte_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            anomaly_dir = Path(temp_dir)
            (anomaly_dir / "环形道_正式运动段_全部异常段明细.csv").write_bytes(b"")

            result = self._load_persistent_intervals_from(anomaly_dir)

        self.assertEqual(result, {"主站": [], "从站1": [], "从站2": []})

    def test_persistent_interval_loader_returns_fixed_empty_contract_for_header_only_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            anomaly_dir = Path(temp_dir)
            pd.DataFrame(columns=["对象", "异常类型", "开始时间", "结束时间"]).to_csv(
                anomaly_dir / "环形道_正式运动段_全部异常段明细.csv", index=False
            )

            result = self._load_persistent_intervals_from(anomaly_dir)

        self.assertEqual(result, {"主站": [], "从站1": [], "从站2": []})

    def test_persistent_interval_loader_rejects_missing_schema_with_path_and_columns(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            anomaly_dir = Path(temp_dir)
            detail_path = anomaly_dir / "环形道_正式运动段_全部异常段明细.csv"
            pd.DataFrame({"对象": ["主站"], "异常类型": ["持续异常段"]}).to_csv(detail_path, index=False)

            with self.assertRaises(ValueError) as raised:
                self._load_persistent_intervals_from(anomaly_dir)

        message = str(raised.exception)
        self.assertIn(str(detail_path), message)
        self.assertIn("开始时间", message)
        self.assertIn("结束时间", message)

    def test_persistent_interval_loader_rejects_invalid_persistent_time_with_csv_row(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            anomaly_dir = Path(temp_dir)
            detail_path = anomaly_dir / "环形道_正式运动段_全部异常段明细.csv"
            pd.DataFrame(
                [{"对象": "主站", "异常类型": "持续异常段", "开始时间": "bad-time", "结束时间": "2026-04-16 07:20:11"}]
            ).to_csv(detail_path, index=False)

            with self.assertRaises(ValueError) as raised:
                self._load_persistent_intervals_from(anomaly_dir)

        message = str(raised.exception)
        self.assertIn(str(detail_path), message)
        self.assertIn("CSV行号 2", message)
        self.assertIn("主站", message)
        self.assertIn("bad-time", message)

    def test_persistent_interval_loader_rejects_reversed_interval_with_csv_row(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            anomaly_dir = Path(temp_dir)
            detail_path = anomaly_dir / "环形道_正式运动段_全部异常段明细.csv"
            pd.DataFrame(
                [{"对象": "从站1", "异常类型": "持续异常段", "开始时间": "2026-04-16 07:20:12", "结束时间": "2026-04-16 07:20:11"}]
            ).to_csv(detail_path, index=False)

            with self.assertRaises(ValueError) as raised:
                self._load_persistent_intervals_from(anomaly_dir)

        message = str(raised.exception)
        self.assertIn(str(detail_path), message)
        self.assertIn("CSV行号 2", message)
        self.assertIn("从站1", message)
        self.assertIn("2026-04-16 07:20:12", message)
        self.assertIn("2026-04-16 07:20:11", message)

    def test_persistent_interval_loader_rejects_unknown_vehicle(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            anomaly_dir = Path(temp_dir)
            detail_path = anomaly_dir / "环形道_正式运动段_全部异常段明细.csv"
            pd.DataFrame(
                [{"对象": "未知车", "异常类型": "持续异常段", "开始时间": "2026-04-16 07:20:00", "结束时间": "2026-04-16 07:20:11"}]
            ).to_csv(detail_path, index=False)

            with self.assertRaises(ValueError) as raised:
                self._load_persistent_intervals_from(anomaly_dir)

        message = str(raised.exception)
        self.assertIn(str(detail_path), message)
        self.assertIn("CSV行号 2", message)
        self.assertIn("未知车", message)

    def test_persistent_interval_loader_filters_short_rows_and_sorts_stably(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            anomaly_dir = Path(temp_dir)
            detail_path = anomaly_dir / "环形道_正式运动段_全部异常段明细.csv"
            pd.DataFrame(
                [
                    {"对象": "从站2", "异常类型": "持续异常段", "开始时间": "2026-04-16 07:30:00", "结束时间": "2026-04-16 07:30:12"},
                    {"对象": "主站", "异常类型": "短时异常段", "开始时间": "ignored-bad-time", "结束时间": "ignored-bad-time"},
                    {"对象": "主站", "异常类型": "持续异常段", "开始时间": "2026-04-16 07:20:00", "结束时间": "2026-04-16 07:20:11"},
                    {"对象": "从站2", "异常类型": "持续异常段", "开始时间": "2026-04-16 07:25:00", "结束时间": "2026-04-16 07:25:11"},
                    {"对象": "从站2", "异常类型": "持续异常段", "开始时间": "2026-04-16 07:30:00", "结束时间": "2026-04-16 07:30:11"},
                ]
            ).to_csv(detail_path, index=False)

            result = self._load_persistent_intervals_from(anomaly_dir)

        self.assertEqual(
            result,
            {
                "主站": [(pd.Timestamp("2026-04-16 07:20:00"), pd.Timestamp("2026-04-16 07:20:11"))],
                "从站1": [],
                "从站2": [
                    (pd.Timestamp("2026-04-16 07:25:00"), pd.Timestamp("2026-04-16 07:25:11")),
                    (pd.Timestamp("2026-04-16 07:30:00"), pd.Timestamp("2026-04-16 07:30:12")),
                    (pd.Timestamp("2026-04-16 07:30:00"), pd.Timestamp("2026-04-16 07:30:11")),
                ],
            },
        )


if __name__ == "__main__":
    unittest.main()
