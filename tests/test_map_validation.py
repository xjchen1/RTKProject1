import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import (
    llh_to_enu_delta,
    load_baseline_solution,
    load_electronic_map,
    load_llh_solution,
    match_trajectory_to_map,
    summarize_map_errors,
    validate_horizontal_baseline_against_map,
)


class MapValidationTests(unittest.TestCase):
    def test_baseline_validation_uses_projected_utm_coordinates_when_available(self):
        index = pd.to_datetime(["2026-04-16 07:11:31"])
        baseline = pd.DataFrame(
            {"e": [3.5], "n": [4.5], "u": [0.0], "Q": [1], "ns": [12]},
            index=index,
        )
        base = pd.DataFrame(
            {
                "proj_lon": [117.0],
                "proj_lat": [40.0],
                "proj_utm_e_m": [500000.0],
                "proj_utm_n_m": [4400000.0],
                "distance_m": [1.0],
                "map_piece": ["track"],
            },
            index=index,
        )
        rover = pd.DataFrame(
            {
                "proj_lon": [117.0],
                "proj_lat": [40.0],
                "proj_utm_e_m": [500003.0],
                "proj_utm_n_m": [4400004.0],
                "distance_m": [2.0],
                "map_piece": ["track"],
            },
            index=index,
        )

        result = validate_horizontal_baseline_against_map("test", baseline, base, rover)

        self.assertEqual(float(result.iloc[0]["ref_e_m"]), 3.0)
        self.assertEqual(float(result.iloc[0]["ref_n_m"]), 4.0)
        self.assertEqual(float(result.iloc[0]["delta_e_m"]), 0.5)
        self.assertEqual(float(result.iloc[0]["delta_n_m"]), 0.5)

    def test_map_matching_projects_to_nearest_segment(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            map_dir = Path(temp_dir)
            (map_dir / "piece.txt").write_text(
                "116.000000 40.000000 0 0 0\n"
                "116.001000 40.000000 0 100 100\n",
                encoding="utf-8",
            )

            pieces = load_electronic_map(map_dir)
            trajectory = pd.DataFrame(
                {
                    "lat": [40.000009],
                    "lon": [116.000500],
                    "h": [0.0],
                    "Q": [1],
                },
                index=pd.to_datetime(["2026-04-16 07:00:00"]),
            )

            matched = match_trajectory_to_map(trajectory, pieces)
            summary = summarize_map_errors("sample", matched)

            self.assertEqual(len(pieces), 1)
            self.assertEqual(len(matched), 1)
            self.assertEqual(matched.iloc[0]["map_piece"], "piece.txt")
            self.assertGreater(matched.iloc[0]["distance_m"], 0.9)
            self.assertLess(matched.iloc[0]["distance_m"], 1.1)
            self.assertAlmostEqual(summary["fix_rate_percent"], 100.0)

    def test_llh_to_enu_delta_returns_local_east_component(self):
        east, north, up = llh_to_enu_delta(
            [40.0],
            [116.0],
            [0.0],
            [40.0],
            [116.001],
            [0.0],
        )

        self.assertGreater(float(east[0]), 85.0)
        self.assertLess(float(east[0]), 86.0)
        self.assertLess(abs(float(north[0])), 0.01)
        self.assertLess(abs(float(up[0])), 0.01)

    def test_load_llh_solution_reads_rtk_pos(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            pos_path = Path(temp_dir) / "trajectory.pos"
            pos_path.write_text(
                "%  GPST                  latitude(deg) longitude(deg)  height(m)   Q  ns\n"
                "2026/04/16 07:00:00.000   39.900000000  116.500000000    30.0000   1  18\n"
                "2026/04/16 07:00:01.000   39.900001000  116.500001000    30.1000   2  17\n",
                encoding="utf-8",
            )

            all_epochs = load_llh_solution(pos_path)
            fix_epochs = load_llh_solution(pos_path, status_filter="fix")

            self.assertEqual(len(all_epochs), 2)
            self.assertEqual(len(fix_epochs), 1)
            self.assertAlmostEqual(float(all_epochs.iloc[0]["lat"]), 39.9)
            self.assertEqual(int(fix_epochs.iloc[0]["Q"]), 1)

    def test_load_baseline_solution_rtk_filter_excludes_single(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "baseline.dat"
            path.write_text(
                "%  GPST                  e-baseline(m)  n-baseline(m)  u-baseline(m)   Q  ns\n"
                "2026/04/16 07:00:00.000 1.0 2.0 3.0 1 10 0 0 0 0 0 0 0 1.0\n"
                "2026/04/16 07:00:01.000 1.0 2.0 3.0 2 10 0 0 0 0 0 0 0 1.0\n"
                "2026/04/16 07:00:02.000 1.0 2.0 3.0 5 10 0 0 0 0 0 0 0 1.0\n",
                encoding="utf-8",
            )

            rtk_epochs = load_baseline_solution(path, status_filter="rtk")

            self.assertEqual(len(rtk_epochs), 2)
            self.assertEqual(set(rtk_epochs["Q"].astype(int)), {1, 2})


if __name__ == "__main__":
    unittest.main()
