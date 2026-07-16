import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.cli import main
from rtk_project.report import configure_matplotlib, generate_report
from rtk_project.validation import load_solution, run_validation


SAMPLE_LINES = """% sample
2025/09/12 06:02:09.000 0.0001 0.0003 -0.0004 1 12 0.0038 0.0047 0.0110 0.0017 -0.0054 -0.0020 -0.00 999.9
2025/09/12 06:02:10.000 0.0000 0.0001 0.0001 1 12 0.0035 0.0047 0.0109 0.0020 -0.0054 -0.0018 0.00 999.9
2025/09/12 06:02:11.000 0.0001 0.0001 0.0000 5 12 0.0034 0.0047 0.0110 0.0015 -0.0054 -0.0021 -0.00 999.9
"""

REFERENCE_LINES = """% ref
2025/09/12 06:02:09.000 0.0002 0.0001 -0.0005 1 12 0.0038 0.0047 0.0110 0.0017 -0.0054 -0.0020 -0.00 999.9
2025/09/12 06:02:10.000 0.0000 0.0000 0.0002 1 12 0.0035 0.0047 0.0109 0.0020 -0.0054 -0.0018 0.00 999.9
2025/09/12 06:02:11.000 0.0000 0.0001 0.0001 5 12 0.0034 0.0047 0.0110 0.0015 -0.0054 -0.0021 -0.00 999.9
"""


class ReportValidationTests(unittest.TestCase):
    def setUp(self):
        configure_matplotlib("ggplot")
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.solution_path = self.root / "solution.dat"
        self.reference_path = self.root / "reference.pos"
        self.figure_path = self.root / "figure.png"
        self.validation_figure = self.root / "validation.png"
        self.config_path = self.root / "config.json"

        self.solution_path.write_text(SAMPLE_LINES, encoding="utf-8")
        self.reference_path.write_text(REFERENCE_LINES, encoding="utf-8")
        self.config_path.write_text(
            json.dumps(
                {
                    "outputs": {
                        "root": str(self.root / "outputs"),
                        "results_dir": "results",
                        "reports_dir": "reports",
                        "figures_dir": "figures",
                        "logs_dir": "logs",
                    },
                    "plot": {"show": False, "style": "ggplot"},
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_load_solution_parses_expected_columns(self):
        loaded = load_solution(str(self.solution_path))
        self.assertEqual(list(loaded.columns), ["E", "N", "U", "Q", "Len"])
        self.assertEqual(len(loaded), 3)
        self.assertAlmostEqual(float(loaded.iloc[0]["E"]), 0.0001)

    def test_generate_report_returns_summary_and_figure(self):
        summary = generate_report(str(self.solution_path), str(self.figure_path), show=False)
        self.assertEqual(summary["epochs"], 3)
        self.assertAlmostEqual(summary["fix_rate"], 66.6666666667, places=3)
        self.assertTrue(self.figure_path.exists())

    def test_run_validation_returns_metrics_and_figure(self):
        summary = run_validation(
            str(self.solution_path),
            str(self.reference_path),
            str(self.validation_figure),
            show=False,
        )
        self.assertEqual(summary["epochs"], 3)
        self.assertGreater(summary["max_3d_error_mm"], 0.0)
        self.assertTrue(self.validation_figure.exists())

    def test_cli_report_writes_summary_file(self):
        exit_code = main(
            [
                "--config",
                str(self.config_path),
                "report",
                "--input",
                str(self.solution_path),
                "--figure-name",
                "report.png",
            ]
        )
        self.assertEqual(exit_code, 0)
        summary_file = self.root / "outputs" / "reports" / "report_summary.json"
        self.assertTrue(summary_file.exists())
        data = json.loads(summary_file.read_text(encoding="utf-8"))
        self.assertEqual(data["epochs"], 3)


if __name__ == "__main__":
    unittest.main()
