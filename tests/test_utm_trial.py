import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.utm_trial import build_method_comparison, write_trial_outputs


class UtmTrialTests(unittest.TestCase):
    def setUp(self):
        index = pd.to_datetime(["2026-04-16 07:11:31", "2026-04-16 07:11:32"])
        self.current = {
            "主站": pd.DataFrame(
                {"distance_m": [4.9, 5.1], "map_segment_index": [0, 1]}, index=index
            )
        }
        self.utm = {
            "主站": pd.DataFrame(
                {
                    "distance_m": [4.8, 5.2],
                    "vertical_track_error_m": [4.8, 5.2],
                    "map_segment_index": [0, 1],
                    "official_station_m": [10.0, 20.0],
                },
                index=index,
            )
        }

    def test_comparison_quantifies_statistics_and_threshold_changes(self):
        summary, epoch = build_method_comparison(self.current, self.utm, threshold_m=5.0)
        row = summary.iloc[0]
        self.assertEqual(row["对象"], "主站")
        self.assertEqual(int(row["5m分类变化历元数"]), 0)
        self.assertAlmostEqual(float(row["当前Mean_m"]), 5.0)
        self.assertAlmostEqual(float(row["UTM_Mean_m"]), 5.0)
        self.assertEqual(len(epoch["主站"]), 2)

    def test_writer_only_creates_files_below_requested_trial_directory(self):
        summary, epoch = build_method_comparison(self.current, self.utm, threshold_m=5.0)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output_dir = root / "utm_trial"
            paths = write_trial_outputs(output_dir, summary, epoch, {}, {})
            self.assertTrue(paths)
            self.assertTrue(all(path.is_relative_to(output_dir) for path in paths))
            self.assertFalse((root / "formal_motion_map_validation").exists())
            self.assertTrue((output_dir / "环形道_UTM地图匹配试算说明.md").exists())

    def test_project_entrypoint_uses_isolated_trial_output(self):
        source = (ROOT / "trial_环形道_utm_map_matching.py").read_text(encoding="utf-8")
        self.assertIn('REPORT_ROOT / "utm_trial"', source)
        self.assertIn("build_fixed_utm_track", source)
        self.assertIn("detect_anomaly_segments", source)
        self.assertNotIn("REPORT_MD.write_text", source)
        self.assertNotIn("REPORT_DOCX", source)


if __name__ == "__main__":
    unittest.main()
