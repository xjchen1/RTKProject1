"""把轨迹 TXT 或 RTKLIB 结果转换为 Google Earth KML 的便捷入口。

未提供路径时使用图形选择器。ENU baseline 是相对坐标，必须提供基站 WGS84
经纬高；LLH/ECEF/普通经纬度轨迹不需要原点。关键可调项是采样步长、状态
过滤、时间/距离断点和 KML 高程模式。
"""

import argparse
import importlib
import sys
from pathlib import Path
from typing import Optional

from file_picker import pick_existing_file, pick_save_file


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"


def load_functions():
    """延迟加载 :mod:`rtk_project.kml_export`。"""
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    module = importlib.import_module("rtk_project.kml_export")
    return module


def build_parser() -> argparse.ArgumentParser:
    """构造格式、原点、状态着色、断点和采样参数。"""
    parser = argparse.ArgumentParser(description="Convert trajectory txt file to KML for Google Earth")
    parser.add_argument("--input", help="Source txt track file")
    parser.add_argument("--output", help="Output kml file")
    parser.add_argument("--name", help="KML track name")
    parser.add_argument(
        "--input-format",
        choices=["auto", "track", "rtk"],
        default="auto",
        help="Input format: track txt/ecef txt or RTK solution file",
    )
    parser.add_argument("--origin-lat", type=float, help="Origin latitude for RTK solution input")
    parser.add_argument("--origin-lon", type=float, help="Origin longitude for RTK solution input")
    parser.add_argument("--origin-alt", type=float, default=0.0, help="Origin altitude in meters for RTK input")
    parser.add_argument(
        "--status-filter",
        choices=["all", "fix", "float", "single"],
        default="all",
        help="Filter RTK solution by status Q",
    )
    parser.add_argument("--stride", type=int, default=1, help="Export every Nth point")
    parser.add_argument(
        "--color-by-status",
        action="store_true",
        help="Use different line colors for RTK fix/float/single status",
    )
    parser.add_argument(
        "--break-gap-sec",
        type=float,
        default=2.0,
        help="Split RTK line when epoch time gap exceeds this value (seconds)",
    )
    parser.add_argument(
        "--break-distance-m",
        type=float,
        default=200.0,
        help="Split RTK line when consecutive point jump exceeds this value (meters)",
    )
    parser.add_argument(
        "--altitude-mode",
        choices=["absolute", "clampToGround", "relativeToGround"],
        default="absolute",
        help="KML altitude mode",
    )
    return parser


def resolve_input(cli_value: Optional[str]) -> str:
    """返回显式输入或打开轨迹/结果文件选择器。"""
    if cli_value:
        return cli_value

    return pick_existing_file(
        "请选择轨迹/解算结果文件",
        (
            "outputs/results/hxd",
            "outputs/results/nav_analysis_report.dat",
            "data/tracks/TRJ_NEU_环形道_T23-1线-0至160加速.txt",
            "data/tracks/mapdata_track2.txt",
        ),
    )


def resolve_output(cli_value: Optional[str], input_path: str, helpers) -> str:
    """返回显式输出，或把输入后缀替换为 .kml 后打开保存选择器。"""
    if cli_value:
        return cli_value

    default_name = helpers.build_default_kml_output(input_path)
    return pick_save_file("请选择输出 KML 文件", default_name)


def resolve_name(cli_value: Optional[str], input_path: str) -> str:
    """返回显式 KML 名称，默认使用输入文件主名。"""
    if cli_value:
        return cli_value
    return Path(input_path).stem


def resolve_rtk_origin(args, helpers, input_path: str) -> tuple:
    """仅为 ENU RTK 结果获取原点 ``(lat, lon, alt_m)``。

    参数不完整时循环询问数值；普通轨迹和 LLH 结果返回空原点。
    """
    if args.input_format == "track":
        return None, None, 0.0

    kind = helpers.detect_rtk_solution_kind(input_path) if args.input_format in {"auto", "rtk"} else None
    if kind != "enu":
        return None, None, 0.0

    lat = args.origin_lat
    lon = args.origin_lon
    alt = args.origin_alt
    if lat is not None and lon is not None:
        return lat, lon, alt

    while True:
        raw_lat = input("检测到 RTK 结果文件，请输入基站纬度 (WGS84, 十进制度): ").strip()
        raw_lon = input("请输入基站经度 (WGS84, 十进制度): ").strip()
        raw_alt = input(f"请输入基站高程 (m，直接回车默认 {alt}): ").strip()
        try:
            lat = float(raw_lat)
            lon = float(raw_lon)
            alt = float(raw_alt) if raw_alt else alt
            return lat, lon, alt
        except ValueError:
            print("输入格式错误，请重新输入数值。")


if __name__ == "__main__":
    args = build_parser().parse_args()
    helpers = load_functions()
    input_path = resolve_input(args.input)
    output_path = resolve_output(args.output, input_path, helpers)
    track_name = resolve_name(args.name, input_path)
    origin_lat, origin_lon, origin_alt = resolve_rtk_origin(args, helpers, input_path)
    result = None
    if args.color_by_status:
        try:
            status_segments = helpers.load_track_status_segments_for_kml(
                input_path,
                input_format=args.input_format,
                origin_lat=origin_lat,
                origin_lon=origin_lon,
                origin_alt=origin_alt,
                status_filter=args.status_filter,
                break_gap_sec=args.break_gap_sec,
                break_distance_m=args.break_distance_m,
            )
            result = helpers.write_kml_status_segments(
                output_path,
                status_segments,
                name=track_name,
                altitude_mode=args.altitude_mode,
                stride=args.stride,
            )
        except ValueError as exc:
            print(f"[warning] {exc}; fallback to single-color KML export.")

    if result is None:
        segments = helpers.load_track_segments_for_kml(
            input_path,
            input_format=args.input_format,
            origin_lat=origin_lat,
            origin_lon=origin_lon,
            origin_alt=origin_alt,
            status_filter=args.status_filter,
            break_gap_sec=args.break_gap_sec,
            break_distance_m=args.break_distance_m,
        )
        result = helpers.write_kml_segments(
            output_path,
            segments,
            name=track_name,
            altitude_mode=args.altitude_mode,
            stride=args.stride,
        )
    print(result.resolve())
