#!/usr/bin/env python3
"""检验三车逐圈上半环是否持续处于同一侧向位置。

本脚本只读当前工作区中的正式 signed 逐历元结果、正式电子地图顶点和
电子地图候选线；所有新表、图和说明写入新的日期化目录，不覆盖原报告、
原始 RINEX、正式地图或既有分析输出。

主要口径：

* 用正式中心线的 ``official_station_m``（S_match）和 UTM 轨迹坐标；
* 先按时间排序，再用闭环最短有向差展开 S_match；圈次边界是从观测起点
  行进一个闭环长度的连续里程位置，0/L 穿越点另行记录；
* 上半环由正式 UTM 中心线 Northing 极值中点的两次交点确定；
* 50 m 分箱只作为连续性辅助剖面，不把分箱当成独立检验样本；
* 多地图匹配在当前目录全部 12 条候选折线中逐点重算，``主环线``只指
  当前正式中心线的两个组成文件，不等同于物理线路身份。
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Iterable, Mapping, Sequence

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import load_electronic_map, match_trajectory_to_map
from rtk_project.utm_map_matching import build_fixed_utm_track


VEHICLES = ("主站", "从站1", "从站2")
SIGNED_DIR = ROOT / "outputs/环形道/revised_analysis/signed_cross_track"
DIRECTION_DIR = ROOT / "outputs/环形道/revised_analysis/run_direction_heavy_load_validation"
MAP_DIR = ROOT / "data/环形道/环形道电子地图"
OUT_DIR = ROOT / "outputs/环形道/revised_analysis/continuous_upper_half_line_validation_20260827"

MAIN_MAP_FILES = (
    "1zT3合并总(无属性版)_pos_Pieces.txt",
    "new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt",
)
CANDIDATE_REGIONS = {
    "C05": (4550.0, 5400.0),
    "C06": (5850.0, 5950.0),
}
BIN_WIDTH_M = 50.0
COMPLETE_COVERAGE_THRESHOLD = 0.95
TIME_GAP_THRESHOLD_S = 2.0
MAP_RUN_GAP_THRESHOLD_S = 3.0
CSV_ENCODING = "utf-8-sig"

VEHICLE_COLORS = {"主站": "#1F77B4", "从站1": "#D17A22", "从站2": "#2A9D8F"}
PASS_STYLES = {1: "-", 2: "--", 3: ":", 4: "-."}
REGION_COLORS = {"C05": "#D99A2B", "C06": "#B94E59"}
INK = "#263238"
GRID = "#D9DEE5"


def choose_font() -> str:
    """选择当前环境中可用的中文字体；没有中文字体时仍输出图件。"""

    from matplotlib import font_manager

    available = {font.name for font in font_manager.fontManager.ttflist}
    for name in (
        "PingFang SC",
        "Hiragino Sans GB",
        "Microsoft YaHei",
        "Noto Sans CJK SC",
        "SimHei",
        "Arial Unicode MS",
    ):
        if name in available:
            plt.rcParams.update({"font.family": name, "axes.unicode_minus": False})
            return name
    plt.rcParams.update({"font.family": "DejaVu Sans", "axes.unicode_minus": False})
    return "DejaVu Sans"


def finite(values: Iterable[object]) -> np.ndarray:
    """把输入转为有限浮点向量。"""

    arr = pd.to_numeric(pd.Series(values), errors="coerce").to_numpy(dtype=float)
    return arr[np.isfinite(arr)]


def mad(values: np.ndarray) -> float:
    """计算关于样本中位数的 median absolute deviation。"""

    if len(values) == 0:
        return float("nan")
    median = float(np.median(values))
    return float(np.median(np.abs(values - median)))


def robust_stats(values: Iterable[object], prefix: str = "") -> dict[str, float | int]:
    """返回中位数、MAD/IQR、符号比例和主要分位数。"""

    x = finite(values)
    p = f"{prefix}" if prefix else ""
    if len(x) == 0:
        return {
            f"{p}n": 0,
            f"{p}mean_m": np.nan,
            f"{p}median_m": np.nan,
            f"{p}mad_m": np.nan,
            f"{p}iqr_m": np.nan,
            f"{p}positive_ratio": np.nan,
            f"{p}negative_ratio": np.nan,
            f"{p}zero_ratio": np.nan,
            f"{p}min_m": np.nan,
            f"{p}p05_m": np.nan,
            f"{p}p25_m": np.nan,
            f"{p}p50_m": np.nan,
            f"{p}p75_m": np.nan,
            f"{p}p95_m": np.nan,
            f"{p}max_m": np.nan,
            f"{p}abs_median_m": np.nan,
            f"{p}abs_p95_m": np.nan,
        }
    return {
        f"{p}n": int(len(x)),
        f"{p}mean_m": float(np.mean(x)),
        f"{p}median_m": float(np.median(x)),
        f"{p}mad_m": mad(x),
        f"{p}iqr_m": float(np.quantile(x, 0.75) - np.quantile(x, 0.25)),
        f"{p}positive_ratio": float(np.mean(x > 0.0)),
        f"{p}negative_ratio": float(np.mean(x < 0.0)),
        f"{p}zero_ratio": float(np.mean(x == 0.0)),
        f"{p}min_m": float(np.min(x)),
        f"{p}p05_m": float(np.quantile(x, 0.05)),
        f"{p}p25_m": float(np.quantile(x, 0.25)),
        f"{p}p50_m": float(np.quantile(x, 0.50)),
        f"{p}p75_m": float(np.quantile(x, 0.75)),
        f"{p}p95_m": float(np.quantile(x, 0.95)),
        f"{p}max_m": float(np.max(x)),
        f"{p}abs_median_m": float(np.median(np.abs(x))),
        f"{p}abs_p95_m": float(np.quantile(np.abs(x), 0.95)),
    }


def wrap_delta(previous: np.ndarray, current: np.ndarray, loop_length_m: float) -> np.ndarray:
    """计算闭环上从 previous 到 current 的最短有向里程差。"""

    return (current - previous + loop_length_m / 2.0) % loop_length_m - loop_length_m / 2.0


def circular_area(easting: np.ndarray, northing: np.ndarray) -> float:
    """按 UTM E/N 顶点顺序计算闭环有向面积。"""

    return 0.5 * float(np.sum(easting[:-1] * northing[1:] - easting[1:] * northing[:-1]))


def interpolate_track_xy(track, station_m: float) -> tuple[float, float]:
    """在线性正式里程上插值正式中心线 UTM 坐标。"""

    s = float(station_m)
    east = float(np.interp(s, track.station_m, track.easting_m))
    north = float(np.interp(s, track.station_m, track.northing_m))
    return east, north


def segment_tangent(track, station_m: float) -> tuple[float, float]:
    """返回给定 S_match 位置的中心线单位切向量。"""

    s = float(np.clip(station_m, 0.0, track.loop_length_m))
    index = int(np.searchsorted(track.station_m, s, side="right") - 1)
    index = max(0, min(index, len(track.station_m) - 2))
    dx = float(track.easting_m[index + 1] - track.easting_m[index])
    dy = float(track.northing_m[index + 1] - track.northing_m[index])
    norm = math.hypot(dx, dy)
    return dx / norm, dy / norm


def find_upper_half(track) -> dict[str, float | int | str]:
    """由正式 UTM 中心线 Northing 中点的连续交点确定上半环。"""

    northing = np.asarray(track.northing_m, dtype=float)
    station = np.asarray(track.station_m, dtype=float)
    midline = (float(np.min(northing)) + float(np.max(northing))) / 2.0
    crossings: list[dict[str, float | str]] = []
    for index in range(len(station) - 1):
        n0 = float(northing[index])
        n1 = float(northing[index + 1])
        if not ((n0 < midline <= n1) or (n0 >= midline > n1)):
            continue
        fraction = (midline - n0) / (n1 - n0)
        s = float(station[index] + fraction * (station[index + 1] - station[index]))
        crossings.append({
            "station_m": s,
            "kind": "entry" if n0 < midline <= n1 else "exit",
            "segment_index": index,
        })
    entries = [row for row in crossings if row["kind"] == "entry"]
    exits = [row for row in crossings if row["kind"] == "exit"]
    if len(entries) != 1 or len(exits) != 1 or float(entries[0]["station_m"]) >= float(exits[0]["station_m"]):
        raise ValueError(f"无法从正式中心线得到唯一非跨 0/L 上半环：{crossings}")
    start = float(entries[0]["station_m"])
    end = float(exits[0]["station_m"])
    return {
        "northing_midline_m": midline,
        "upper_start_m": start,
        "upper_end_m": end,
        "upper_length_m": end - start,
        "lower_length_m": track.loop_length_m - (end - start),
        "crossing_count": len(crossings),
        "entry_segment_index": int(entries[0]["segment_index"]),
        "exit_segment_index": int(exits[0]["segment_index"]),
        "upper_definition": "Northing >= (Northing_min + Northing_max)/2",
    }


def load_formal_track():
    """读取当前电子地图目录并拼接两条正式中心线文件。"""

    pieces = load_electronic_map(MAP_DIR)
    track = build_fixed_utm_track(pieces, MAIN_MAP_FILES, epsg=32650)
    area = circular_area(track.easting_m, track.northing_m)
    orientation = "顺时针" if area < 0.0 else "逆时针"
    upper = find_upper_half(track)
    upper.update({
        "loop_length_m": float(track.loop_length_m),
        "vertex_count": int(len(track.station_m)),
        "segment_count": int(len(track.station_m) - 1),
        "signed_area_m2": area,
        "orientation": orientation,
        "inside_side_for_s_increasing": "右侧" if orientation == "顺时针" else "左侧",
        "inside_signed_sign": -1 if orientation == "顺时针" else 1,
        "positive_side_geometry": "外侧" if orientation == "顺时针" else "内侧",
        "negative_side_geometry": "内侧" if orientation == "顺时针" else "外侧",
        "closure_distance_m": float(np.hypot(track.easting_m[-1] - track.easting_m[0], track.northing_m[-1] - track.northing_m[0])),
        "epsg": 32650,
        "main_map_files": "; ".join(MAIN_MAP_FILES),
        "map_piece_count_all_candidates": int(len(pieces)),
        "map_vertex_count_all_candidates": int(sum(len(piece.lon) for piece in pieces)),
    })
    return pieces, track, upper


def load_direction_audit() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """读取用户点名的方向核查文件，返回四张表。"""

    run_summary = pd.read_csv(DIRECTION_DIR / "vehicle_run_direction_summary.csv", encoding=CSV_ENCODING)
    s_epoch = pd.read_csv(DIRECTION_DIR / "vehicle_S_match_direction_epochwise.csv", encoding=CSV_ENCODING)
    utm_epoch = pd.read_csv(DIRECTION_DIR / "vehicle_utm_velocity_direction_epochwise.csv", encoding=CSV_ENCODING)
    map_summary = pd.read_csv(DIRECTION_DIR / "official_map_direction_summary.csv", encoding=CSV_ENCODING)
    return run_summary, s_epoch, utm_epoch, map_summary


def enrich_vehicle_frame(path: Path, loop_length_m: float, upper: Mapping[str, float]) -> pd.DataFrame:
    """读取一辆车 signed 逐历元结果，排序、解包并划分观测圈次。"""

    df = pd.read_csv(path, encoding=CSV_ENCODING)
    required = {
        "time_gp_s",
        "vehicle",
        "lon",
        "lat",
        "utm_e_m",
        "utm_n_m",
        "map_piece",
        "official_station_m",
        "distance_m",
        "signed_cross_track_m",
    }
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"{path} 缺少 signed 必需字段：{sorted(missing)}")
    result = df.copy()
    result["time"] = pd.to_datetime(result["time_gp_s"], errors="raise")
    if result["time"].duplicated().any():
        raise ValueError(f"{path} 存在重复时间戳，不能安全划分圈次")
    result = result.sort_values("time", kind="stable").reset_index(drop=True)
    if result["vehicle"].nunique() != 1:
        raise ValueError(f"{path} 包含多个 vehicle 值")
    station = pd.to_numeric(result["official_station_m"], errors="coerce").to_numpy(dtype=float)
    if not np.isfinite(station).all() or np.any((station < 0.0) | (station > loop_length_m + 1e-6)):
        raise ValueError(f"{path} 的 official_station_m 超出 [0,L]")
    signed = pd.to_numeric(result["signed_cross_track_m"], errors="coerce").to_numpy(dtype=float)
    east = pd.to_numeric(result["utm_e_m"], errors="coerce").to_numpy(dtype=float)
    north = pd.to_numeric(result["utm_n_m"], errors="coerce").to_numpy(dtype=float)
    if not (np.isfinite(signed).all() and np.isfinite(east).all() and np.isfinite(north).all()):
        raise ValueError(f"{path} 存在无法用于本分析的 signed/UTM 缺失值")
    raw_delta = np.diff(station)
    wrapped_delta = wrap_delta(station[:-1], station[1:], loop_length_m)
    unwrapped = np.r_[station[0], station[0] + np.cumsum(wrapped_delta)]
    result["s_unwrapped_m"] = unwrapped
    result["raw_delta_S_match_m"] = np.r_[np.nan, raw_delta]
    result["wrapped_delta_S_match_m"] = np.r_[np.nan, wrapped_delta]
    result["zero_L_crossing"] = np.r_[False, raw_delta < -loop_length_m / 2.0]
    result["pass_id"] = np.floor((unwrapped - unwrapped[0]) / loop_length_m + 1e-9).astype(int) + 1
    if np.any(np.diff(result["pass_id"].to_numpy(dtype=int)) < 0):
        raise ValueError(f"{path} 展开后的圈次编号出现倒退，需人工核查")
    upper_start = float(upper["upper_start_m"])
    upper_end = float(upper["upper_end_m"])
    result["analysis_region"] = np.where(
        result["official_station_m"].between(upper_start, upper_end, inclusive="both"),
        "上半环",
        "下半环",
    )
    result["candidate_region"] = ""
    for region, (start, end) in CANDIDATE_REGIONS.items():
        mask = result["official_station_m"].between(start, end, inclusive="both")
        result.loc[mask, "candidate_region"] = region
    return result


def ranges_from_mask(frame: pd.DataFrame, mask: np.ndarray, value_column: str = "official_station_m") -> list[tuple[float, float]]:
    """把一组空间点按时间连续性转成带起止里程的连续观测范围。"""

    selected = frame.loc[mask].sort_values("time", kind="stable")
    if selected.empty:
        return []
    values = selected[value_column].to_numpy(dtype=float)
    times = selected["time"].to_numpy(dtype="datetime64[ns]")
    pieces: list[tuple[float, float]] = []
    start = 0
    for index in range(1, len(selected)):
        gap_s = float((times[index] - times[index - 1]) / np.timedelta64(1, "s"))
        if gap_s > MAP_RUN_GAP_THRESHOLD_S:
            pieces.append((float(np.min(values[start:index])), float(np.max(values[start:index]))))
            start = index
    pieces.append((float(np.min(values[start:])), float(np.max(values[start:]))))
    return pieces


def format_ranges(ranges: Sequence[tuple[float, float]]) -> str:
    """格式化里程范围，空集合返回“无”。"""

    if not ranges:
        return "无"
    return "; ".join(f"{start:.1f}–{end:.1f} m" for start, end in ranges)


def annotate_with_all_map_matches(frames: Mapping[str, pd.DataFrame], pieces) -> dict[str, pd.DataFrame]:
    """在当前电子地图目录全部候选线中重算逐点最近线标签。"""

    enriched: dict[str, pd.DataFrame] = {}
    for vehicle, frame in frames.items():
        trajectory = frame.set_index("time")[["lon", "lat", "h", "Q", "ns"]]
        matched = match_trajectory_to_map(trajectory, pieces).reset_index()
        if matched["time"].duplicated().any():
            raise ValueError(f"{vehicle} 全部电子地图匹配输出出现重复时间")
        matched = matched.rename(columns={"map_piece": "all_map_piece", "distance_m": "all_map_distance_m"})
        keep = ["time", "all_map_piece", "all_map_distance_m"]
        result = frame.merge(matched[keep], on="time", how="left", validate="one_to_one")
        if result["all_map_piece"].isna().any():
            raise ValueError(f"{vehicle} 有 signed 历元未能关联全部电子地图匹配结果")
        result["all_map_is_main"] = result["all_map_piece"].isin(MAIN_MAP_FILES)
        enriched[vehicle] = result
    return enriched


def region_mask(frame: pd.DataFrame, region: str, upper: Mapping[str, float]) -> np.ndarray:
    """返回上半环/下半环/全环/候选段掩码。"""

    s = frame["official_station_m"].to_numpy(dtype=float)
    if region in ("全环", "全圈"):
        return np.ones(len(frame), dtype=bool)
    if region == "上半环":
        return (s >= float(upper["upper_start_m"])) & (s <= float(upper["upper_end_m"]))
    if region == "下半环":
        return (s < float(upper["upper_start_m"])) | (s > float(upper["upper_end_m"]))
    start, end = CANDIDATE_REGIONS[region]
    return (s >= start) & (s <= end)


def find_upper_cycle_for_pass(group: pd.DataFrame, upper: Mapping[str, float], loop_length_m: float) -> int | None:
    """寻找该观测圈对应的展开上半环整数圈号。"""

    u0 = float(group["s_unwrapped_m"].min())
    u1 = float(group["s_unwrapped_m"].max())
    start = float(upper["upper_start_m"])
    end = float(upper["upper_end_m"])
    candidates = range(int(math.floor((u0 - end) / loop_length_m)) - 1, int(math.ceil((u1 - start) / loop_length_m)) + 2)
    overlaps: list[tuple[float, int]] = []
    for cycle in candidates:
        left = start + cycle * loop_length_m
        right = end + cycle * loop_length_m
        overlap = max(0.0, min(u1, right) - max(u0, left))
        if overlap > 0.0:
            overlaps.append((overlap, cycle))
    if not overlaps:
        return None
    return max(overlaps)[1]


def interpolate_pass_profile(group: pd.DataFrame, upper: Mapping[str, float], loop_length_m: float, centers: np.ndarray) -> pd.DataFrame:
    """在同一展开 S_match 位置插值每圈 signed 和 UTM 轨迹。"""

    cycle = find_upper_cycle_for_pass(group, upper, loop_length_m)
    if cycle is None:
        return pd.DataFrame(columns=["center_m", "signed_m", "utm_e_m", "utm_n_m"])
    target = centers + cycle * loop_length_m
    ordered = group.sort_values("s_unwrapped_m", kind="stable")
    x = ordered["s_unwrapped_m"].to_numpy(dtype=float)
    keep = np.r_[True, np.diff(x) > 0.0]
    x = x[keep]
    if len(x) < 2:
        return pd.DataFrame(columns=["center_m", "signed_m", "utm_e_m", "utm_n_m"])
    rows = {
        "center_m": centers,
        "signed_m": np.interp(target, x, ordered.loc[keep, "signed_cross_track_m"].to_numpy(dtype=float), left=np.nan, right=np.nan),
        "utm_e_m": np.interp(target, x, ordered.loc[keep, "utm_e_m"].to_numpy(dtype=float), left=np.nan, right=np.nan),
        "utm_n_m": np.interp(target, x, ordered.loc[keep, "utm_n_m"].to_numpy(dtype=float), left=np.nan, right=np.nan),
    }
    result = pd.DataFrame(rows)
    result.loc[(target < x.min()) | (target > x.max()), ["signed_m", "utm_e_m", "utm_n_m"]] = np.nan
    return result


def make_upper_bins(group: pd.DataFrame, upper: Mapping[str, float], major_bias_level_m: float) -> pd.DataFrame:
    """构造 50 m 上半环辅助分箱及逐箱稳健统计。"""

    start = float(upper["upper_start_m"])
    end = float(upper["upper_end_m"])
    edges = np.arange(math.floor(start / BIN_WIDTH_M) * BIN_WIDTH_M, math.ceil(end / BIN_WIDTH_M) * BIN_WIDTH_M + 1e-9, BIN_WIDTH_M)
    rows: list[dict[str, object]] = []
    for index in range(len(edges) - 1):
        raw_left = float(edges[index])
        raw_right = float(edges[index + 1])
        left = max(raw_left, start)
        right = min(raw_right, end)
        if right <= left:
            continue
        final_bin = index == len(edges) - 2
        mask = (group["official_station_m"] >= left) & (
            group["official_station_m"] <= right if final_bin else group["official_station_m"] < right
        )
        values = group.loc[mask, "signed_cross_track_m"].to_numpy(dtype=float)
        stats = robust_stats(values)
        median = float(stats["median_m"]) if int(stats["n"]) else np.nan
        rows.append({
            "mileage_bin_start_m": left,
            "mileage_bin_end_m": right,
            "mileage_bin_center_m": (left + right) / 2.0,
            "bin_width_m": right - left,
            "n": int(stats["n"]),
            "signed_median_m": median,
            "signed_mean_m": stats["mean_m"],
            "signed_mad_m": stats["mad_m"],
            "signed_iqr_m": stats["iqr_m"],
            "signed_p25_m": stats["p25_m"],
            "signed_p75_m": stats["p75_m"],
            "positive_ratio": stats["positive_ratio"],
            "negative_ratio": stats["negative_ratio"],
            "zero_ratio": stats["zero_ratio"],
            "dominant_sign": int(np.sign(median)) if np.isfinite(median) and median != 0.0 else np.nan,
            "absolute_median_m": abs(median) if np.isfinite(median) else np.nan,
            "above_major_bias_level": bool(np.isfinite(median) and abs(median) >= major_bias_level_m),
        })
    return pd.DataFrame(rows)


def bool_runs(bins: pd.DataFrame, column: str) -> list[tuple[float, float, float]]:
    """返回分箱中 True 连续段的起点、终点和长度。"""

    if bins.empty:
        return []
    flag = bins[column].fillna(False).to_numpy(dtype=bool)
    rows: list[tuple[float, float, float]] = []
    index = 0
    while index < len(flag):
        if not flag[index]:
            index += 1
            continue
        end_index = index
        while end_index + 1 < len(flag) and flag[end_index + 1]:
            end_index += 1
        left = float(bins.iloc[index]["mileage_bin_start_m"])
        right = float(bins.iloc[end_index]["mileage_bin_end_m"])
        rows.append((left, right, right - left))
        index = end_index + 1
    return rows


def range_text(ranges: Sequence[tuple[float, float, float]]) -> str:
    """格式化连续分箱范围。"""

    if not ranges:
        return "无"
    return "; ".join(f"{left:.1f}–{right:.1f} m" for left, right, _ in ranges)


def profile_continuity_summary(vehicle: str, pass_id: int, group: pd.DataFrame, bins: pd.DataFrame, upper: Mapping[str, float], major_bias_level_m: float) -> dict[str, object]:
    """汇总同号连续性和达到主要偏置水平的连续性。"""

    upper_length = float(upper["upper_length_m"])
    upper_values = group.loc[region_mask(group, "上半环", upper), "signed_cross_track_m"].to_numpy(dtype=float)
    overall_median = float(np.median(upper_values)) if len(upper_values) else np.nan
    overall_sign = int(np.sign(overall_median)) if np.isfinite(overall_median) and overall_median != 0.0 else 0
    bins = bins.copy()
    bins["occupied"] = bins["n"].astype(int) > 0
    bins["same_sign_as_upper_median"] = bins["occupied"] & bins["dominant_sign"].eq(overall_sign) & bins["dominant_sign"].ne(0)
    same_runs = bool_runs(bins, "same_sign_as_upper_median")
    major_runs = bool_runs(bins, "above_major_bias_level")
    occupied_width = float(bins.loc[bins["occupied"], "bin_width_m"].sum())
    same_width = float(bins.loc[bins["same_sign_as_upper_median"], "bin_width_m"].sum())
    major_width = float(bins.loc[bins["above_major_bias_level"], "bin_width_m"].sum())
    occupied_signs = bins.loc[bins["occupied"], "dominant_sign"].to_numpy(dtype=float)
    sign_flips = int(np.sum((occupied_signs[1:] != occupied_signs[:-1]) & (occupied_signs[1:] != 0.0) & (occupied_signs[:-1] != 0.0))) if len(occupied_signs) > 1 else 0
    longest_same = max(same_runs, key=lambda row: row[2]) if same_runs else (np.nan, np.nan, 0.0)
    longest_major = max(major_runs, key=lambda row: row[2]) if major_runs else (np.nan, np.nan, 0.0)
    return {
        "vehicle": vehicle,
        "pass_id": pass_id,
        "upper_length_m": upper_length,
        "upper_median_sign": overall_sign,
        "upper_median_m": overall_median,
        "major_bias_level_m": major_bias_level_m,
        "occupied_50m_bin_count": int(bins["occupied"].sum()),
        "upper_bin_occupancy_ratio": occupied_width / upper_length,
        "same_sign_coverage_m": same_width,
        "same_sign_coverage_ratio": same_width / upper_length,
        "same_sign_longest_run_m": longest_same[2],
        "same_sign_longest_run_ratio": longest_same[2] / upper_length,
        "same_sign_longest_start_m": longest_same[0],
        "same_sign_longest_end_m": longest_same[1],
        "same_sign_run_count": int(len(same_runs)),
        "sign_flip_count_between_occupied_bins": sign_flips,
        "positive_bin_coverage_ratio": float(bins.loc[bins["dominant_sign"].eq(1), "bin_width_m"].sum() / upper_length),
        "negative_bin_coverage_ratio": float(bins.loc[bins["dominant_sign"].eq(-1), "bin_width_m"].sum() / upper_length),
        "major_bias_coverage_m": major_width,
        "major_bias_coverage_ratio": major_width / upper_length,
        "major_bias_run_count": int(len(major_runs)),
        "major_bias_ranges": range_text(major_runs),
        "major_bias_longest_run_m": longest_major[2],
        "major_bias_longest_run_ratio": longest_major[2] / upper_length,
        "major_bias_longest_start_m": longest_major[0],
        "major_bias_longest_end_m": longest_major[1],
        "first_major_bias_start_m": major_runs[0][0] if major_runs else np.nan,
        "last_major_bias_end_m": major_runs[-1][1] if major_runs else np.nan,
        "first_same_sign_start_m": same_runs[0][0] if same_runs else np.nan,
        "last_same_sign_end_m": same_runs[-1][1] if same_runs else np.nan,
    }


def map_run_ranges(group: pd.DataFrame, only_upper: bool, upper: Mapping[str, float]) -> pd.DataFrame:
    """把非主线最近匹配的时间段转为空间范围明细。"""

    frame = group.copy()
    if only_upper:
        frame = frame.loc[region_mask(frame, "上半环", upper)].copy()
    frame = frame.loc[~frame["all_map_is_main"]].sort_values("time", kind="stable")
    if frame.empty:
        return pd.DataFrame(columns=["vehicle", "pass_id", "scope", "map_piece", "time_start", "time_end", "n", "station_min_m", "station_max_m"])
    rows: list[dict[str, object]] = []
    for piece, piece_frame in frame.groupby("all_map_piece", sort=True):
        piece_frame = piece_frame.sort_values("time", kind="stable")
        start = 0
        times = piece_frame["time"].to_numpy(dtype="datetime64[ns]")
        for index in range(1, len(piece_frame) + 1):
            split = index == len(piece_frame) or float((times[index] - times[index - 1]) / np.timedelta64(1, "s")) > MAP_RUN_GAP_THRESHOLD_S
            if not split:
                continue
            segment = piece_frame.iloc[start:index]
            rows.append({
                "vehicle": str(segment["vehicle"].iloc[0]),
                "pass_id": int(segment["pass_id"].iloc[0]),
                "scope": "上半环" if only_upper else "全圈",
                "map_piece": str(piece),
                "time_start": str(segment["time"].iloc[0]),
                "time_end": str(segment["time"].iloc[-1]),
                "n": int(len(segment)),
                "station_min_m": float(segment["official_station_m"].min()),
                "station_max_m": float(segment["official_station_m"].max()),
            })
            start = index
    return pd.DataFrame(rows)


def map_match_summaries(frames: Mapping[str, pd.DataFrame], upper: Mapping[str, float]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """输出逐圈/逐区域主线比例和非主线空间范围。"""

    rows: list[dict[str, object]] = []
    range_frames: list[pd.DataFrame] = []
    scopes = ("全圈", "上半环", "下半环")
    for vehicle, frame in frames.items():
        for pass_id, group in frame.groupby("pass_id", sort=True):
            for scope in scopes:
                mask = region_mask(group, scope, upper)
                selected = group.loc[mask]
                n = int(len(selected))
                main = selected["all_map_is_main"].to_numpy(dtype=bool) if n else np.array([], dtype=bool)
                rows.append({
                    "vehicle": vehicle,
                    "pass_id": int(pass_id),
                    "scope": scope,
                    "n": n,
                    "main_line_n": int(main.sum()),
                    "non_main_n": int((~main).sum()),
                    "main_line_match_ratio": float(main.mean()) if n else np.nan,
                    "non_main_match_ratio": float((~main).mean()) if n else np.nan,
                    "non_main_piece_count": int(selected.loc[~selected["all_map_is_main"], "all_map_piece"].nunique()) if n else 0,
                    "non_main_pieces": "; ".join(sorted(selected.loc[~selected["all_map_is_main"], "all_map_piece"].dropna().unique())) if n else "无",
                    "all_map_distance_median": float(selected["all_map_distance_m"].median()) if n else np.nan,
                    "non_main_distance_median_m": float(selected.loc[~selected["all_map_is_main"], "all_map_distance_m"].median()) if ((~selected["all_map_is_main"]).any()) else np.nan,
                })
            ranges = map_run_ranges(group, False, upper)
            if not ranges.empty:
                range_frames.append(ranges)
            upper_ranges = map_run_ranges(group, True, upper)
            if not upper_ranges.empty:
                range_frames.append(upper_ranges)
    ranges = pd.concat(range_frames, ignore_index=True) if range_frames else pd.DataFrame()
    return pd.DataFrame(rows), ranges


def summarize_laps(frames: Mapping[str, pd.DataFrame], upper: Mapping[str, float], continuity: pd.DataFrame, map_summary: pd.DataFrame, map_ranges: pd.DataFrame) -> pd.DataFrame:
    """按车辆和观测圈输出完整的上半环统计主表。"""

    rows: list[dict[str, object]] = []
    for vehicle, frame in frames.items():
        for pass_id, group in frame.groupby("pass_id", sort=True):
            group = group.sort_values("time", kind="stable")
            s_progress = group["s_unwrapped_m"].to_numpy(dtype=float)
            progress = float(s_progress[-1] - s_progress[0])
            dt = group["time"].diff().dt.total_seconds().dropna().to_numpy(dtype=float)
            up_mask = region_mask(group, "上半环", upper)
            up = group.loc[up_mask]
            up_stats = robust_stats(up["signed_cross_track_m"], prefix="upper_")
            overall_stats = robust_stats(group["signed_cross_track_m"], prefix="whole_pass_")
            cont = continuity.loc[(continuity["vehicle"] == vehicle) & (continuity["pass_id"] == int(pass_id))].iloc[0].to_dict()
            mm = map_summary.loc[(map_summary["vehicle"] == vehicle) & (map_summary["pass_id"] == int(pass_id))]
            full_mm = mm.loc[mm["scope"] == "全圈"].iloc[0]
            upper_mm = mm.loc[mm["scope"] == "上半环"].iloc[0]
            ranges = map_ranges.loc[(map_ranges["vehicle"] == vehicle) & (map_ranges["pass_id"] == int(pass_id)) & (map_ranges["scope"] == "上半环")]
            nonmain_text = "无" if ranges.empty else "; ".join(
                f"{row.map_piece}: {row.station_min_m:.1f}–{row.station_max_m:.1f} m (n={int(row.n)})"
                for row in ranges.itertuples(index=False)
            )
            c05 = group.loc[region_mask(group, "C05", upper), "signed_cross_track_m"]
            c06 = group.loc[region_mask(group, "C06", upper), "signed_cross_track_m"]
            row: dict[str, object] = {
                "vehicle": vehicle,
                "pass_id": int(pass_id),
                "pass_type": "近完整圈" if progress / float(upper["loop_length_m"]) >= COMPLETE_COVERAGE_THRESHOLD else "部分圈",
                "complete_classification_threshold": COMPLETE_COVERAGE_THRESHOLD,
                "time_start": str(group["time"].iloc[0]),
                "time_end": str(group["time"].iloc[-1]),
                "time_span_s": float((group["time"].iloc[-1] - group["time"].iloc[0]).total_seconds()),
                "time_gap_gt_2s_count": int(np.sum(dt > TIME_GAP_THRESHOLD_S)),
                "max_time_gap_s": float(np.max(dt)) if len(dt) else np.nan,
                "n_total": int(len(group)),
                "s_first_m": float(group["official_station_m"].iloc[0]),
                "s_last_m": float(group["official_station_m"].iloc[-1]),
                "s_unwrapped_first_m": float(s_progress[0]),
                "s_unwrapped_last_m": float(s_progress[-1]),
                "progress_span_m": progress,
                "progress_coverage_ratio": progress / float(upper["loop_length_m"]),
                "zero_L_crossing_count": int(group["zero_L_crossing"].sum()),
                "upper_spatial_start_m": float(up["official_station_m"].min()) if len(up) else np.nan,
                "upper_spatial_end_m": float(up["official_station_m"].max()) if len(up) else np.nan,
                "upper_sample_fraction_of_pass": float(len(up) / len(group)) if len(group) else np.nan,
                "upper_bin_occupancy_ratio": cont["upper_bin_occupancy_ratio"],
                "upper_same_sign_coverage_ratio": cont["same_sign_coverage_ratio"],
                "upper_same_sign_longest_run_m": cont["same_sign_longest_run_m"],
                "upper_major_bias_level_m": cont["major_bias_level_m"],
                "upper_major_bias_coverage_ratio": cont["major_bias_coverage_ratio"],
                "upper_major_bias_longest_run_m": cont["major_bias_longest_run_m"],
                "upper_main_line_match_ratio": float(upper_mm["main_line_match_ratio"]),
                "upper_non_main_match_ratio": float(upper_mm["non_main_match_ratio"]),
                "whole_pass_main_line_match_ratio": float(full_mm["main_line_match_ratio"]),
                "whole_pass_non_main_match_ratio": float(full_mm["non_main_match_ratio"]),
                "upper_non_main_spatial_ranges": nonmain_text,
                "C05_n": int(len(c05)),
                "C05_signed_median_m": float(c05.median()) if len(c05) else np.nan,
                "C05_positive_ratio": float(np.mean(c05.to_numpy(dtype=float) > 0.0)) if len(c05) else np.nan,
                "C06_n": int(len(c06)),
                "C06_signed_median_m": float(c06.median()) if len(c06) else np.nan,
                "C06_positive_ratio": float(np.mean(c06.to_numpy(dtype=float) > 0.0)) if len(c06) else np.nan,
                **up_stats,
                **overall_stats,
            }
            rows.append(row)
    return pd.DataFrame(rows).sort_values(["vehicle", "pass_id"]).reset_index(drop=True)


def summarize_continuity(frames: Mapping[str, pd.DataFrame], upper: Mapping[str, float]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """生成逐圈连续性表和完整 50 m 上半环剖面表。"""

    continuity_rows: list[dict[str, object]] = []
    profile_rows: list[pd.DataFrame] = []
    for vehicle, frame in frames.items():
        all_upper = frame.loc[region_mask(frame, "上半环", upper), "signed_cross_track_m"].to_numpy(dtype=float)
        major = float(np.median(np.abs(all_upper))) if len(all_upper) else np.nan
        for pass_id, group in frame.groupby("pass_id", sort=True):
            bins = make_upper_bins(group, upper, major)
            continuity_rows.append(profile_continuity_summary(vehicle, int(pass_id), group, bins, upper, major))
            bins.insert(0, "pass_id", int(pass_id))
            bins.insert(0, "vehicle", vehicle)
            bins.insert(2, "pass_type", "近完整圈" if (group["s_unwrapped_m"].iloc[-1] - group["s_unwrapped_m"].iloc[0]) / float(upper["loop_length_m"]) >= COMPLETE_COVERAGE_THRESHOLD else "部分圈")
            profile_rows.append(bins)
    profile = pd.concat(profile_rows, ignore_index=True) if profile_rows else pd.DataFrame()
    continuity = pd.DataFrame(continuity_rows).sort_values(["vehicle", "pass_id"]).reset_index(drop=True)
    return continuity, profile


def region_summary(frames: Mapping[str, pd.DataFrame], upper: Mapping[str, float], only_complete: bool | None) -> pd.DataFrame:
    """输出上半环和下半环的逐车汇总，支持全观测或仅近完整圈。"""

    rows: list[dict[str, object]] = []
    for vehicle, frame in frames.items():
        selected_frame = frame.copy()
        if only_complete is not None:
            keep_passes = []
            for pass_id, group in frame.groupby("pass_id", sort=True):
                progress = float(group["s_unwrapped_m"].iloc[-1] - group["s_unwrapped_m"].iloc[0])
                is_complete = progress / float(upper["loop_length_m"]) >= COMPLETE_COVERAGE_THRESHOLD
                if is_complete == only_complete:
                    keep_passes.append(int(pass_id))
            selected_frame = frame.loc[frame["pass_id"].isin(keep_passes)]
        scope = "仅近完整圈" if only_complete is True else "仅部分圈" if only_complete is False else "全部观测圈"
        for region in ("上半环", "下半环"):
            mask = region_mask(selected_frame, region, upper)
            values = selected_frame.loc[mask, "signed_cross_track_m"]
            stats = robust_stats(values, prefix="")
            rows.append({
                "vehicle": vehicle,
                "scope": scope,
                "region": region,
                "physical_region_length_m": float(upper["upper_length_m"] if region == "上半环" else upper["lower_length_m"]),
                **stats,
                "dominant_sign": int(np.sign(stats["median_m"])) if np.isfinite(stats["median_m"]) and stats["median_m"] != 0.0 else 0,
            })
    return pd.DataFrame(rows)


def correlation(a: np.ndarray, b: np.ndarray, method: str = "pearson") -> float:
    """计算两条已对齐曲线的相关系数。"""

    if len(a) < 3 or len(b) < 3:
        return float("nan")
    if method == "spearman":
        a = pd.Series(a).rank(method="average").to_numpy(dtype=float)
        b = pd.Series(b).rank(method="average").to_numpy(dtype=float)
    if np.std(a) == 0.0 or np.std(b) == 0.0:
        return float("nan")
    return float(np.corrcoef(a, b)[0, 1])


def cross_lap_consistency(frames: Mapping[str, pd.DataFrame], upper: Mapping[str, float]) -> pd.DataFrame:
    """比较同一车辆不同圈在共同上半环 S_match 位置的轨迹重复性。"""

    start = float(upper["upper_start_m"])
    end = float(upper["upper_end_m"])
    raw_edges = np.arange(math.floor(start / BIN_WIDTH_M) * BIN_WIDTH_M, math.ceil(end / BIN_WIDTH_M) * BIN_WIDTH_M + 1e-9, BIN_WIDTH_M)
    centers = np.array([(max(raw_edges[i], start) + min(raw_edges[i + 1], end)) / 2.0 for i in range(len(raw_edges) - 1)], dtype=float)
    widths = np.array([min(raw_edges[i + 1], end) - max(raw_edges[i], start) for i in range(len(raw_edges) - 1)], dtype=float)
    rows: list[dict[str, object]] = []
    for vehicle, frame in frames.items():
        profiles = {
            int(pass_id): interpolate_pass_profile(group, upper, float(upper["loop_length_m"]), centers)
            for pass_id, group in frame.groupby("pass_id", sort=True)
        }
        pass_ids = sorted(profiles)
        pass_type = {}
        for pass_id, group in frame.groupby("pass_id", sort=True):
            progress = float(group["s_unwrapped_m"].iloc[-1] - group["s_unwrapped_m"].iloc[0])
            pass_type[int(pass_id)] = "近完整圈" if progress / float(upper["loop_length_m"]) >= COMPLETE_COVERAGE_THRESHOLD else "部分圈"
        for index, pass_a in enumerate(pass_ids):
            for pass_b in pass_ids[index + 1:]:
                a = profiles[pass_a]
                b = profiles[pass_b]
                merged = a.merge(b, on="center_m", suffixes=("_a", "_b"))
                valid = merged[["signed_m_a", "signed_m_b", "utm_e_m_a", "utm_e_m_b", "utm_n_m_a", "utm_n_m_b"]].notna().all(axis=1)
                merged = merged.loc[valid]
                if merged.empty:
                    continue
                signed_a = merged["signed_m_a"].to_numpy(dtype=float)
                signed_b = merged["signed_m_b"].to_numpy(dtype=float)
                diff = np.abs(signed_a - signed_b)
                sep = np.hypot(merged["utm_e_m_a"].to_numpy(dtype=float) - merged["utm_e_m_b"].to_numpy(dtype=float), merged["utm_n_m_a"].to_numpy(dtype=float) - merged["utm_n_m_b"].to_numpy(dtype=float))
                signs = (np.sign(signed_a) != 0.0) & (np.sign(signed_b) != 0.0)
                same_sign = float(np.mean(np.sign(signed_a[signs]) == np.sign(signed_b[signs]))) if signs.any() else np.nan
                common_centers = merged["center_m"].to_numpy(dtype=float)
                common_width = float(widths[np.isin(centers, common_centers)].sum())
                rows.append({
                    "vehicle": vehicle,
                    "pass_a": int(pass_a),
                    "pass_b": int(pass_b),
                    "pass_a_type": pass_type[pass_a],
                    "pass_b_type": pass_type[pass_b],
                    "both_near_complete": bool(pass_type[pass_a] == "近完整圈" and pass_type[pass_b] == "近完整圈"),
                    "common_profile_positions": int(len(merged)),
                    "common_profile_coverage_ratio": common_width / float(upper["upper_length_m"]),
                    "signed_abs_difference_median_m": float(np.median(diff)),
                    "signed_abs_difference_p95_m": float(np.quantile(diff, 0.95)),
                    "signed_median_same_sign_ratio": same_sign,
                    "signed_profile_pearson_r": correlation(signed_a, signed_b, "pearson"),
                    "signed_profile_spearman_r": correlation(signed_a, signed_b, "spearman"),
                    "utm_interpolated_separation_median": float(np.median(sep)),
                    "utm_interpolated_separation_p95": float(np.quantile(sep, 0.95)),
                })
    return pd.DataFrame(rows)


def audit_source_files(track, run_summary, s_epoch, utm_epoch, map_summary) -> tuple[pd.DataFrame, pd.DataFrame]:
    """核查用户点名文件的存在性、字段和关键表之间的一致性。"""

    targets = [
        *( (f"{vehicle}_signed_cross_track.csv", SIGNED_DIR / f"{vehicle}_signed_cross_track.csv", "正式 signed 逐历元") for vehicle in VEHICLES),
        ("vehicle_run_direction_summary.csv", DIRECTION_DIR / "vehicle_run_direction_summary.csv", "方向汇总"),
        ("vehicle_S_match_direction_epochwise.csv", DIRECTION_DIR / "vehicle_S_match_direction_epochwise.csv", "方向逐历元"),
        ("vehicle_utm_velocity_direction_epochwise.csv", DIRECTION_DIR / "vehicle_utm_velocity_direction_epochwise.csv", "UTM/偏置逐历元"),
        ("official_map_direction_summary.csv", DIRECTION_DIR / "official_map_direction_summary.csv", "地图方向汇总"),
        ("c05_c06_side_judgment.csv", DIRECTION_DIR / "c05_c06_side_judgment.csv", "C05/C06侧向"),
        ("run_direction_heavy_load_validation_notes.md", DIRECTION_DIR / "run_direction_heavy_load_validation_notes.md", "方向说明"),
    ]
    required_fields = {
        **{
            f"{vehicle}_signed_cross_track.csv": {"time_gp_s", "vehicle", "lon", "lat", "utm_e_m", "utm_n_m", "proj_utm_e_m", "proj_utm_n_m", "official_station_m", "signed_cross_track_m", "map_piece", "map_segment_index"}
            for vehicle in VEHICLES
        },
        "vehicle_run_direction_summary.csv": {"vehicle", "N_total", "method_A_direction", "method_B_direction", "direction_methods_agree"},
        "vehicle_S_match_direction_epochwise.csv": {"vehicle", "time_end", "official_station_end_m", "delta_S_match_m", "S_direction_valid", "S_direction"},
        "vehicle_utm_velocity_direction_epochwise.csv": {"time_gp_s", "vehicle", "official_station_m", "signed_cross_track_m", "utm_e_m", "utm_n_m", "map_segment_index"},
        "official_map_direction_summary.csv": {"loop_length_m", "vertex_count", "segment_count", "signed_area_m2", "orientation", "inside_side_for_s_increasing", "inside_signed_sign", "positive_side_geometry", "negative_side_geometry"},
        "c05_c06_side_judgment.csv": {"region", "mileage_start_m", "mileage_end_m", "vehicle", "signed_median_m", "positive_ratio", "positive_side_under_map_orientation"},
    }
    audit_rows: list[dict[str, object]] = []
    for name, path, kind in targets:
        exists = path.exists()
        row: dict[str, object] = {
            "item": name,
            "path": str(path),
            "exists": exists,
            "kind": kind,
            "read_for_analysis": exists,
            "rows": np.nan,
            "columns": np.nan,
            "required_fields_present": np.nan,
            "notes": "",
        }
        if not exists:
            row["read_for_analysis"] = False
            row["notes"] = "现有资料无法确认：文件不存在"
        elif path.suffix.lower() == ".md":
            row["rows"] = int(len(path.read_text(encoding="utf-8", errors="replace").splitlines()))
            row["notes"] = "仅读取说明文本；不作为数值主输入"
        else:
            df = pd.read_csv(path, encoding=CSV_ENCODING)
            fields = set(df.columns)
            expected = required_fields.get(name, set())
            row["rows"] = int(len(df))
            row["columns"] = int(len(df.columns))
            row["required_fields_present"] = bool(expected.issubset(fields))
            row["notes"] = "字段齐全" if expected.issubset(fields) else f"缺字段：{sorted(expected - fields)}"
        audit_rows.append(row)

    # 关键一致性检查：方向逐历元与 signed 重新计算的闭环增量、地图方向汇总与 UTM 重算。
    direction_check_rows: list[dict[str, object]] = []
    for vehicle in VEHICLES:
        path = SIGNED_DIR / f"{vehicle}_signed_cross_track.csv"
        signed = pd.read_csv(path, encoding=CSV_ENCODING)
        signed["time"] = pd.to_datetime(signed["time_gp_s"], errors="raise")
        signed = signed.sort_values("time", kind="stable").reset_index(drop=True)
        station = signed["official_station_m"].to_numpy(dtype=float)
        expected_delta = wrap_delta(station[:-1], station[1:], float(track.loop_length_m))
        actual = s_epoch.loc[s_epoch["vehicle"] == vehicle].sort_values("time_end", kind="stable")
        actual_delta = actual["delta_S_match_m"].to_numpy(dtype=float)
        direction_check_rows.append({
            "check": "S_match逐历元展开增量",
            "vehicle": vehicle,
            "expected_n": len(expected_delta),
            "actual_n": len(actual_delta),
            "max_abs_difference_m": float(np.max(np.abs(expected_delta - actual_delta))) if len(expected_delta) == len(actual_delta) else np.nan,
            "passed": bool(len(expected_delta) == len(actual_delta) and np.allclose(expected_delta, actual_delta, rtol=0.0, atol=1e-8)),
        })
    map_area = circular_area(track.easting_m, track.northing_m)
    source_map = map_summary.iloc[0]
    direction_check_rows.extend([
        {
            "check": "正式地图闭环长度",
            "vehicle": "全局",
            "expected_n": 1,
            "actual_n": 1,
            "max_abs_difference_m": abs(float(source_map["loop_length_m"]) - track.loop_length_m),
            "passed": bool(np.isclose(float(source_map["loop_length_m"]), track.loop_length_m, rtol=0.0, atol=1e-6)),
        },
        {
            "check": "正式地图有向面积",
            "vehicle": "全局",
            "expected_n": 1,
            "actual_n": 1,
            "max_abs_difference_m": abs(float(source_map["signed_area_m2"]) - map_area),
            "passed": bool(np.isclose(float(source_map["signed_area_m2"]), map_area, rtol=0.0, atol=1e-6)),
        },
        {
            "check": "三车方向汇总两方法一致",
            "vehicle": "三车",
            "expected_n": 3,
            "actual_n": int(run_summary["direction_methods_agree"].astype(bool).sum()),
            "max_abs_difference_m": np.nan,
            "passed": bool(run_summary["direction_methods_agree"].astype(bool).all() and (run_summary["method_A_direction"] == "沿 S_match 递增").all() and (run_summary["method_B_direction"] == "沿 S_match 递增").all()),
        },
        {
            "check": "UTM逐历元方向表行数",
            "vehicle": "三车",
            "expected_n": int(sum(len(pd.read_csv(SIGNED_DIR / f"{vehicle}_signed_cross_track.csv", encoding=CSV_ENCODING)) for vehicle in VEHICLES)),
            "actual_n": int(len(utm_epoch)),
            "max_abs_difference_m": np.nan,
            "passed": bool(len(utm_epoch) == sum(len(pd.read_csv(SIGNED_DIR / f"{vehicle}_signed_cross_track.csv", encoding=CSV_ENCODING)) for vehicle in VEHICLES)),
        },
    ])
    return pd.DataFrame(audit_rows), pd.DataFrame(direction_check_rows)


def save_input_inventory(track, pieces, upper, audit: pd.DataFrame) -> None:
    """保存正式地图与其它候选地图清单；不读取原始 RINEX 内容。"""

    rows: list[dict[str, object]] = []
    for piece in sorted(pieces, key=lambda value: value.name):
        rows.append({
            "map_piece": piece.name,
            "path": str(MAP_DIR / piece.name),
            "is_formal_main_line_piece": piece.name in MAIN_MAP_FILES,
            "vertex_count": int(len(piece.lon)),
            "has_official_station_column": bool(all(len(row) >= 5 for row in piece.columns)),
            "first_lon": float(piece.lon[0]),
            "first_lat": float(piece.lat[0]),
            "last_lon": float(piece.lon[-1]),
            "last_lat": float(piece.lat[-1]),
        })
    pd.DataFrame(rows).to_csv(OUT_DIR / "electronic_map_inventory.csv", index=False, encoding=CSV_ENCODING)
    geometry = pd.DataFrame([upper])
    geometry.to_csv(OUT_DIR / "formal_map_geometry_audit.csv", index=False, encoding=CSV_ENCODING)


def save_manifest(input_paths: Sequence[Path], output_paths: Sequence[Path], upper: Mapping[str, object]) -> None:
    """保存可复核的输入输出清单和输入哈希。"""

    sources = []
    for path in input_paths:
        if not path.exists():
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        sources.append({"path": str(path), "size_bytes": path.stat().st_size, "sha256": digest})
    manifest = {
        "analysis": "continuous_upper_half_line_validation",
        "date": "2026-08-27",
        "output_dir": str(OUT_DIR),
        "sources": sources,
        "formal_map_geometry": dict(upper),
        "main_map_files": list(MAIN_MAP_FILES),
        "candidate_regions": {key: list(value) for key, value in CANDIDATE_REGIONS.items()},
        "bin_width_m": BIN_WIDTH_M,
        "complete_classification_threshold": COMPLETE_COVERAGE_THRESHOLD,
        "time_gap_threshold_s": TIME_GAP_THRESHOLD_S,
        "map_run_gap_threshold_s": MAP_RUN_GAP_THRESHOLD_S,
        "major_bias_level_definition": "每辆车全部观测圈上半环 |signed_cross_track_m| 的中位数；仅作描述性水平，不是工程阈值",
        "raw_rinex_read": False,
        "original_report_modified": False,
        "outputs": [str(path) for path in output_paths],
    }
    (OUT_DIR / "analysis_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def plot_fig1(frames: Mapping[str, pd.DataFrame], track, upper: Mapping[str, object], path: Path) -> None:
    """图1：正式 UTM 中心线和三车逐圈轨迹叠加。"""

    fig, ax = plt.subplots(figsize=(11.5, 10.0), dpi=180)
    ax.plot(track.easting_m, track.northing_m, color="#46515B", lw=2.2, zorder=2, label="正式电子地图中心线")
    for region, (start, end) in CANDIDATE_REGIONS.items():
        station = track.station_m
        mask = (station >= start) & (station <= end)
        xs = track.easting_m[mask]
        ys = track.northing_m[mask]
        if len(xs):
            p0 = interpolate_track_xy(track, start)
            p1 = interpolate_track_xy(track, end)
            ax.plot(np.r_[p0[0], xs, p1[0]], np.r_[p0[1], ys, p1[1]], color=REGION_COLORS[region], lw=5.0, alpha=0.8, zorder=3)
            pm = interpolate_track_xy(track, (start + end) / 2.0)
            ax.text(pm[0], pm[1], region, color=REGION_COLORS[region], fontsize=10, fontweight="bold", ha="center", va="bottom", bbox={"boxstyle": "round,pad=0.15", "fc": "white", "ec": REGION_COLORS[region], "alpha": 0.86}, zorder=9)

    for vehicle, frame in frames.items():
        color = VEHICLE_COLORS[vehicle]
        for pass_id, group in frame.groupby("pass_id", sort=True):
            group = group.sort_values("time", kind="stable")
            progress = float(group["s_unwrapped_m"].iloc[-1] - group["s_unwrapped_m"].iloc[0])
            pass_type = "近完整" if progress / float(upper["loop_length_m"]) >= COMPLETE_COVERAGE_THRESHOLD else "部分"
            ax.plot(group["utm_e_m"], group["utm_n_m"], color=color, lw=1.25, alpha=0.78, ls=PASS_STYLES.get(int(pass_id), "-"), zorder=4, label=f"{vehicle} 第{int(pass_id)}圈（{pass_type}）")

    for station in np.arange(500.0, float(upper["loop_length_m"]), 700.0):
        next_station = station + 100.0
        if next_station >= float(upper["loop_length_m"]):
            next_station -= float(upper["loop_length_m"])
        p0 = interpolate_track_xy(track, station)
        p1 = interpolate_track_xy(track, next_station)
        ax.annotate("", xy=p1, xytext=p0, arrowprops={"arrowstyle": "-|>", "color": "#4C5660", "lw": 1.0, "alpha": 0.78}, zorder=6)

    p0 = interpolate_track_xy(track, float(upper["upper_start_m"]))
    p1 = interpolate_track_xy(track, float(upper["upper_end_m"]))
    ax.scatter([p0[0], p1[0]], [p0[1], p1[1]], marker="^", s=65, color="#111111", zorder=10)
    ax.text(p0[0], p0[1], f"上半环起点\nS={float(upper['upper_start_m']):.1f} m", fontsize=9, ha="right", va="bottom", bbox={"boxstyle": "round,pad=0.2", "fc": "white", "ec": "#555555", "alpha": 0.9}, zorder=10)
    ax.text(p1[0], p1[1], f"上半环终点\nS={float(upper['upper_end_m']):.1f} m", fontsize=9, ha="left", va="top", bbox={"boxstyle": "round,pad=0.2", "fc": "white", "ec": "#555555", "alpha": 0.9}, zorder=10)
    origin = interpolate_track_xy(track, 0.0)
    ax.scatter([origin[0]], [origin[1]], marker="*", s=105, color="#B22222", zorder=10)
    ax.text(origin[0], origin[1], "S_match=0/L", fontsize=9, color="#8B1A1A", ha="left", va="bottom", zorder=10)

    # 用真实的 S 递增切向量画正/负侧向，避免把正值说成屏幕左侧。
    side_station = 4800.0
    cx, cy = interpolate_track_xy(track, side_station)
    tx, ty = segment_tangent(track, side_station)
    left = (-ty, tx)
    right = (ty, -tx)
    scale = 220.0
    ax.annotate("+ signed d⊥\n递增方向左侧 = 几何外侧", xy=(cx + left[0] * scale, cy + left[1] * scale), xytext=(cx, cy), arrowprops={"arrowstyle": "-|>", "color": "#6A3D9A", "lw": 1.4}, fontsize=9, color="#6A3D9A", ha="center", va="bottom", zorder=11)
    ax.annotate("− signed d⊥\n递增方向右侧 = 几何内侧", xy=(cx + right[0] * scale, cy + right[1] * scale), xytext=(cx, cy), arrowprops={"arrowstyle": "-|>", "color": "#555555", "lw": 1.2}, fontsize=9, color="#555555", ha="center", va="top", zorder=11)

    vehicle_handles = [Line2D([], [], color=color, lw=2.2, label=vehicle) for vehicle, color in VEHICLE_COLORS.items()]
    pass_handles = [Line2D([], [], color=INK, lw=2.0, ls=PASS_STYLES[pid], label=f"第{pid}圈") for pid in (1, 2, 3)]
    ax.legend(handles=vehicle_handles + pass_handles + [Line2D([], [], color="#46515B", lw=2.2, label="正式中心线")], loc="upper left", frameon=True, framealpha=0.92, fontsize=9, ncol=2)
    ax.set_title("图1  三车各圈 GNSS 轨迹与正式 UTM 中心线叠加", fontsize=15, color=INK, pad=12)
    ax.set_xlabel("UTM Easting / m")
    ax.set_ylabel("UTM Northing / m（北向朝上）")
    ax.set_aspect("equal", adjustable="datalim")
    ax.grid(True, color=GRID, linewidth=0.6, alpha=0.7)
    ax.ticklabel_format(style="plain", axis="both", useOffset=False)
    ax.text(0.99, 0.02, f"正式 S_match 递增方向：{upper['orientation']}\n箭头：S_match 递增\n正式中心线 0/L 闭合距离：{float(upper['closure_distance_m']):.3g} m", transform=ax.transAxes, ha="right", va="bottom", fontsize=9, bbox={"boxstyle": "round,pad=0.25", "fc": "white", "ec": "#9AA4AC", "alpha": 0.9})
    fig.tight_layout()
    fig.savefig(path, dpi=240, facecolor="white", bbox_inches="tight")
    plt.close(fig)


def split_plot_segments(frame: pd.DataFrame, x_column: str, y_column: str, max_gap_m: float = 125.0) -> list[pd.DataFrame]:
    """按里程缺口切分绘图折线，避免跨越未观测区间造线。"""

    selected = frame[[x_column, y_column]].dropna().sort_values(x_column, kind="stable").reset_index(drop=True)
    if selected.empty:
        return []
    gap = selected[x_column].diff().fillna(0.0).to_numpy(dtype=float)
    segment_id = np.cumsum(gap > max_gap_m)
    return [part for _, part in selected.groupby(segment_id, sort=True)]


def plot_fig2(frames: Mapping[str, pd.DataFrame], bins: pd.DataFrame, upper: Mapping[str, object], path: Path) -> None:
    """图2：上半环 signed d_perp 随正式里程曲线。"""

    all_signed = np.concatenate([frame["signed_cross_track_m"].to_numpy(dtype=float) for frame in frames.values()])
    y_lim = max(5.0, float(math.ceil(np.max(np.abs(all_signed)) * 1.08)))
    fig, axes = plt.subplots(3, 1, figsize=(13.0, 10.0), sharex=True, sharey=True, dpi=180)
    for ax, vehicle in zip(axes, VEHICLES):
        frame = frames[vehicle]
        color = VEHICLE_COLORS[vehicle]
        ax.axvspan(float(upper["upper_start_m"]), float(upper["upper_end_m"]), color="#D7DEE5", alpha=0.65, zorder=0)
        for region, (start, end) in CANDIDATE_REGIONS.items():
            ax.axvspan(start, end, color=REGION_COLORS[region], alpha=0.16, zorder=0)
            ax.text((start + end) / 2.0, 0.98, region, transform=ax.get_xaxis_transform(), ha="center", va="top", fontsize=8.5, color=REGION_COLORS[region], fontweight="bold")
        for boundary in (float(upper["upper_start_m"]), float(upper["upper_end_m"])):
            ax.axvline(boundary, color="#58636D", lw=0.9, ls=(0, (3, 2)), zorder=1)
        ax.axhline(0.0, color=INK, lw=1.0, zorder=5)
        for pass_id, group in frame.groupby("pass_id", sort=True):
            style = PASS_STYLES.get(int(pass_id), "-")
            raw_up = group.loc[region_mask(group, "上半环", upper)].copy()
            for segment in split_plot_segments(raw_up, "official_station_m", "signed_cross_track_m", max_gap_m=125.0):
                ax.scatter(segment["official_station_m"], segment["signed_cross_track_m"], s=5, alpha=0.13, color=color, edgecolors="none", rasterized=True, zorder=2)
            prof = bins.loc[(bins["vehicle"] == vehicle) & (bins["pass_id"] == int(pass_id))].sort_values("mileage_bin_center_m")
            occupied = prof.loc[prof["n"] > 0].copy()
            # 对空箱切开，分箱中位数用折线表达连续性，避免散点化误读。
            if not occupied.empty:
                idx_gap = occupied["mileage_bin_center_m"].diff().fillna(BIN_WIDTH_M).to_numpy(dtype=float)
                seg_id = np.cumsum(idx_gap > BIN_WIDTH_M * 1.5)
                first = True
                for _, seg in occupied.groupby(seg_id, sort=True):
                    ax.fill_between(seg["mileage_bin_center_m"].to_numpy(dtype=float), seg["signed_p25_m"].to_numpy(dtype=float), seg["signed_p75_m"].to_numpy(dtype=float), color=color, alpha=0.10, linewidth=0.0, zorder=3)
                    ax.plot(seg["mileage_bin_center_m"], seg["signed_median_m"], color=color, lw=2.0, ls=style, label=f"第{int(pass_id)}圈" if first else "_nolegend_", zorder=4)
                    first = False
        ax.set_title(vehicle, loc="left", fontsize=12.5, color=INK, pad=5)
        ax.set_ylabel("signed d⊥ / m")
        ax.set_ylim(-y_lim, y_lim)
        ax.set_xlim(0.0, float(upper["loop_length_m"]))
        ax.grid(True, color=GRID, linewidth=0.6, alpha=0.7)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.legend(loc="upper right", frameon=False, ncol=3, fontsize=8.5)
        all_upper = frame.loc[region_mask(frame, "上半环", upper), "signed_cross_track_m"].to_numpy(dtype=float)
        if len(all_upper):
            major = float(np.median(np.abs(all_upper)))
            ax.text(float(upper["upper_start_m"]) + 50.0, 0.07, f"车辆上半环主要偏置水平 |d⊥|中位数={major:.2f} m", transform=ax.get_xaxis_transform(), fontsize=8.3, color="#5A6570")
    axes[-1].set_xlabel("正式累计里程 S_match / m")
    fig.suptitle("图2  上半环有符号横向偏置随正式累计里程变化", fontsize=15, color=INK, y=0.995)
    fig.text(0.5, 0.012, "浅色带：正式 UTM 几何上半环；深色线：50 m 分箱中位数；淡色带：P25–P75；点：逐历元观测（仅作轨迹云显示，不作独立样本推断）", ha="center", fontsize=9.2, color="#4D5963")
    fig.tight_layout(rect=(0.03, 0.035, 0.995, 0.975))
    fig.savefig(path, dpi=240, facecolor="white", bbox_inches="tight")
    plt.close(fig)


def plot_fig3(lap_summary: pd.DataFrame, path: Path) -> None:
    """图3：逐车逐圈上半环中位数和 P25–P75 区间。"""

    fig, ax = plt.subplots(figsize=(13.5, 6.8), dpi=180)
    positions = []
    labels = []
    x = 0
    for vehicle in VEHICLES:
        vehicle_rows = lap_summary.loc[lap_summary["vehicle"] == vehicle].sort_values("pass_id")
        for row in vehicle_rows.itertuples(index=False):
            med = float(row.upper_median_m)
            p25 = float(row.upper_p25_m)
            p75 = float(row.upper_p75_m)
            if not np.isfinite(med):
                continue
            ax.vlines(x, p25, p75, color=VEHICLE_COLORS[vehicle], lw=3.0, alpha=0.72)
            ax.scatter([x], [med], s=75, color=VEHICLE_COLORS[vehicle], marker={1: "o", 2: "s", 3: "^"}.get(int(row.pass_id), "o"), edgecolor="white", linewidth=0.7, zorder=4)
            status = "完整" if row.pass_type == "近完整圈" else "部分"
            ax.text(x, p75 + 0.04 * max(1.0, abs(ax.get_ylim()[1] - ax.get_ylim()[0])), f"N={int(row.upper_n)}\n覆盖={float(row.upper_bin_occupancy_ratio):.0%}\n{status}", ha="center", va="bottom", fontsize=8.2, color="#47515A")
            positions.append(x)
            labels.append(f"{vehicle}\n第{int(row.pass_id)}圈")
            x += 1
        x += 0.55
    ax.axhline(0.0, color=INK, lw=1.0)
    ax.set_xticks(positions)
    ax.set_xticklabels(labels, fontsize=9)
    ax.set_ylabel("上半环 signed d⊥ / m")
    ax.set_title("图3  每辆车各圈上半环偏置统计比较", fontsize=15, color=INK, pad=12)
    ax.grid(axis="y", color=GRID, linewidth=0.6, alpha=0.7)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    handles = [Line2D([], [], color=color, marker="o", lw=0, markersize=8, label=vehicle) for vehicle, color in VEHICLE_COLORS.items()]
    handles += [Line2D([], [], color=INK, marker=marker, lw=0, markersize=7, label=f"第{pid}圈") for pid, marker in ((1, "o"), (2, "s"), (3, "^"))]
    handles.append(Line2D([], [], color=INK, lw=3, label="P25–P75"))
    ax.legend(handles=handles, loc="upper left", frameon=False, ncol=3, fontsize=9)
    fig.text(0.5, 0.015, "点：中位数；竖线：P25–P75；标签给出上半环有效样本数、50 m 分箱占据率和完整/部分圈状态。", ha="center", fontsize=9.2, color="#4D5963")
    fig.tight_layout(rect=(0.02, 0.05, 0.995, 0.98))
    fig.savefig(path, dpi=240, facecolor="white", bbox_inches="tight")
    plt.close(fig)


def markdown_table(frame: pd.DataFrame) -> str:
    """生成不依赖 tabulate 的简洁 Markdown 表。"""

    if frame.empty:
        return "（无记录）"
    columns = [str(column) for column in frame.columns]

    def cell(value: object) -> str:
        if value is None or (isinstance(value, float) and np.isnan(value)) or pd.isna(value):
            return "—"
        return str(value).replace("|", "\\|").replace("\n", "<br>")

    lines = [
        "| " + " | ".join(columns) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    for row in frame.itertuples(index=False, name=None):
        lines.append("| " + " | ".join(cell(value) for value in row) + " |")
    return "\n".join(lines)


def build_notes(upper: Mapping[str, object], audit: pd.DataFrame, consistency: pd.DataFrame, lap_summary: pd.DataFrame, continuity: pd.DataFrame, regions_complete: pd.DataFrame, cross_lap: pd.DataFrame, map_summary: pd.DataFrame) -> str:
    """生成新目录中的 Markdown 分析记录，便于复核；不修改原报告。"""

    geometry = (
        f"正式闭环长度 {float(upper['loop_length_m']):.4f} m，{int(upper['vertex_count'])} 个顶点、{int(upper['segment_count'])} 条线段；"
        f"有向面积 {float(upper['signed_area_m2']):.3f} m²，S_match 递增方向为 {upper['orientation']}。"
    )
    table = markdown_table(lap_summary[[
        "vehicle", "pass_id", "pass_type", "n_total", "progress_coverage_ratio", "upper_bin_occupancy_ratio", "upper_median_m", "upper_mad_m", "upper_iqr_m", "upper_positive_ratio", "upper_negative_ratio", "upper_main_line_match_ratio", "upper_non_main_match_ratio",
    ]])
    cont_table = markdown_table(continuity[[
        "vehicle", "pass_id", "upper_bin_occupancy_ratio", "same_sign_coverage_ratio", "same_sign_longest_run_m", "major_bias_level_m", "major_bias_coverage_ratio", "major_bias_longest_run_m", "major_bias_ranges",
    ]])
    region_table = markdown_table(regions_complete[["vehicle", "region", "n", "median_m", "mad_m", "iqr_m", "positive_ratio", "negative_ratio", "abs_median_m", "abs_p95_m"]])
    cross_table = markdown_table(cross_lap) if not cross_lap.empty else "现有资料无法确认：共同上半环插值位置不足。"
    map_table = markdown_table(map_summary.loc[map_summary["scope"] == "上半环", ["vehicle", "pass_id", "n", "main_line_match_ratio", "non_main_match_ratio", "non_main_pieces"]])
    return f"""# 连续上半环邻近线路假设分析记录

