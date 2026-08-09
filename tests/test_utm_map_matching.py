import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import MapPiece
from rtk_project.utm_map_matching import build_fixed_utm_track


def piece(name, lon, lat, station):
    return MapPiece(
        name=name,
        lon=np.asarray(lon, dtype=float),
        lat=np.asarray(lat, dtype=float),
        alt=np.zeros(len(lon)),
        columns=[
            [str(x), str(y), "0", str(round(s * 100)), str(s)]
            for x, y, s in zip(lon, lat, station)
        ],
    )


class UtmTrackTests(unittest.TestCase):
    def test_builds_ordered_closed_track_from_official_station_column(self):
        first = piece("first.txt", [116.0, 116.001], [40.0, 40.0], [0.0, 100.0])
        second = piece("second.txt", [116.001, 116.0], [40.0, 40.0], [0.0, 120.0])

        track = build_fixed_utm_track(
            [second, first],
            ["first.txt", "second.txt"],
            epsg=32650,
        )

        self.assertEqual(track.epsg, 32650)
        self.assertEqual(track.segment_piece.tolist(), ["first.txt", "second.txt"])
        self.assertTrue(np.allclose(track.station_m, [0.0, 100.0, 220.0]))
        self.assertAlmostEqual(track.loop_length_m, 220.0)

    def test_rejects_non_monotonic_official_station(self):
        bad = piece("bad.txt", [116.0, 116.001, 116.002], [40.0] * 3, [0.0, 100.0, 90.0])
        with self.assertRaisesRegex(ValueError, "monotonic"):
            build_fixed_utm_track([bad], ["bad.txt"], epsg=32650)

    def test_rejects_disconnected_ordered_pieces(self):
        first = piece("first.txt", [116.0, 116.001], [40.0, 40.0], [0.0, 100.0])
        second = piece("second.txt", [116.01, 116.011], [40.0, 40.0], [0.0, 100.0])
        with self.assertRaisesRegex(ValueError, "connect"):
            build_fixed_utm_track([first, second], ["first.txt", "second.txt"], epsg=32650)


if __name__ == "__main__":
    unittest.main()
