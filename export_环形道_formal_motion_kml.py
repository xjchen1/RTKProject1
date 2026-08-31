"""Export formal circular-track trajectories to KML.

关键算法索引：
1. 固定轨道中心线：`build_main_loop()` 构造原始闭合主环线，作为地图参考。
2. 轨迹融合：主站 single LLH 轨迹 + moving base RTK ENU 基线 -> 从站 LLH 轨迹。
3. 地图匹配：`match_trajectory_to_map()` 输出实际轨迹点和固定中心线投影点。
4. KML 输出：每辆车同时写入实际解算轨迹、固定中心线投影轨迹和累计里程零点。

常用调整区：``START/END``、输入结果路径以及 ``TRACK_STYLES``。正式中心线
由 ``build_main_loop()`` 当前闭环构造包装为唯一 ``固定轨道中心线``；不要
改回全部地图片段。运行会覆盖逐车/合并 KML、匹配 CSV、图片和摘要 JSON。
"""

import json
import sys
from pathlib import Path
from xml.sax.saxutils import escape

import matplotlib.pyplot as plt
import pandas as pd


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import (  # noqa: E402
    MapPiece,
    filter_time_range,
    fuse_baseline_with_base,
    load_baseline_solution,
    load_electronic_map,
    load_llh_solution,
    match_trajectory_to_map,
    piece_counts,
    plot_map_validation,
    summarize_map_errors,
)
from generate_环形道_single_base_report import build_main_loop  # noqa: E402


START = "2026-04-16 07:11:31"
END = "2026-04-16 07:45:00"
MAP_DIR = ROOT / "data" / "环形道" / "环形道电子地图"
RESULT_DIR = ROOT / "outputs" / "环形道" / "results"
BASE_SINGLE_POS = RESULT_DIR / "rtk_absolute" / "主站_RTK绝对轨迹.pos"
BASELINE_1 = RESULT_DIR / "主站_从站1_全程_0700_0745_ON.dat"
BASELINE_2 = RESULT_DIR / "主站_从站2_全程_0700_0745_ON.dat"
REPORT_DIR = ROOT / "outputs" / "环形道" / "reports" / "formal_motion_map_validation"
FIGURE_DIR = ROOT / "outputs" / "环形道" / "figures" / "formal_motion_map_validation"
KML_DIR = ROOT / "outputs" / "环形道" / "kml" / "formal_motion"


TRACK_STYLES = {
    "主站": ("ffb85700", "ff66c2ff"),
    "从站1": ("ff0e7fff", "ff66d9ff"),
    "从站2": ("ff2ca02c", "ff99dd99"),
}

