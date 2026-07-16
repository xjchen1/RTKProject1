import math
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.kml_export import detect_rtk_solution_kind, load_track_for_kml, write_kml
from rtk_project.trajectory import (
    generate_following_ecef_track,
    generate_following_track,
    is_closed_loop,
    is_ecef_track_file,
    load_ecef_track,
    load_track,
    save_ecef_track,
    save_track,
)


class TrajectoryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.track_path = self.root / "track.txt"
        self.output_path = self.root / "track_generated.txt"
        self.track_path.write_text(_build_straight_track(), encoding="utf-8")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_load_track_reads_four_columns(self):
        points = load_track(str(self.track_path))
        self.assertEqual(len(points), 4)
        self.assertEqual(points[0].time_text, "0")
        self.assertAlmostEqual(points[1].alt, 36.2)

    def test_generate_following_track_on_open_path_clamps_to_start(self):
        points = load_track(str(self.track_path))
        generated = generate_following_track(points, baseline_m=20.0, relation="behind", closed_loop=False)

        self.assertAlmostEqual(generated[0].lon, points[0].lon)
        self.assertAlmostEqual(generated[0].lat, points[0].lat)
        self.assertAlmostEqual(generated[0].alt, points[0].alt)

        self.assertAlmostEqual(generated[-1].lon, points[1].lon, places=8)
        self.assertAlmostEqual(generated[-1].lat, points[1].lat, places=7)
        self.assertAlmostEqual(generated[-1].alt, points[1].alt, places=3)
        self.assertEqual(generated[-1].time_text, points[-1].time_text)

    def test_save_track_writes_output_file(self):
        points = generate_following_track(load_track(str(self.track_path)), baseline_m=20.0, closed_loop=False)
        save_track(str(self.output_path), points)
        self.assertTrue(self.output_path.exists())
        rows = self.output_path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(rows), 4)

    def test_generate_following_ecef_track_keeps_non_position_columns(self):
        ecef_path = self.root / "ecef_track.txt"
        ecef_output = self.root / "ecef_generated.txt"
        ecef_path.write_text(_build_ecef_track(), encoding="utf-8")

        self.assertTrue(is_ecef_track_file(str(ecef_path)))

        header, rows = load_ecef_track(str(ecef_path))
        generated = generate_following_ecef_track(rows, baseline_m=20.0, relation="behind", closed_loop=False)
        save_ecef_track(str(ecef_output), header, generated)

        self.assertEqual(generated[0].suffix_columns, rows[0].suffix_columns)
        self.assertEqual(generated[-1].suffix_columns, rows[-1].suffix_columns)
        self.assertAlmostEqual(generated[-1].x, rows[1].x, places=6)
        self.assertAlmostEqual(generated[-1].y, rows[1].y, places=6)
        self.assertAlmostEqual(generated[-1].z, rows[1].z, places=6)
        self.assertEqual(ecef_output.read_text(encoding="utf-8").splitlines()[0].startswith("WN dSOW"), True)

    def test_kml_export_supports_ecef_track(self):
        ecef_path = self.root / "ecef_track.txt"
        kml_path = self.root / "track.kml"
        ecef_path.write_text(_build_ecef_track(), encoding="utf-8")

        coordinates = load_track_for_kml(str(ecef_path))
        write_kml(str(kml_path), coordinates, name="ecef-track", stride=2)

        content = kml_path.read_text(encoding="utf-8")
        self.assertIn("<kml", content)
        self.assertIn("<LineString>", content)
        self.assertIn("ecef-track", content)

    def test_kml_export_supports_llh_solution_file(self):
        llh_path = self.root / "station.pos"
        llh_path.write_text(_build_llh_solution(), encoding="utf-8")

        kind = detect_rtk_solution_kind(str(llh_path))
        self.assertEqual(kind, "llh")

        all_points = load_track_for_kml(str(llh_path), input_format="auto", status_filter="all")
        self.assertEqual(len(all_points), 3)
        self.assertAlmostEqual(all_points[0][0], 116.1000, places=6)
        self.assertAlmostEqual(all_points[0][1], 40.1000, places=6)

        fix_points = load_track_for_kml(str(llh_path), input_format="auto", status_filter="fix")
        self.assertEqual(len(fix_points), 2)

    def test_closed_loop_track_is_detected_and_shifted_on_same_circle(self):
        loop_path = self.root / "loop.txt"
        loop_path.write_text(_build_loop_track(), encoding="utf-8")
        points = load_track(str(loop_path))

        self.assertTrue(is_closed_loop(points))

        generated = generate_following_track(points, baseline_m=200.0, relation="behind", closed_loop=True)
        expected_angle = 200.0 / 500.0

        for source, target in zip(points, generated):
            source_x, source_y = _local_xy(source.lon, source.lat, 116.0, 40.0)
            target_x, target_y = _local_xy(target.lon, target.lat, 116.0, 40.0)
            source_angle = math.atan2(source_y, source_x)
            target_angle = math.atan2(target_y, target_x)
            delta = _normalize_angle(source_angle - target_angle)
            self.assertAlmostEqual(delta, expected_angle, delta=0.05)


