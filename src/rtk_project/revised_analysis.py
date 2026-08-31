"""环形道专业重算所需的可测试分析原语。

本模块刻意不写 Word，也不覆盖正式结果目录。地图匹配残差在 UTM 平面内
计算；moving-base 参考向量在通过 rb 一致性门后，统一在 rb 的局部真 ENU
中计算。二维地图点使用共同辅助椭球高，辅助高不代表地图真实高程。
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from .map_validation import llh_to_enu_delta


FORMAL_START = pd.Timestamp("2026-04-16 07:11:31")
FORMAL_END = pd.Timestamp("2026-04-16 07:45:00")
REQUIRED_MATCHED_COLUMNS = {
    "distance_m",
    "official_station_m",
    "map_segment_index",
    "segment_fraction",
    "proj_lon",
    "proj_lat",
}
OUTPUT_TOPICS = (
    "signed_cross_track",
    "threshold_sensitivity",
    "abnormal_vs_normal",
    "fix_float_split",
    "baseline_heading",
    "doppler_stage_review",
    "figures",
)


def resolve_revised_output_root(project_root: Path, output_root: Path | None = None) -> Path:
    """返回隔离输出目录，并拒绝落入正式输入/旧结果树。"""
    project_root = Path(project_root).resolve()
    output = (
        project_root / "outputs/环形道/revised_analysis"
        if output_root is None
        else Path(output_root).resolve()
    )
    forbidden = (
        project_root / "data",
        project_root / "outputs/环形道/results",
        project_root / "outputs/环形道/reports/utm_formal",
    )
    for parent in forbidden:
        try:
            output.relative_to(parent.resolve())
        except ValueError:
            continue
        raise ValueError(f"output_root is inside a formal input tree: {parent}")
    return output


def create_output_layout(output_root: Path) -> Path:
    """创建仅含重算专题的目录结构。"""
    output = Path(output_root)
    output.mkdir(parents=True, exist_ok=True)
    for name in OUTPUT_TOPICS:
        (output / name).mkdir(exist_ok=True)
    return output


def validate_analysis_inputs(matched_by_vehicle: Mapping[str, pd.DataFrame]) -> None:
    """验证正式 matched 表的最低字段与时间索引契约。"""
    for vehicle, frame in matched_by_vehicle.items():
        missing = REQUIRED_MATCHED_COLUMNS - set(frame.columns)
        if missing:
            raise ValueError(f"{vehicle} missing required columns: {sorted(missing)}")
        if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.hasnans:
            raise ValueError(f"{vehicle} index must be a NaT-free DatetimeIndex")
        if frame.index.has_duplicates:
            raise ValueError(f"{vehicle} contains duplicate timestamps")


def signed_cross_track(
    ax: float,
    ay: float,
    bx: float,
    by: float,
    point_e: float,
    point_n: float,
    projected_e: float,
    projected_n: float,
) -> float:
    """按正式里程 A→B 方向返回左正右负的横向残差。"""
    dx = float(bx) - float(ax)
    dy = float(by) - float(ay)
    length = math.hypot(dx, dy)
    if not math.isfinite(length) or length <= 0.0:
        raise ValueError("map segment endpoints must be finite and distinct")
    distance = math.hypot(float(point_e) - float(projected_e), float(point_n) - float(projected_n))
    cross = dx * (float(point_n) - float(projected_n)) - dy * (
        float(point_e) - float(projected_e)
    )
    if abs(cross) <= 1e-12:
        return 0.0
    return math.copysign(distance, cross)


def summarize_threshold(matched: pd.DataFrame, threshold_m: float) -> dict:
    """按严格 ``distance_m > threshold_m`` 汇总超限历元。"""
    distance = pd.to_numeric(matched["distance_m"], errors="coerce")
    valid = distance.notna() & np.isfinite(distance)
    exceed = valid & (distance > float(threshold_m))
    return {
        "threshold_m": float(threshold_m),
        "valid_epochs": int(valid.sum()),
        "strict_exceedance_epochs": int(exceed.sum()),
        "strict_exceedance_pct": float(exceed.sum() / valid.sum() * 100.0) if valid.any() else np.nan,
    }


def merge_intervals(intervals: Iterable[tuple[pd.Timestamp, pd.Timestamp]]):
    """合并闭区间的重叠或相接部分。"""
    ordered = sorted((pd.Timestamp(a), pd.Timestamp(b)) for a, b in intervals)
    if not ordered:
        return []
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        previous_start, previous_end = merged[-1]
        if start <= previous_end:
            merged[-1] = (previous_start, max(previous_end, end))
        else:
            merged.append((start, end))
    return merged


def merge_buffered_windows(
    segments: Iterable[tuple[pd.Timestamp, pd.Timestamp]],
    padding_s: float,
    clip_start: pd.Timestamp,
    clip_end: pd.Timestamp,
):
    """异常段扩展、裁剪并合并；单位为秒/GPST。"""
    pad = pd.Timedelta(seconds=float(padding_s))
    lower, upper = pd.Timestamp(clip_start), pd.Timestamp(clip_end)
    windows = []
    for start, end in segments:
        a = max(lower, pd.Timestamp(start) - pad)
        b = min(upper, pd.Timestamp(end) + pad)
        if a <= b:
            windows.append((a, b))
    return merge_intervals(windows)


def split_intervals_at_boundaries(
    intervals: Iterable[tuple[pd.Timestamp, pd.Timestamp]],
    boundaries: Sequence[pd.Timestamp],
    sample_interval_s: float = 1.0,
):
    """在速度阶段边界切分 1 Hz 闭区间，边界历元只归入新阶段。"""
    cuts = sorted(pd.Timestamp(value) for value in boundaries)
    sample_step = pd.Timedelta(seconds=float(sample_interval_s))
    if sample_step <= pd.Timedelta(0):
        raise ValueError("sample_interval_s must be positive")
    result: list[tuple[pd.Timestamp, pd.Timestamp]] = []
    for start, end in intervals:
        current = pd.Timestamp(start)
        finish = pd.Timestamp(end)
        for cut in (value for value in cuts if current < value <= finish):
            previous_end = cut - sample_step
            if current <= previous_end:
                result.append((current, previous_end))
            current = cut
        if current <= finish:
            result.append((current, finish))
    return result


def map_points_to_base_enu(
    base_llh: tuple[float, float, float],
    base_map_lonlat: tuple[float, float],
    rover_map_lonlat: tuple[float, float],
    common_auxiliary_height_m: float = 0.0,
) -> dict:
    """把二维地图水平向量表达为 rb 局部真 ENU，仅返回水平分量。

    两个地图点使用同一个辅助椭球高。该值只使经纬度可进入 ECEF 转换，
    不代表 DTM 高程，也不允许用于垂向误差结论。
    """
    base_lat, base_lon, base_h = (float(value) for value in base_llh)
    map_height = float(common_auxiliary_height_m)
    east, north, _up = llh_to_enu_delta(
        np.asarray([base_lat]),
        np.asarray([base_lon]),
        np.asarray([base_h]),
        np.asarray([base_map_lonlat[1]]),
        np.asarray([base_map_lonlat[0]]),
        np.asarray([map_height]),
    )
    rover_east, rover_north, _rover_up = llh_to_enu_delta(
        np.asarray([base_lat]),
        np.asarray([base_lon]),
        np.asarray([base_h]),
        np.asarray([rover_map_lonlat[1]]),
        np.asarray([rover_map_lonlat[0]]),
        np.asarray([map_height]),
    )
    return {
        "e_m": float(rover_east[0] - east[0]),
        "n_m": float(rover_north[0] - north[0]),
        "common_auxiliary_height_m": map_height,
        "height_convention": "common_auxiliary_only_not_map_truth",
    }


def grid_vector_to_true_enu(
    grid_e_m: float | np.ndarray,
    grid_n_m: float | np.ndarray,
    convergence_deg: float | np.ndarray,
):
    """按子午线收敛角把 UTM grid vector 旋到局部真 EN。"""
    gamma = np.deg2rad(np.asarray(convergence_deg, dtype=float))
    east = np.asarray(grid_e_m, dtype=float)
    north = np.asarray(grid_n_m, dtype=float)
    true_e = np.cos(gamma) * east + np.sin(gamma) * north
    true_n = -np.sin(gamma) * east + np.cos(gamma) * north
    return true_e, true_n


def validate_rb_consistency(
    official_enu: pd.DataFrame,
    reconstructed_enu: pd.DataFrame,
    tolerance_m: float,
) -> dict:
    """三分量检查候选 rb 是否能复现正式 RTKLIB ENU。"""
    required = ["e", "n", "u"]
    aligned = official_enu[required].join(
        reconstructed_enu[required].add_suffix("_reconstructed"), how="inner"
    )
    if aligned.empty:
        raise ValueError("no aligned epochs for rb consistency validation")
    result: dict[str, float | int | bool] = {
        "sample_n": int(len(aligned)),
        "tolerance_m": float(tolerance_m),
    }
    passed = True
    for component in required:
        residual = aligned[f"{component}_reconstructed"] - aligned[component]
        result[f"{component}_bias_m"] = float(residual.mean())
        result[f"{component}_rmse_m"] = float(np.sqrt(np.mean(residual.to_numpy() ** 2)))
        result[f"{component}_max_abs_m"] = float(residual.abs().max())
        passed = passed and bool(residual.abs().max() <= tolerance_m)
    result["locked_for_formal_analysis"] = bool(passed)
    return result


def wrap_degrees(value):
    """把角度包裹到 [-180, 180)。"""
    wrapped = (np.asarray(value, dtype=float) + 180.0) % 360.0 - 180.0
    return float(wrapped) if wrapped.ndim == 0 else wrapped


def first_sustained_crossing(
    speed: pd.Series,
    threshold_kmh: float,
    confirm_s: int = 20,
    required_fraction: float = 0.6,
    search_start: pd.Timestamp | None = None,
) -> pd.Timestamp:
    """返回首个在确认窗内持续越阈的历元，忽略短尖峰。"""
    numeric = pd.to_numeric(speed, errors="coerce").sort_index()
    if search_start is not None:
        numeric = numeric[numeric.index >= pd.Timestamp(search_start)]
    candidates = numeric[numeric > float(threshold_kmh)]
    for timestamp in candidates.index:
        window = numeric.loc[timestamp : timestamp + pd.Timedelta(seconds=int(confirm_s))]
        valid = window.dropna()
        if len(valid) and float((valid > threshold_kmh).mean()) >= required_fraction:
            return pd.Timestamp(timestamp)
    raise ValueError(f"no sustained crossing above {threshold_kmh} km/h")
