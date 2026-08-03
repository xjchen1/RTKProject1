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
        algorithm_start = source.index('"## 3. 方法与数学模型"')
        doppler_formula = source.index('"Doppler 速度的基本观测方程')
        next_section = source.index('"## 4. 轨迹地图匹配结果"')

        self.assertLess(algorithm_start, doppler_formula)
        self.assertLess(doppler_formula, next_section)
        self.assertEqual(source.count('"Doppler 速度的基本观测方程'), 1)

    def test_revision_outputs_use_reports_root(self):
        self.assertEqual(
            speed_figures.REVISION_OUTPUT_DIR,
            Path(speed_figures.ROOT) / "outputs" / "环形道" / "reports",
        )

    def test_report_references_revised_figures_from_reports_root(self):
        source = Path(formal_report.__file__).read_text(encoding="utf-8")

        self.assertIn(
            '"![实验时段划分与沿线相对位置零点](环形道_实验时段划分与沿线相对位置零点_三车Doppler速度.png)"',
            source,
        )
        self.assertIn(
            '"![正式运动段基线长度与Doppler速度随时间变化](环形道_正式运动段基线长度与Doppler速度随时间变化.png)"',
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


if __name__ == "__main__":
    unittest.main()