def _normalize_angle(value: float) -> float:
    while value <= -math.pi:
        value += 2 * math.pi
    while value > math.pi:
        value -= 2 * math.pi
    return value


def _build_loop_track() -> str:
    center_lon = 116.0
    center_lat = 40.0
    radius_m = 500.0
    lines = []
    for idx in range(24):
        angle = idx * (2 * math.pi / 24)
        x = radius_m * math.cos(angle)
        y = radius_m * math.sin(angle)
        lon = center_lon + math.degrees(x / (6378137.0 * math.cos(math.radians(center_lat))))
        lat = center_lat + math.degrees(y / 6378137.0)
        lines.append(f"{lon:.10f} {lat:.10f} 30.000 {idx}")
    return "\n".join(lines) + "\n"


def _build_straight_track() -> str:
    center_lon = 116.0
    center_lat = 40.0
    lines = []
    for idx, x_m in enumerate([0.0, 10.0, 20.0, 30.0]):
        lon = center_lon + math.degrees(x_m / (6378137.0 * math.cos(math.radians(center_lat))))
        lines.append(f"{lon:.10f} {center_lat:.10f} {36.1 + idx * 0.1:.3f} {idx}")
    return "\n".join(lines) + "\n"


def _build_ecef_track() -> str:
    header = "WN dSOW PosX(m) PosY(m) PosZ(m) VelX(m/s) VelY(m/s) VelZ(m/s) AccX(m/s2) AccY(m/s2) AccZ(m/s2) JekX(m/s3) JekY(m/s3) JekZ(m/s3)"
    rows = []
    for idx, x_m in enumerate([0.0, 10.0, 20.0, 30.0]):
        rows.append(
            " ".join(
                [
                    "0",
                    f"{idx * 0.02:.6f}",
                    f"{x_m:.15e}",
                    f"{1000.0:.15e}",
                    f"{2000.0:.15e}",
                    "1.0",
                    "2.0",
                    "3.0",
                    "4.0",
                    "5.0",
                    "6.0",
                    "7.0",
                    "8.0",
                    "9.0",
                ]
            )
        )
    return header + "\n" + "\n".join(rows) + "\n"


def _build_llh_solution() -> str:
    return """% sample llh
% (lat/lon/height=WGS84/ellipsoidal,Q=1:fix,2:float,3:sbas,4:dgps,5:single,6:ppp,ns=# of satellites)
2017/09/08 01:20:19.000   40.100000000  116.100000000    45.0000   1   8   0.01   0.01   0.03   0.0   0.0   0.0   0.00    3.0
2017/09/08 01:20:20.000   40.100100000  116.100200000    45.1000   2   8   0.01   0.01   0.03   0.0   0.0   0.0   0.00    1.5
2017/09/08 01:20:21.000   40.100300000  116.100500000    45.3000   1   8   0.01   0.01   0.03   0.0   0.0   0.0   0.00    4.0
"""


def _local_xy(lon: float, lat: float, origin_lon: float, origin_lat: float) -> tuple[float, float]:
    x = math.radians(lon - origin_lon) * 6378137.0 * math.cos(math.radians(origin_lat))
    y = math.radians(lat - origin_lat) * 6378137.0
    return x, y


if __name__ == "__main__":
    unittest.main()