def main() -> int:
    """融合三车轨迹、匹配固定中心线并输出全部 KML/CSV/图表。"""
    configure_matplotlib()
    for directory in [REPORT_DIR, FIGURE_DIR, KML_DIR]:
        directory.mkdir(parents=True, exist_ok=True)

    electronic_map_pieces = load_electronic_map(MAP_DIR)
    fixed_centerline_pieces = build_fixed_centerline_pieces(build_main_loop(electronic_map_pieces))
    base_trajectory = filter_time_range(load_llh_solution(BASE_SINGLE_POS, status_filter="single"), START, END)
    rover_baselines = {
        "从站1": filter_time_range(load_baseline_solution(BASELINE_1, status_filter="rtk"), START, END),
        "从站2": filter_time_range(load_baseline_solution(BASELINE_2, status_filter="rtk"), START, END),
    }
    trajectories_by_vehicle = {
        "主站": base_trajectory,
        "从站1": filter_time_range(fuse_baseline_with_base(rover_baselines["从站1"], base_trajectory), START, END),
        "从站2": filter_time_range(fuse_baseline_with_base(rover_baselines["从站2"], base_trajectory), START, END),
    }

    summary_rows = []
    dominant_pieces = {}
    matched_by_vehicle = {}
    for vehicle, trajectory in trajectories_by_vehicle.items():
        matched = match_trajectory_to_map(trajectory, fixed_centerline_pieces)
        matched_by_vehicle[vehicle] = matched
        write_matched_csv(REPORT_DIR / f"{vehicle}_正式运动段_matched_points.csv", matched)
        plot_map_validation(
            f"{vehicle} 正式运动段固定轨道中心线匹配",
            matched,
            fixed_centerline_pieces,
            FIGURE_DIR / f"{vehicle}_正式运动段_map_validation.png",
        )
        summary = summarize_map_errors(f"{vehicle} 正式运动段", matched)
        summary_rows.append(summary)
        dominant_pieces[vehicle] = piece_counts(matched)

    summary_df = pd.DataFrame(summary_rows)
    summary_df.to_csv(REPORT_DIR / "环形道_正式运动段_map_validation_summary.csv", index=False, encoding="utf-8-sig")
    (REPORT_DIR / "环形道_正式运动段_map_validation_summary.json").write_text(
        json.dumps(
            {
                "start": START,
                "end": END,
                "motion_definition": "07:10:21-07:11:21为共同静止准备段；07:11:31定义为第1圈开始和累计里程零点",
                "trajectory_source": "base .O/.N single plus moving base RTK relative baselines",
                "map_reference": "fixed track centerline",
                "map_piece_count": len(fixed_centerline_pieces),
                "map_pieces": [piece.name for piece in fixed_centerline_pieces],
                "summaries": summary_rows,
                "dominant_map_pieces": dominant_pieces,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    individual_kmls = []
    for vehicle, matched in matched_by_vehicle.items():
        output = KML_DIR / f"{vehicle}_正式运动段轨迹_含累计里程零点.kml"
        write_vehicle_kml(output, vehicle, matched)
        individual_kmls.append(str(output))

    combined = KML_DIR / "环形道_正式运动段_三车轨迹_含累计里程零点.kml"
    write_combined_kml(combined, matched_by_vehicle)

    print(
        json.dumps(
            {
                "summary_csv": str(REPORT_DIR / "环形道_正式运动段_map_validation_summary.csv"),
                "combined_kml": str(combined),
                "vehicle_kmls": individual_kmls,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def build_fixed_centerline_pieces(loop):
    """把原始闭合主环线包装为 KML 导出唯一使用的固定中心线。"""
    return [
        MapPiece(
            name="固定轨道中心线",
            lon=loop["lon"],
            lat=loop["lat"],
            alt=loop["lon"] * 0.0,
            columns=[],
        )
    ]


def configure_matplotlib() -> None:
    """配置中文字体和 ggplot 样式。"""
    plt.rcParams["font.sans-serif"] = ["Arial Unicode MS", "SimHei"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.style.use("ggplot")


def write_matched_csv(path: Path, matched: pd.DataFrame) -> None:
    """将匹配时间索引格式化到毫秒并覆盖写出 CSV。"""
    output_frame = matched.reset_index()
    output_frame["time"] = pd.to_datetime(output_frame["time"]).dt.strftime("%Y-%m-%d %H:%M:%S.%f").str[:-3]
    output_frame.to_csv(path, index=False, encoding="utf-8-sig")


def write_vehicle_kml(path: Path, vehicle: str, matched: pd.DataFrame) -> None:
    """写单车实际轨迹、中心线投影轨迹及各自零点。"""
    write_kml_document(path, f"{vehicle} 正式运动段轨迹", {vehicle: matched})


def write_combined_kml(path: Path, matched_by_vehicle: dict[str, pd.DataFrame]) -> None:
    """将三车两类轨迹和零点写入同一个 KML 文档。"""
    write_kml_document(path, "环形道正式运动段三车轨迹", matched_by_vehicle)


def write_kml_document(path: Path, name: str, matched_by_vehicle: dict[str, pd.DataFrame]) -> None:
    """Write actual and fixed-centerline projected trajectories into one KML document."""
    styles = []
    placemarks = []
    for vehicle, (track_color, projected_color) in TRACK_STYLES.items():
        styles.append(line_style(f"{vehicle}_track", track_color, 4))
        styles.append(line_style(f"{vehicle}_projected", projected_color, 3))
        styles.append(icon_style(f"{vehicle}_zero", track_color))

    for vehicle, matched in matched_by_vehicle.items():
        actual_coordinates = [
            (row.lon, row.lat, 0.0)
            for row in matched.itertuples()
            if pd.notna(row.lon) and pd.notna(row.lat)
        ]
        projected_coordinates = [
            (row.proj_lon, row.proj_lat, 0.0)
            for row in matched.itertuples()
            if pd.notna(row.proj_lon) and pd.notna(row.proj_lat)
        ]
        placemarks.append(line_placemark(f"{vehicle} 实际解算轨迹", f"{vehicle}_track", actual_coordinates))
        placemarks.append(line_placemark(f"{vehicle} 电子地图投影轨迹", f"{vehicle}_projected", projected_coordinates))
        first_epoch = matched.iloc[0]
        zero_time = pd.Timestamp(matched.index[0]).strftime("%Y-%m-%d %H:%M:%S")
        placemarks.append(
            point_placemark(
                f"{vehicle} 累计里程零点",
                f"{vehicle}_zero",
                float(first_epoch["lon"]),
                float(first_epoch["lat"]),
                f"正式运动段起点：{zero_time}；该点定义为{vehicle}累计里程0。",
            )
        )
        placemarks.append(
            point_placemark(
                f"{vehicle} 投影累计里程零点",
                f"{vehicle}_zero",
                float(first_epoch["proj_lon"]),
                float(first_epoch["proj_lat"]),
                f"正式运动段起点在电子地图上的投影点：{zero_time}；用于沿线累计里程起算。",
            )
        )

    content = f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <name>{escape(name)}</name>
{''.join(styles)}
{''.join(placemarks)}
  </Document>
</kml>
"""
    path.write_text(content, encoding="utf-8")


def line_style(style_id: str, color: str, width: int) -> str:
    """生成 KML LineStyle XML；颜色格式为 aabbggrr。"""
    return f"""    <Style id="{escape(style_id)}">
      <LineStyle>
        <color>{escape(color)}</color>
        <width>{width}</width>
      </LineStyle>
    </Style>
"""


def icon_style(style_id: str, color: str) -> str:
    """生成累计里程零点图标样式 XML。"""
    return f"""    <Style id="{escape(style_id)}">
      <IconStyle>
        <color>{escape(color)}</color>
        <scale>1.2</scale>
        <Icon>
          <href>http://maps.google.com/mapfiles/kml/paddle/ylw-circle.png</href>
        </Icon>
      </IconStyle>
    </Style>
"""


def line_placemark(name: str, style_id: str, coordinates) -> str:
    """生成贴地折线 Placemark；坐标顺序为 lon,lat,alt。"""
    coordinate_text = "\n".join(f"{lon:.10f},{lat:.10f},{alt:.3f}" for lon, lat, alt in coordinates)
    return f"""    <Placemark>
      <name>{escape(name)}</name>
      <styleUrl>#{escape(style_id)}</styleUrl>
      <LineString>
        <tessellate>1</tessellate>
        <altitudeMode>clampToGround</altitudeMode>
        <coordinates>
{coordinate_text}
        </coordinates>
      </LineString>
    </Placemark>
"""


def point_placemark(name: str, style_id: str, lon: float, lat: float, description: str) -> str:
    """生成贴地零点 Placemark，并对名称和描述做 XML 转义。"""
    return f"""    <Placemark>
      <name>{escape(name)}</name>
      <description>{escape(description)}</description>
      <styleUrl>#{escape(style_id)}</styleUrl>
      <Point>
        <altitudeMode>clampToGround</altitudeMode>
        <coordinates>{lon:.10f},{lat:.10f},0.000</coordinates>
      </Point>
    </Placemark>
"""


if __name__ == "__main__":
    raise SystemExit(main())