本文件为本次单独分析的复核记录；未修改原报告、原始 RINEX、正式电子地图或既有结果。

## 数据与方法

- 计算输入：当前 `signed_cross_track` 三车逐历元表（含时间、经纬度、UTM E/N、`official_station_m`、`signed_cross_track_m`、固定中心线匹配字段），当前正式电子地图顶点，以及当前目录下全部电子地图候选线的重新最近线段匹配。
- {geometry}
- 正式中心线北向中线为 {float(upper['northing_midline_m']):.3f} m；上半环由 Northing 高于该中线的连续弧段定义，交点为 {float(upper['upper_start_m']):.3f}–{float(upper['upper_end_m']):.3f} m，长度 {float(upper['upper_length_m']):.3f} m；下半环为其闭环补集，跨 0/L 处理。
- 每圈按时间排序后用闭环最短有向增量展开 `S_match`；圈次边界是连续展开里程从该车观测起点增加一个闭环长度的位置。`{COMPLETE_COVERAGE_THRESHOLD:.0%}` 沿用项目既有逐圈分析脚本的“近完整通过/部分通过”分类口径，只用于标签，不是工程阈值或显著性判据。
- 50 m 分箱仅用于连续性剖面；不把分箱视为独立统计样本。`major_bias_level_m` 为该车辆全部观测圈上半环 `|signed_cross_track_m|` 的中位数，是数据派生的描述性水平，不是人为工程阈值。
- “主环线匹配率”按当前全部候选电子地图的最近线段标签重算，主环线仅指正式中心线的两个文件；该标签不能证明物理线路身份。

