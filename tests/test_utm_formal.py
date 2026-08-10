import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.utm_formal import (
    build_official_mileage_detail,
    build_official_lap_rows,
    compute_official_projected_speed,
)


def matched(station, distance=None):
    index = pd.date_range("2026-04-16 07:11:31", periods=len(station), freq="s")
    if distance is None:
        distance = np.zeros(len(station))
    return pd.DataFrame(
        {
            "official_station_m": station,
            "distance_m": distance,
            "map_piece": ["track.txt"] * len(station),
            "map_segment_index": np.arange(len(station)),
            "Q": [1] * len(station),
        },
        index=index,
    )


class UtmFormalTests(unittest.TestCase):
    def test_projected_speed_uses_official_station_and_unwraps_loop_zero(self):
        result = compute_official_projected_speed(
            matched([98.0, 99.0, 1.0, 4.0]),
            loop_length_m=100.0,
        )
        self.assertTrue(np.isnan(result.iloc[0]["projected_speed_mps"]))
        self.assertTrue(np.allclose(result["projected_speed_mps"].iloc[1:], [1.0, 2.0, 3.0]))
        self.assertTrue(np.allclose(result["official_continuous_station_m"], [0.0, 1.0, 3.0, 6.0]))

    def test_lap_rows_use_common_main_origin_and_official_loop_length(self):
        frame = matched([90.0, 95.0, 2.0, 50.0, 91.0])
        rows = build_official_lap_rows(
            "主站",
            frame,
            common_origin_station_m=90.0,
            loop_length_m=100.0,
        )
        self.assertEqual([row["圈次"] for row in rows], [1, 2])
        self.assertEqual(rows[1]["开始时间"], frame.index[-1].strftime("%Y-%m-%d %H:%M:%S"))
        self.assertEqual(rows[0]["闭合主环线长度_m"], 100.0)

    def test_mileage_detail_preserves_signed_relative_position(self):
        base = matched([95.0, 99.0, 3.0], [1.0, 2.0, 3.0])
        rover = matched([5.0, 9.0, 13.0], [2.0, 3.0, 4.0])
        detail = build_official_mileage_detail(base, rover, loop_length_m=100.0)
        self.assertTrue(np.allclose(detail["base_common_station_m"], [0.0, 4.0, 8.0]))
        self.assertTrue(np.allclose(detail["rover_common_station_m"], [10.0, 14.0, 18.0]))
        self.assertTrue(np.allclose(detail["signed_mileage_diff_m"], [10.0, 10.0, 10.0]))
        self.assertEqual(detail["main_loop_valid_epoch"].tolist(), [True, True, True])


if __name__ == "__main__":
    unittest.main()
