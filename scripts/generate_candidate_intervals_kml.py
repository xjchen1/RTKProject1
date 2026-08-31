"""Export the six signed-mileage candidate intervals as a KML overlay.

The overlay uses the formal two-piece electronic-map centerline and clips it
by official cumulative mileage.  It does not construct a new track or alter
any formal matching result.
"""

from __future__ import annotations

from pathlib import Path
import sys
import xml.etree.ElementTree as ET

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import load_electronic_map  # noqa: E402
from rtk_project.utm_map_matching import build_fixed_utm_track  # noqa: E402


MAP_DIR = ROOT / "data/环形道/环形道电子地图"
MAP_NAMES = (
    "1zT3合并总(无属性版)_pos_Pieces.txt",
    "new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt",
)
INTERVALS = (
    ROOT
    / "outputs/环形道/revised_analysis/signed_cross_track/spatial_bias_candidate_intervals.csv"
)
OUTPUT = (
    ROOT
    / "outputs/环形道/revised_analysis/signed_cross_track/spatial_bias_candidate_intervals.kml"
)
KML_NS = "http://www.opengis.net/kml/2.2"


def _element(parent: ET.Element, tag: str, text: str | None = None, **attrs: str) -> ET.Element:
    node = ET.SubElement(parent, f"{{{KML_NS}}}{tag}", attrs)
    if text is not None:
        node.text = text
    return node


def _interpolate_lon_lat(track, station_m: float) -> tuple[float, float]:
    station = np.asarray(track.station_m, dtype=float)
    i = int(np.searchsorted(station, station_m, side="right") - 1)
    i = max(0, min(i, len(station) - 2))
    span = station[i + 1] - station[i]
    fraction = 0.0 if span <= 0.0 else (station_m - station[i]) / span
    lon = float(track.lon[i] + fraction * (track.lon[i + 1] - track.lon[i]))
    lat = float(track.lat[i] + fraction * (track.lat[i + 1] - track.lat[i]))
    return lon, lat


def _clip_line(track, start_m: float, end_m: float) -> list[tuple[float, float]]:
    """Return a centerline slice including exact mileage endpoints."""
    station = np.asarray(track.station_m, dtype=float)
    points: list[tuple[float, float]] = [_interpolate_lon_lat(track, start_m)]
    interior = np.flatnonzero((station > start_m) & (station < end_m))
    points.extend((float(track.lon[i]), float(track.lat[i])) for i in interior)
    points.append(_interpolate_lon_lat(track, end_m))
    # Remove exact duplicate consecutive coordinates at a piece join.
    unique: list[tuple[float, float]] = []
    for point in points:
        if not unique or point != unique[-1]:
            unique.append(point)
    return unique


def _interval_pieces(row: pd.Series, loop_length_m: float) -> list[tuple[float, float]]:
    start = float(row["start_mileage"])
    end = float(row["end_mileage"])
    if bool(row.get("crosses_loop_origin", False)):
        return [(start, loop_length_m), (0.0, end)]
    return [(start, end)]


def _coordinates(points: list[tuple[float, float]]) -> str:
    return " ".join(f"{lon:.9f},{lat:.9f},0" for lon, lat in points)


def _add_linestring(parent: ET.Element, coordinates: str, style_url: str | None = None) -> None:
    line = _element(parent, "LineString")
    _element(line, "tessellate", "1")
    _element(line, "coordinates", coordinates)
    if style_url:
        # styleUrl belongs to Placemark, not LineString; this branch is kept
        # unused intentionally so the generated KML remains schema-clean.
        del style_url