## 逐车逐圈主表

{table}

## 50 m 连续性

{cont_table}

## 近完整圈上半环/下半环对照

{region_table}

## 圈间重复性

{cross_table}

## 上半环多地图最近匹配

{map_table}

## 审计结果

{markdown_table(audit)}

{markdown_table(consistency)}
"""


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    font_name = choose_font()
    pieces, track, upper = load_formal_track()
    run_summary, s_epoch, utm_epoch, source_map_summary = load_direction_audit()
    if not bool(run_summary["direction_methods_agree"].astype(bool).all()):
        raise ValueError("方向汇总文件显示两种方法未全部一致，不能按递增方向安全划分圈次")
    if not (run_summary["method_A_direction"] == "沿 S_match 递增").all() or not (run_summary["method_B_direction"] == "沿 S_match 递增").all():
        raise ValueError("当前方向文件不能支持沿 S_match 递增的圈次划分")

    base_frames = {
        vehicle: enrich_vehicle_frame(SIGNED_DIR / f"{vehicle}_signed_cross_track.csv", float(track.loop_length_m), upper)
        for vehicle in VEHICLES
    }
    frames = annotate_with_all_map_matches(base_frames, pieces)
    continuity, profile = summarize_continuity(frames, upper)
    map_summary, map_ranges = map_match_summaries(frames, upper)
    laps = summarize_laps(frames, upper, continuity, map_summary, map_ranges)
    regions_all = region_summary(frames, upper, None)
    regions_complete = region_summary(frames, upper, True)
    regions_partial = region_summary(frames, upper, False)
    regions = pd.concat([regions_all, regions_complete, regions_partial], ignore_index=True)
    cross_lap = cross_lap_consistency(frames, upper)
    audit, consistency = audit_source_files(track, run_summary, s_epoch, utm_epoch, source_map_summary)

    # 输出数值表；所有输出均在新的日期化目录。
    audit.to_csv(OUT_DIR / "data_file_audit.csv", index=False, encoding=CSV_ENCODING)
    consistency.to_csv(OUT_DIR / "source_consistency_checks.csv", index=False, encoding=CSV_ENCODING)
    laps.to_csv(OUT_DIR / "per_vehicle_per_lap_upper_summary.csv", index=False, encoding=CSV_ENCODING)
    continuity.to_csv(OUT_DIR / "upper_half_continuity_summary.csv", index=False, encoding=CSV_ENCODING)
    profile.to_csv(OUT_DIR / "upper_half_binned_50m_profiles.csv", index=False, encoding=CSV_ENCODING)
    regions.to_csv(OUT_DIR / "upper_lower_control_summary.csv", index=False, encoding=CSV_ENCODING)
    cross_lap.to_csv(OUT_DIR / "cross_lap_upper_profile_consistency.csv", index=False, encoding=CSV_ENCODING)
    map_summary.to_csv(OUT_DIR / "map_match_summary_by_lap_region.csv", index=False, encoding=CSV_ENCODING)
    map_ranges.to_csv(OUT_DIR / "non_main_map_match_ranges.csv", index=False, encoding=CSV_ENCODING)
    enriched_columns = [
        "time", "vehicle", "pass_id", "analysis_region", "candidate_region", "official_station_m", "s_unwrapped_m", "utm_e_m", "utm_n_m", "signed_cross_track_m", "distance_m", "map_piece", "all_map_piece", "all_map_is_main", "all_map_distance_m", "Q", "ns", "zero_L_crossing",
    ]
    pd.concat([frame[enriched_columns] for frame in frames.values()], ignore_index=True).sort_values(["vehicle", "time"]).to_csv(OUT_DIR / "epochwise_pass_region_map_enriched.csv", index=False, encoding=CSV_ENCODING)

    # 单独保存方向汇总和几何方向表的当前重算副本，避免把旧 summary 当成唯一证据。
    map_geometry = pd.DataFrame([upper])
    map_geometry.to_csv(OUT_DIR / "recomputed_official_map_direction_summary.csv", index=False, encoding=CSV_ENCODING)
    run_summary.to_csv(OUT_DIR / "input_vehicle_run_direction_summary_copy.csv", index=False, encoding=CSV_ENCODING)

    fig1 = OUT_DIR / "figure1_vehicle_lap_utm_overlay.png"
    fig2 = OUT_DIR / "figure2_upper_half_signed_offset_vs_S_match.png"
    fig3 = OUT_DIR / "figure3_upper_half_lap_bias_comparison.png"
    plot_fig1(frames, track, upper, fig1)
    plot_fig2(frames, profile, upper, fig2)
    plot_fig3(laps, fig3)

    note_path = OUT_DIR / "continuous_upper_half_line_validation_notes.md"
    note_path.write_text(build_notes(upper, audit, consistency, laps, continuity, regions_complete, cross_lap, map_summary), encoding="utf-8")
    save_input_inventory(track, pieces, upper, audit)
    input_paths = [
        *(SIGNED_DIR / f"{vehicle}_signed_cross_track.csv" for vehicle in VEHICLES),
        DIRECTION_DIR / "vehicle_run_direction_summary.csv",
        DIRECTION_DIR / "vehicle_S_match_direction_epochwise.csv",
        DIRECTION_DIR / "vehicle_utm_velocity_direction_epochwise.csv",
        DIRECTION_DIR / "official_map_direction_summary.csv",
        DIRECTION_DIR / "c05_c06_side_judgment.csv",
        DIRECTION_DIR / "run_direction_heavy_load_validation_notes.md",
        *(MAP_DIR / name for name in sorted(path.name for path in MAP_DIR.glob("*.txt"))),
    ]
    outputs = [
        OUT_DIR / name
        for name in (
            "data_file_audit.csv",
            "source_consistency_checks.csv",
            "per_vehicle_per_lap_upper_summary.csv",
            "upper_half_continuity_summary.csv",
            "upper_half_binned_50m_profiles.csv",
            "upper_lower_control_summary.csv",
            "cross_lap_upper_profile_consistency.csv",
            "map_match_summary_by_lap_region.csv",
            "non_main_map_match_ranges.csv",
            "epochwise_pass_region_map_enriched.csv",
            "recomputed_official_map_direction_summary.csv",
            "figure1_vehicle_lap_utm_overlay.png",
            "figure2_upper_half_signed_offset_vs_S_match.png",
            "figure3_upper_half_lap_bias_comparison.png",
            "continuous_upper_half_line_validation_notes.md",
            "electronic_map_inventory.csv",
            "formal_map_geometry_audit.csv",
        )
    ]
    save_manifest(input_paths, outputs, upper)

    print(json.dumps({
        "font": font_name,
        "output_dir": str(OUT_DIR),
        "formal_loop_length_m": float(track.loop_length_m),
        "formal_orientation": upper["orientation"],
        "upper_half_start_m": upper["upper_start_m"],
        "upper_half_end_m": upper["upper_end_m"],
        "upper_half_length_m": upper["upper_length_m"],
        "lap_summary": laps.to_dict(orient="records"),
        "continuity_summary": continuity.to_dict(orient="records"),
        "regions_complete": regions_complete.to_dict(orient="records"),
        "cross_lap": cross_lap.to_dict(orient="records"),
        "map_match_upper": map_summary.loc[map_summary["scope"] == "上半环"].to_dict(orient="records"),
        "consistency_checks": consistency.to_dict(orient="records"),
    }, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