def build_kml(intervals: pd.DataFrame, track, loop_length_m: float) -> ET.ElementTree:
    ET.register_namespace("", KML_NS)
    kml = ET.Element(f"{{{KML_NS}}}kml")
    document = _element(kml, "Document")
    _element(document, "name", "环形道空间集中偏置候选区段（正式累计里程）")
    _element(
        document,
        "description",
        "基于正式电子地图中心线和 S_match 的六个空间集中偏置候选区段。候选区段仅用于探索空间集中性，不表示已证明存在另一条轨道。",
    )

    center_style = _element(document, "Style", id="formalCenterline")
    center_line = _element(center_style, "LineStyle")
    _element(center_line, "color", "995F6B78")
    _element(center_line, "width", "2")

    candidate_style = _element(document, "Style", id="candidateInterval")
    candidate_line = _element(candidate_style, "LineStyle")
    _element(candidate_line, "color", "FF2289D8")
    _element(candidate_line, "width", "6")
    candidate_label = _element(candidate_style, "LabelStyle")
    _element(candidate_label, "color", "FF2289D8")
    _element(candidate_label, "scale", "1.0")

    reference_folder = _element(document, "Folder")
    _element(reference_folder, "name", "正式电子地图中心线（参考）")
    reference = _element(reference_folder, "Placemark")
    _element(reference, "name", f"正式中心线（0–{loop_length_m:.4f} m）")
    _element(reference, "styleUrl", "#formalCenterline")
    reference_line = _element(reference, "LineString")
    _element(reference_line, "tessellate", "1")
    _element(reference_line, "coordinates", _coordinates(list(zip(track.lon, track.lat))))

    candidate_folder = _element(document, "Folder")
    _element(candidate_folder, "name", "空间集中偏置候选区段 C01–C06")
    for _, row in intervals.sort_values("interval_id").iterrows():
        interval_id = str(row["interval_id"])
        start = float(row["start_mileage"])
        end = float(row["end_mileage"])
        common_sign = int(row["common_sign"])
        side = "左侧（正）" if common_sign > 0 else "右侧（负）" if common_sign < 0 else "符号不定"
        placemark = _element(candidate_folder, "Placemark")
        _element(placemark, "name", f"{interval_id} · {start:.0f}–{end:.0f} m")
        _element(placemark, "styleUrl", "#candidateInterval")
        description = (
            f"正式累计里程：{start:.0f}–{end:.0f} m\n"
            f"三车共同符号：{common_sign:+d}（{side}）\n"
            f"连续 50 m 分箱数：{int(row['number_of_bins'])}\n"
            f"跨车典型偏置幅度：{float(row['median_typical_bias']):.3f} m\n"
            "用途：探索空间集中性，不解释为已证明存在另一条轨道。"
        )
        _element(placemark, "description", description)
        extended = _element(placemark, "ExtendedData")
        for key, value in (
            ("interval_id", interval_id),
            ("start_mileage_m", f"{start:.3f}"),
            ("end_mileage_m", f"{end:.3f}"),
            ("number_of_bins", str(int(row["number_of_bins"]))),
            ("common_sign", str(common_sign)),
            ("median_typical_bias_m", f"{float(row['median_typical_bias']):.6f}"),
            ("max_typical_bias_m", f"{float(row['max_typical_bias']):.6f}"),
        ):
            data = _element(extended, "Data", name=key)
            _element(data, "value", value)

        pieces = _interval_pieces(row, loop_length_m)
        if len(pieces) == 1:
            line = _element(placemark, "LineString")
            _element(line, "tessellate", "1")
            _element(line, "coordinates", _coordinates(_clip_line(track, *pieces[0])))
        else:
            multi = _element(placemark, "MultiGeometry")
            for piece in pieces:
                line = _element(multi, "LineString")
                _element(line, "tessellate", "1")
                _element(line, "coordinates", _coordinates(_clip_line(track, *piece)))

    return ET.ElementTree(kml)


def main() -> Path:
    intervals = pd.read_csv(INTERVALS, encoding="utf-8-sig")
    required = {
        "interval_id",
        "start_mileage",
        "end_mileage",
        "number_of_bins",
        "common_sign",
        "median_typical_bias",
        "max_typical_bias",
    }
    missing = required - set(intervals.columns)
    if missing:
        raise ValueError(f"candidate interval CSV missing columns: {sorted(missing)}")
    pieces = load_electronic_map(MAP_DIR)
    track = build_fixed_utm_track(pieces, MAP_NAMES, epsg=32650)
    tree = build_kml(intervals, track, track.loop_length_m)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(tree, space="  ")
    tree.write(OUTPUT, encoding="utf-8", xml_declaration=True)
    print(OUTPUT)
    return OUTPUT


if __name__ == "__main__":
    main()
