"""环形道 signed 方向审计与轨迹航向差分析。

本模块仅读取正式 matched/signed 输入，不改写既有逐历元 signed 文件。
所有横轴统计使用正式 `official_station_m` / `S_match`。
"""

from __future__ import annotations

from pathlib import Path
from typing import Mapping, Sequence

import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.lines import Line2D
import numpy as np
import pandas as pd

from .signed_mileage_analysis import VEHICLES, build_bin_edges
from .utm_map_matching import UtmTrack, unwrap_closed_station


DEFAULT_UPPER_HALF = (2280.0, 6380.0)
DEFAULT_MIN_SPEED_MPS = 3.0
DEFAULT_MAX_TIME_GAP_S = 2.0


def wrap_loop_delta(delta_s: float, loop_length_m: float) -> float:
    """将里程差折回 ``[-L/2, L/2)``，用于判断闭环 0/L 附近的方向。
    """
    if loop_length_m <= 0.0:
        raise ValueError("loop_length_m must be positive")
    return float(
        ((float(delta_s) + loop_length_m / 2.0) % loop_length_m)
        - loop_length_m / 2.0
    )


def signed_from_cross(cross_value: float, distance_m: float, tolerance: float = 1e-12) -> float:
    """根据正式累计里程递增方向下的叉积返回带符号距离。
    """
    if abs(float(cross_value)) <= tolerance:
        return 0.0
    return float(np.copysign(float(distance_m), float(cross_value)))


def _sign_code(values: np.ndarray, tolerance: float = 1e-12) -> np.ndarray:
    values = np.asarray(values, dtype=float)
    return np.where(values > tolerance, 1, np.where(values < -tolerance, -1, 0))


def audit_map_segment_directions(
    segments: pd.DataFrame,
    loop_length_m: float,
    tolerance_m: float = 1e-9,
) -> pd.DataFrame:
    """对包含 ``S_A``/``S_B`` 的地图 segment 表判定正式里程递增方向。

    ``direction_status`` 使用闭环差分；``raw_direction_status`` 仅用于展示数值差分。
    """
    required = {"segment_index", "S_A", "S_B"}
    missing = required - set(segments.columns)
    if missing:
        raise ValueError(f"segments missing required columns: {sorted(missing)}")
    result = segments.copy().sort_values("segment_index").reset_index(drop=True)
    if result["segment_index"].duplicated().any():
        raise ValueError("segment_index must be unique")
    result["S_A"] = pd.to_numeric(result["S_A"], errors="raise")
    result["S_B"] = pd.to_numeric(result["S_B"], errors="raise")
    result["delta_S_raw"] = result["S_B"] - result["S_A"]
    result["delta_S_loop"] = result["delta_S_raw"].map(
        lambda value: wrap_loop_delta(value, loop_length_m)
    )
    result["raw_direction_status"] = np.where(
        result["delta_S_raw"] > tolerance_m,
        "forward",
        np.where(result["delta_S_raw"] < -tolerance_m, "reverse", "ambiguous"),
    )
    result["direction_status"] = np.where(
        result["delta_S_loop"] > tolerance_m,
        "forward",
        np.where(result["delta_S_loop"] < -tolerance_m, "reverse", "ambiguous"),
    )
    result["requires_swap"] = result["direction_status"].eq("reverse")
    result["mileage_range"] = result.apply(
        lambda row: f"{float(row.S_A):.3f}–{float(row.S_B):.3f} m", axis=1
    )
    return result


def build_map_segment_audit(track: UtmTrack, loop_length_m: float) -> pd.DataFrame:
    """从正式 ``UtmTrack`` 构造并审计全部有限 segment。
    """
    source_counts: dict[str, int] = {}
    rows = []
    for segment_index, source_file in enumerate(track.segment_piece):
        source_file = str(source_file)
        source_segment_index = source_counts.get(source_file, 0)
        source_counts[source_file] = source_segment_index + 1
        rows.append(
            {
                "source_file": source_file,
                "segment_index": int(segment_index),
                "source_segment_index": int(source_segment_index),
                "A_e": float(track.easting_m[segment_index]),
                "A_n": float(track.northing_m[segment_index]),
                "B_e": float(track.easting_m[segment_index + 1]),
                "B_n": float(track.northing_m[segment_index + 1]),
                "S_A": float(track.station_m[segment_index]),
                "S_B": float(track.station_m[segment_index + 1]),
            }
        )
    return audit_map_segment_directions(pd.DataFrame(rows), loop_length_m)


def recompute_signed_cross_track(
    frame: pd.DataFrame,
    direction_audit: pd.DataFrame,
    vehicle: str | None = None,
) -> pd.DataFrame:
    """按审计后的 segment 方向独立重算每个历元 signed d⊥。
    """
    required = {
        "distance_m",
        "signed_cross_track_m",
        "utm_e_m",
        "utm_n_m",
        "proj_utm_e_m",
        "proj_utm_n_m",
        "map_segment_index",
    }
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"frame missing required columns: {sorted(missing)}")
    audit = direction_audit.set_index("segment_index", drop=False)
    segment = frame["map_segment_index"].astype(int)
    if not segment.isin(audit.index).all():
        raise ValueError("frame contains a segment absent from direction audit")
    selected = audit.loc[segment.to_numpy()]
    dx = selected["B_e"].to_numpy(float) - selected["A_e"].to_numpy(float)
    dy = selected["B_n"].to_numpy(float) - selected["A_n"].to_numpy(float)
    swap = selected["requires_swap"].to_numpy(bool)
    dx[swap] *= -1.0
    dy[swap] *= -1.0
    cross = dx * (
        frame["utm_n_m"].to_numpy(float) - frame["proj_utm_n_m"].to_numpy(float)
    ) - dy * (
        frame["utm_e_m"].to_numpy(float) - frame["proj_utm_e_m"].to_numpy(float)
    )
    distance = frame["distance_m"].to_numpy(float)
    recomputed = np.asarray(
        [signed_from_cross(cross_value, distance_value) for cross_value, distance_value in zip(cross, distance)],
        dtype=float,
    )
    original = frame["signed_cross_track_m"].to_numpy(float)
    if vehicle is not None:
        vehicle_values = np.repeat(vehicle, len(frame))
    elif "vehicle" in frame.columns:
        vehicle_values = frame["vehicle"].to_numpy()
    else:
        vehicle_values = np.repeat("", len(frame))
    if "time" in frame.columns:
        time_values = pd.to_datetime(frame["time"]).to_numpy()
    elif "time_gp_s" in frame.columns:
        time_values = pd.to_datetime(frame["time_gp_s"]).to_numpy()
    else:
        time_values = frame.index.to_numpy()
    result = pd.DataFrame(
        {
            "vehicle": vehicle_values,
            "time": time_values,
            "official_station_m": frame["official_station_m"].to_numpy(float),
            "distance_m": distance,
            "original_signed_m": original,
            "recomputed_signed_m": recomputed,
            "original_sign": _sign_code(original),
            "recomputed_sign": _sign_code(recomputed),
            "sign_changed": _sign_code(original) != _sign_code(recomputed),
            "signed_difference_m": recomputed - original,
            "magnitude_error_m": np.abs(recomputed) - distance,
            "matched_segment_index": segment.to_numpy(int),
        }
    )
    return result


def _time_column(frame: pd.DataFrame) -> str:
    if "time" in frame.columns:
        return "time"
    if "time_gp_s" in frame.columns:
        return "time_gp_s"
    raise ValueError("frame must contain time or time_gp_s")


def _projected_speed_from_station(
    frame: pd.DataFrame,
    loop_length_m: float,
    max_time_gap_s: float,
) -> np.ndarray:
    times = pd.to_datetime(frame[_time_column(frame)])
    station = unwrap_closed_station(
        frame["official_station_m"].to_numpy(float),
        float(frame["official_station_m"].iloc[0]),
        loop_length_m,
    )
    dt = times.to_numpy()[1:] - times.to_numpy()[:-1]
    dt_s = dt.astype("timedelta64[ns]").astype(np.int64) / 1e9
    speed = np.full(len(frame), np.nan, dtype=float)
    for index in range(len(frame)):
        if index == 0 and len(frame) > 1 and dt_s[0] <= max_time_gap_s:
            speed[index] = abs(station[1] - station[0]) / dt_s[0]
        elif index == len(frame) - 1 and dt_s[-1] <= max_time_gap_s:
            speed[index] = abs(station[index] - station[index - 1]) / dt_s[index - 1]
        elif (
            0 < index < len(frame) - 1
            and dt_s[index - 1] <= max_time_gap_s
            and dt_s[index] <= max_time_gap_s
        ):
            speed[index] = abs(station[index + 1] - station[index - 1]) / (
                dt_s[index - 1] + dt_s[index]
            )
    return speed


def compute_heading_epochwise(
    frame: pd.DataFrame,
    doppler: pd.DataFrame | None,
    direction_audit: pd.DataFrame,
    loop_length_m: float,
    min_speed_mps: float = DEFAULT_MIN_SPEED_MPS,
    max_time_gap_s: float = DEFAULT_MAX_TIME_GAP_S,
) -> pd.DataFrame:
    """计算轨迹运动航向、审计后轨道切线航向和 ``|delta psi|``。
    """
    required = {
        "official_station_m",
        "utm_e_m",
        "utm_n_m",
        "map_segment_index",
        "distance_m",
        "signed_cross_track_m",
    }
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"frame missing required columns: {sorted(missing)}")
    times = pd.to_datetime(frame[_time_column(frame)]).reset_index(drop=True)
    if times.duplicated().any() or not times.is_monotonic_increasing:
        raise ValueError("heading frame timestamps must be unique and increasing")
    easting = frame["utm_e_m"].to_numpy(float)
    northing = frame["utm_n_m"].to_numpy(float)
    dt = times.to_numpy()[1:] - times.to_numpy()[:-1]
    dt_s = dt.astype("timedelta64[ns]").astype(np.int64) / 1e9
    delta_e = np.full(len(frame), np.nan, dtype=float)
    delta_n = np.full(len(frame), np.nan, dtype=float)
    motion_valid = np.zeros(len(frame), dtype=bool)
    for index in range(len(frame)):
        if index == 0 and len(frame) > 1 and dt_s[0] <= max_time_gap_s:
            delta_e[index] = easting[1] - easting[0]
            delta_n[index] = northing[1] - northing[0]
        elif index == len(frame) - 1 and dt_s[-1] <= max_time_gap_s:
            delta_e[index] = easting[index] - easting[index - 1]
            delta_n[index] = northing[index] - northing[index - 1]
        elif (
            0 < index < len(frame) - 1
            and dt_s[index - 1] <= max_time_gap_s
            and dt_s[index] <= max_time_gap_s
        ):
            delta_e[index] = easting[index + 1] - easting[index - 1]
            delta_n[index] = northing[index + 1] - northing[index - 1]
        else:
            continue
        if np.hypot(delta_e[index], delta_n[index]) > 1e-12:
            motion_valid[index] = True

    trajectory_heading = np.full(len(frame), np.nan, dtype=float)
    trajectory_heading[motion_valid] = (
        np.rad2deg(np.arctan2(delta_e[motion_valid], delta_n[motion_valid])) % 360.0
    )
    audit = direction_audit.set_index("segment_index", drop=False)
    segment = frame["map_segment_index"].astype(int)
    if not segment.isin(audit.index).all():
        raise ValueError("frame contains a segment absent from direction audit")
    selected = audit.loc[segment.to_numpy()]
    track_dx = selected["B_e"].to_numpy(float) - selected["A_e"].to_numpy(float)
    track_dy = selected["B_n"].to_numpy(float) - selected["A_n"].to_numpy(float)
    swap = selected["requires_swap"].to_numpy(bool)
    track_dx[swap] *= -1.0
    track_dy[swap] *= -1.0
    track_heading = np.rad2deg(np.arctan2(track_dx, track_dy)) % 360.0

    projected_speed = _projected_speed_from_station(frame, loop_length_m, max_time_gap_s)
    doppler_speed = np.full(len(frame), np.nan, dtype=float)
    if doppler is not None:
        required_doppler = {"time", "doppler_speed_mps"}
        missing_doppler = required_doppler - set(doppler.columns)
        if missing_doppler:
            raise ValueError(
                f"doppler missing required columns: {sorted(missing_doppler)}"
            )
        doppler_times = pd.to_datetime(doppler["time"])
        if doppler_times.duplicated().any():
            raise ValueError("doppler timestamps must be unique")
        if len(doppler_times) != len(times) or not np.array_equal(
            doppler_times.to_numpy(dtype="datetime64[ns]"),
            times.to_numpy(dtype="datetime64[ns]"),
        ):
            raise ValueError("doppler timestamps do not exactly match formal epochs")
        doppler_speed = doppler["doppler_speed_mps"].to_numpy(float)
    finite_doppler = np.isfinite(doppler_speed)
    effective_speed = np.where(finite_doppler, doppler_speed, projected_speed)
    speed_source = np.where(finite_doppler, "Doppler", "projected_station_fallback")
    heading_valid = motion_valid & np.isfinite(effective_speed) & (effective_speed >= min_speed_mps)
    delta_heading = np.full(len(frame), np.nan, dtype=float)
    delta_heading[heading_valid] = (
        (trajectory_heading[heading_valid] - track_heading[heading_valid] + 180.0)
        % 360.0
    ) - 180.0

    invalid_reason = np.full(len(frame), "", dtype=object)
    invalid_reason[~motion_valid] = "time_gap"
    invalid_reason[motion_valid & ~np.isfinite(effective_speed)] = "invalid_speed"
    invalid_reason[
        np.isfinite(effective_speed)
        & (effective_speed < min_speed_mps)
    ] = "speed_below_3_mps"
    invalid_reason[
        motion_valid
        & (effective_speed >= min_speed_mps)
        & ~np.isfinite(trajectory_heading)
    ] = "zero_displacement"

    result = pd.DataFrame(
        {
            "official_station_m": frame["official_station_m"].to_numpy(float),
            "distance_m": frame["distance_m"].to_numpy(float),
            "signed_cross_track_m": frame["signed_cross_track_m"].to_numpy(float),
            "matched_segment_index": segment.to_numpy(int),
            "trajectory_heading_deg": trajectory_heading,
            "track_heading_deg": track_heading,
            "delta_heading_deg": delta_heading,
            "abs_delta_heading_deg": np.abs(delta_heading),
            "doppler_speed_mps": doppler_speed,
            "effective_speed_mps": effective_speed,
            "speed_source": speed_source,
            "heading_valid": heading_valid,
            "heading_invalid_reason": invalid_reason,
            "dt_prev_s": np.r_[np.nan, dt_s],
            "dt_next_s": np.r_[dt_s, np.nan],
        }
    )
    result.insert(0, "time", times.to_numpy())
    return result


def _bin_mask(station: np.ndarray, start: float, end: float, is_last: bool) -> np.ndarray:
    if is_last:
        return (station >= start) & (station <= end)
    return (station >= start) & (station < end)


def _summary_quantiles(values: np.ndarray) -> tuple[float, float, float]:
    if len(values) == 0:
        return (np.nan, np.nan, np.nan)
    return (
        float(np.median(values)),
        float(np.quantile(values, 0.25)),
        float(np.quantile(values, 0.75)),
    )


def _interval_id_for_bin(
    start: float,
    end: float,
    intervals: pd.DataFrame,
    loop_length_m: float,
) -> str:
    if intervals.empty:
        return ""
    for row in intervals.itertuples(index=False):
        if bool(getattr(row, "crosses_loop_origin", False)):
            contains = (start >= float(row.start_mileage)) or (end <= float(row.end_mileage))
        else:
            contains = start >= float(row.start_mileage) and end <= float(row.end_mileage)
        if contains:
            return str(row.interval_id)
    return ""


def build_cross_track_heading_bins(
    epochwise_by_vehicle: Mapping[str, pd.DataFrame],
    loop_length_m: float,
    intervals: pd.DataFrame,
    upper_half: tuple[float, float] = DEFAULT_UPPER_HALF,
    bin_width_m: float = 50.0,
) -> pd.DataFrame:
    """对 signed d⊥ 与有效 ``|delta psi|`` 按正式里程同箱统计。
    """
    edges = build_bin_edges(loop_length_m, bin_width_m)
    rows = []
    for vehicle, frame in epochwise_by_vehicle.items():
        station = frame["official_station_m"].to_numpy(float)
        signed = frame["signed_cross_track_m"].to_numpy(float)
        heading = frame["abs_delta_heading_deg"].to_numpy(float)
        heading_valid = frame["heading_valid"].to_numpy(bool) & np.isfinite(heading)
        for index in range(len(edges) - 1):
            start = float(edges[index])
            end = float(edges[index + 1])
            mask = _bin_mask(station, start, end, index == len(edges) - 2)
            signed_values = signed[mask]
            heading_values = heading[mask & heading_valid]
            signed_median, signed_p25, signed_p75 = _summary_quantiles(signed_values)
            heading_median, heading_p25, heading_p75 = _summary_quantiles(heading_values)
            rows.append(
                {
                    "vehicle": vehicle,
                    "mileage_bin_start": start,
                    "mileage_bin_end": end,
                    "count_cross_track": int(len(signed_values)),
                    "signed_median": signed_median,
                    "signed_p25": signed_p25,
                    "signed_p75": signed_p75,
                    "abs_cross_track_median": float(np.median(np.abs(signed_values)))
                    if len(signed_values)
                    else np.nan,
                    "count_heading": int(len(heading_values)),
                    "heading_abs_median_deg": heading_median,
                    "heading_abs_p25_deg": heading_p25,
                    "heading_abs_p75_deg": heading_p75,
                    "heading_lt_5deg_ratio": float(np.mean(heading_values < 5.0))
                    if len(heading_values)
                    else np.nan,
                    "heading_lt_10deg_ratio": float(np.mean(heading_values < 10.0))
                    if len(heading_values)
                    else np.nan,
                    "heading_lt_15deg_ratio": float(np.mean(heading_values < 15.0))
                    if len(heading_values)
                    else np.nan,
                    "candidate_interval_id": _interval_id_for_bin(
                        start, end, intervals, loop_length_m
                    ),
                    "upper_half_flag": bool(
                        (start < upper_half[1]) and (end > upper_half[0])
                    ),
                }
            )
    return pd.DataFrame(rows)


def summarize_candidate_heading(
    epochwise_by_vehicle: Mapping[str, pd.DataFrame], intervals: pd.DataFrame
) -> pd.DataFrame:
    """输出六个 signed 候选区间的三车航向差专项统计。
    """
    rows = []
    for vehicle, frame in epochwise_by_vehicle.items():
        station = frame["official_station_m"].to_numpy(float)
        signed = frame["signed_cross_track_m"].to_numpy(float)
        heading = frame["abs_delta_heading_deg"].to_numpy(float)
        valid = frame["heading_valid"].to_numpy(bool) & np.isfinite(heading)
        for interval in intervals.itertuples(index=False):
            start = float(interval.start_mileage)
            end = float(interval.end_mileage)
            if bool(getattr(interval, "crosses_loop_origin", False)):
                mask = (station >= start) | (station <= end)
            else:
                mask = (station >= start) & (station < end)
            cross_values = signed[mask]
            heading_values = heading[mask & valid]
            rows.append(
                {
                    "interval_id": str(interval.interval_id),
                    "start_mileage": start,
                    "end_mileage": end,
                    "vehicle": vehicle,
                    "N": int(len(cross_values)),
                    "heading_N": int(len(heading_values)),
                    "signed_dperp_median": float(np.median(cross_values))
                    if len(cross_values)
                    else np.nan,
                    "abs_signed_dperp_median": float(np.median(np.abs(cross_values)))
                    if len(cross_values)
                    else np.nan,
                    "signed_positive_ratio": float(np.mean(cross_values > 0.0))
                    if len(cross_values)
                    else np.nan,
                    "heading_abs_median_deg": float(np.median(heading_values))
                    if len(heading_values)
                    else np.nan,
                    "heading_abs_p95_deg": float(np.quantile(heading_values, 0.95))
                    if len(heading_values)
                    else np.nan,
                    "heading_lt_5deg_ratio": float(np.mean(heading_values < 5.0))
                    if len(heading_values)
                    else np.nan,
                    "heading_lt_10deg_ratio": float(np.mean(heading_values < 10.0))
                    if len(heading_values)
                    else np.nan,
                    "heading_lt_15deg_ratio": float(np.mean(heading_values < 15.0))
                    if len(heading_values)
                    else np.nan,
                }
            )
    return pd.DataFrame(rows)


def summarize_heading_regions(
    epochwise_by_vehicle: Mapping[str, pd.DataFrame],
    upper_half: tuple[float, float],
    loop_length_m: float,
) -> pd.DataFrame:
    """比较几何上半环与其余环段的有效航向差。
    """
    rows = []
    for vehicle, frame in epochwise_by_vehicle.items():
        station = frame["official_station_m"].to_numpy(float)
        heading = frame["abs_delta_heading_deg"].to_numpy(float)
        valid = frame["heading_valid"].to_numpy(bool) & np.isfinite(heading)
        regions = {
            "上半环": (station >= upper_half[0]) & (station <= upper_half[1]),
            "其余环段": (station < upper_half[0]) | (station > upper_half[1]),
        }
        for region, region_mask in regions.items():
            values = heading[region_mask & valid]
            rows.append(
                {
                    "vehicle": vehicle,
                    "region": region,
                    "N": int(len(values)),
                    "N_total": int(region_mask.sum()),
                    "heading_abs_median_deg": float(np.median(values))
                    if len(values)
                    else np.nan,
                    "heading_abs_p95_deg": float(np.quantile(values, 0.95))
                    if len(values)
                    else np.nan,
                    "heading_lt_5deg_ratio": float(np.mean(values < 5.0))
                    if len(values)
                    else np.nan,
                    "heading_lt_10deg_ratio": float(np.mean(values < 10.0))
                    if len(values)
                    else np.nan,
                    "heading_lt_15deg_ratio": float(np.mean(values < 15.0))
                    if len(values)
                    else np.nan,
                }
            )
    return pd.DataFrame(rows)


def summarize_signed_audit(
    recomputed_by_vehicle: Mapping[str, pd.DataFrame],
) -> pd.DataFrame:
    """汇总三车原始与重算 signed 符号一致率。
    """
    rows = []
    for vehicle, frame in recomputed_by_vehicle.items():
        same = ~frame["sign_changed"].to_numpy(bool)
        rows.append(
            {
                "vehicle": vehicle,
                "N": int(len(frame)),
                "same_sign_count": int(same.sum()),
                "flipped_sign_count": int((~same).sum()),
                "same_sign_ratio": float(same.mean()) if len(frame) else np.nan,
                "flipped_sign_ratio": float((~same).mean()) if len(frame) else np.nan,
                "max_abs_magnitude_error_m": float(
                    np.max(np.abs(frame["magnitude_error_m"]))
                )
                if len(frame)
                else np.nan,
            }
        )
    return pd.DataFrame(rows)


def _configure_cjk_font() -> str:
    available = {font.name for font in font_manager.fontManager.ttflist}
    preferred = (
        "PingFang SC",
        "Hiragino Sans GB",
        "Microsoft YaHei",
        "Noto Sans CJK SC",
        "SimHei",
        "Arial Unicode MS",
    )
    selected = next((name for name in preferred if name in available), None)
    if selected is None:
        raise RuntimeError("no supported local CJK font found")
    plt.rcParams.update({"font.family": selected, "axes.unicode_minus": False})
    return selected


def _mileage_ticks(loop_length_m: float) -> list[float]:
    ticks = list(np.arange(0.0, float(loop_length_m), 1000.0))
    if len(ticks) > 1 and loop_length_m - ticks[-1] < 500.0:
        ticks.pop()
    if not ticks or not np.isclose(ticks[-1], loop_length_m):
        ticks.append(float(loop_length_m))
    return [float(value) for value in ticks]


def _interval_plot_pieces(
    row: object, loop_length_m: float
) -> list[tuple[float, float]]:
    start = float(getattr(row, "start_mileage"))
    end = float(getattr(row, "end_mileage"))
    if bool(getattr(row, "crosses_loop_origin", False)):
        return [(start, loop_length_m), (0.0, end)]
    return [(start, end)]


def _draw_backgrounds(
    ax: plt.Axes,
    intervals: pd.DataFrame,
    upper_half: tuple[float, float],
    loop_length_m: float,
    show_candidates: bool = True,
) -> None:
    ax.axvspan(upper_half[0], upper_half[1], color="#D9DDE3", alpha=0.32, zorder=0)
    if show_candidates:
        for row in intervals.itertuples(index=False):
            for start, end in _interval_plot_pieces(row, loop_length_m):
                ax.axvspan(start, end, color="#F4D58D", alpha=0.30, zorder=1)


def _set_common_mileage_axis(axes: Sequence[plt.Axes], loop_length_m: float) -> None:
    ticks = _mileage_ticks(loop_length_m)
    axes[-1].set_xticks(ticks)
    axes[-1].set_xticklabels(
        [f"{tick:.0f}" if tick < loop_length_m else f"{tick:.1f}" for tick in ticks]
    )
    labels = axes[-1].get_xticklabels()
    labels[0].set_horizontalalignment("left")
    labels[-1].set_horizontalalignment("right")
    for ax in axes:
        ax.set_xlim(0.0, float(loop_length_m))


def heading_y_limit(epochwise_by_vehicle: Mapping[str, pd.DataFrame]) -> float:
    values = [
        frame.loc[frame["heading_valid"], "abs_delta_heading_deg"].dropna().to_numpy(float)
        for frame in epochwise_by_vehicle.values()
    ]
    combined = np.concatenate([value for value in values if len(value)])
    if len(combined) == 0:
        return 15.0
    return float(max(15.0, np.ceil(1.05 * np.max(combined))))


def plot_direction_flip_locations(
    recomputed_by_vehicle: Mapping[str, pd.DataFrame],
    intervals: pd.DataFrame,
    loop_length_m: float,
    upper_half: tuple[float, float],
    output_path: Path,
) -> None:
    """绘制符号翻转历元位置；无翻转时保留明确空图注记。
    """
    _configure_cjk_font()
    fig, axes = plt.subplots(
        3,
        1,
        figsize=(14, 10),
        sharex=True,
        facecolor="white",
    )
    for ax, vehicle in zip(axes, VEHICLES):
        frame = recomputed_by_vehicle[vehicle]
        _draw_backgrounds(ax, intervals, upper_half, loop_length_m)
        flips = frame[frame["sign_changed"]]
        if flips.empty:
            ax.text(
                0.5,
                0.5,
                "未发现符号翻转历元",
                transform=ax.transAxes,
                ha="center",
                va="center",
                color="#52606D",
                fontsize=13,
            )
        else:
            ax.scatter(
                flips["official_station_m"],
                np.ones(len(flips)),
                color="#A23E48",
                s=18,
                alpha=0.75,
                edgecolors="none",
                label="符号翻转历元",
                zorder=3,
            )
        ax.set_title(vehicle, loc="left", fontsize=13, color="#343A40", pad=5)
        ax.set_ylim(0.0, 1.5)
        ax.set_yticks([])
        ax.set_ylabel("审计", fontsize=11)
        ax.grid(axis="x", color="#D9DEE5", linewidth=0.6, alpha=0.65)
        ax.set_axisbelow(True)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
    _set_common_mileage_axis(axes, loop_length_m)
    axes[-1].set_xlabel("正式累计里程 S_match / m", fontsize=12)
    fig.suptitle("signed d⊥ 符号方向审计—符号翻转历元位置", fontsize=17, y=0.985)
    handles = [
        Line2D([], [], color="#D9DDE3", linewidth=8, alpha=0.7, label="几何上半环（2280–6380 m）"),
        Line2D([], [], color="#F4D58D", linewidth=8, alpha=0.7, label="signed d⊥ 空间集中偏置候选区间"),
        Line2D([], [], marker="o", linestyle="none", color="#A23E48", label="符号翻转历元"),
    ]
    fig.legend(handles=handles, loc="upper center", ncol=3, frameon=False, bbox_to_anchor=(0.5, 0.955))
    fig.tight_layout(rect=(0.03, 0.04, 0.99, 0.91))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=160, facecolor="white")
    plt.close(fig)


def plot_heading_difference_mileage(
    epochwise_by_vehicle: Mapping[str, pd.DataFrame],
    binned: pd.DataFrame,
    intervals: pd.DataFrame,
    loop_length_m: float,
    upper_half: tuple[float, float],
    output_path: Path,
    y_limit_deg: float | None = None,
) -> None:
    """绘制逐历元 ``|Δψ|`` 、中位数和 IQR 随正式里程图。
    """
    _configure_cjk_font()
    if y_limit_deg is None:
        y_limit_deg = heading_y_limit(epochwise_by_vehicle)
    fig, axes = plt.subplots(
        3,
        1,
        figsize=(14, 12),
        sharex=True,
        sharey=True,
        facecolor="white",
    )
    for ax, vehicle in zip(axes, VEHICLES):
        frame = epochwise_by_vehicle[vehicle]
        stats = binned[
            (binned["vehicle"] == vehicle) & binned["count_heading"].gt(0)
        ].copy()
        centers = (
            stats["mileage_bin_start"].to_numpy(float)
            + stats["mileage_bin_end"].to_numpy(float)
        ) / 2.0
        _draw_backgrounds(ax, intervals, upper_half, loop_length_m)
        valid = frame[frame["heading_valid"]].copy()
        ax.scatter(
            valid["official_station_m"],
            valid["abs_delta_heading_deg"],
            s=10,
            alpha=0.22,
            color="#4C78A8",
            edgecolors="none",
            rasterized=True,
            zorder=2,
        )
        ax.fill_between(
            centers,
            stats["heading_abs_p25_deg"].to_numpy(float),
            stats["heading_abs_p75_deg"].to_numpy(float),
            color="#7FA6C9",
            alpha=0.24,
            linewidth=0.0,
            zorder=3,
        )
        ax.plot(
            centers,
            stats["heading_abs_median_deg"].to_numpy(float),
            color="#174A73",
            linewidth=1.8,
            zorder=4,
        )
        for threshold in (5.0, 10.0, 15.0):
            ax.axhline(
                threshold,
                color="#6C757D",
                linewidth=0.9,
                linestyle="--",
                zorder=5,
            )
        ax.set_title(vehicle, loc="left", fontsize=13, color="#343A40", pad=5)
        ax.set_ylabel("|Δψ| / deg", fontsize=11)
        ax.set_ylim(0.0, y_limit_deg)
        ax.grid(axis="both", color="#D9DEE5", linewidth=0.6, alpha=0.65)
        ax.set_axisbelow(True)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
    _set_common_mileage_axis(axes, loop_length_m)
    axes[-1].set_xlabel("正式累计里程 S_match / m", fontsize=12)
    fig.suptitle("轨迹航向—轨道切线航向差—正式累计里程", fontsize=17, y=0.988)
    handles = [
        Line2D([], [], marker="o", linestyle="none", color="#4C78A8", alpha=0.7, label="有效逐历元 |Δψ|"),
        Line2D([], [], color="#174A73", linewidth=2.0, label="50 m 中位数"),
        Line2D([], [], color="#7FA6C9", linewidth=8, alpha=0.5, label="P25–P75 IQR"),
        Line2D([], [], color="#6C757D", linestyle="--", linewidth=1, label="5° / 10° / 15°参考线"),
        Line2D([], [], color="#D9DDE3", linewidth=8, alpha=0.7, label="几何上半环（2280–6380 m）"),
        Line2D([], [], color="#F4D58D", linewidth=8, alpha=0.7, label="signed d⊥ 空间集中偏置候选区间"),
    ]
    fig.legend(handles=handles, loc="upper center", ncol=3, frameon=False, bbox_to_anchor=(0.5, 0.955))
    fig.tight_layout(rect=(0.03, 0.04, 0.99, 0.91))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=160, facecolor="white")
    plt.close(fig)


def plot_cross_track_heading_joint(
    binned: pd.DataFrame,
    intervals: pd.DataFrame,
    loop_length_m: float,
    upper_half: tuple[float, float],
    output_path: Path,
    signed_y_limit_m: float,
    heading_y_limit_deg: float,
) -> None:
    """用双纵轴展示 50 m signed d⊥ 与 |Δψ| 中位数的同里程变化。
    """
    _configure_cjk_font()
    fig, axes = plt.subplots(
        3,
        1,
        figsize=(14, 12),
        sharex=True,
        facecolor="white",
    )
    secondary_axes = []
    for ax, vehicle in zip(axes, VEHICLES):
        stats = binned[
            (binned["vehicle"] == vehicle)
            & binned["count_cross_track"].gt(0)
            & binned["count_heading"].gt(0)
        ].copy()
        centers = (
            stats["mileage_bin_start"].to_numpy(float)
            + stats["mileage_bin_end"].to_numpy(float)
        ) / 2.0
        _draw_backgrounds(ax, intervals, upper_half, loop_length_m)
        ax2 = ax.twinx()
        secondary_axes.append(ax2)
        ax2.patch.set_alpha(0.0)
        ax.fill_between(
            centers,
            stats["signed_p25"].to_numpy(float),
            stats["signed_p75"].to_numpy(float),
            color="#7FA6C9",
            alpha=0.20,
            linewidth=0.0,
            zorder=2,
        )
        signed_line = ax.plot(
            centers,
            stats["signed_median"].to_numpy(float),
            color="#174A73",
            linewidth=1.8,
            zorder=4,
            label="signed d⊥ 50 m中位数",
        )[0]
        heading_values = stats["heading_abs_median_deg"].to_numpy(float)
        ax2.fill_between(
            centers,
            stats["heading_abs_p25_deg"].to_numpy(float),
            stats["heading_abs_p75_deg"].to_numpy(float),
            color="#D49A4A",
            alpha=0.16,
            linewidth=0.0,
            zorder=2,
        )
        heading_line = ax2.plot(
            centers,
            heading_values,
            color="#A76520",
            linewidth=1.6,
            zorder=5,
            label="|Δψ| 50 m中位数",
        )[0]
        ax.axhline(0.0, color="#343A40", linewidth=0.9, zorder=6)
        for threshold in (5.0, 10.0):
            ax2.axhline(threshold, color="#8A6D3B", linestyle="--", linewidth=0.8, zorder=6)
        ax.set_title(vehicle, loc="left", fontsize=13, color="#343A40", pad=5)
        ax.set_ylabel("signed d⊥ / m", fontsize=11, color="#174A73")
        ax2.set_ylabel("|Δψ| / deg", fontsize=11, color="#A76520")
        ax.set_ylim(-signed_y_limit_m, signed_y_limit_m)
        ax2.set_ylim(0.0, heading_y_limit_deg)
        ax.grid(axis="x", color="#D9DEE5", linewidth=0.6, alpha=0.65)
        ax.set_axisbelow(True)
        ax.spines["top"].set_visible(False)
        ax2.spines["top"].set_visible(False)
    _set_common_mileage_axis(axes, loop_length_m)
    axes[-1].set_xlabel("正式累计里程 S_match / m", fontsize=12)
    fig.suptitle("signed d⊥ 与轨迹航向差联合诊断—正式累计里程", fontsize=17, y=0.988)
    handles = [
        Line2D([], [], color="#174A73", linewidth=2, label="signed d⊥ 50 m中位数"),
        Line2D([], [], color="#7FA6C9", linewidth=8, alpha=0.5, label="signed d⊥ P25–P75"),
        Line2D([], [], color="#A76520", linewidth=2, label="|Δψ| 50 m中位数"),
        Line2D([], [], color="#D49A4A", linewidth=8, alpha=0.5, label="|Δψ| P25–P75"),
        Line2D([], [], color="#D9DDE3", linewidth=8, alpha=0.7, label="几何上半环（2280–6380 m）"),
        Line2D([], [], color="#F4D58D", linewidth=8, alpha=0.7, label="signed d⊥ 空间集中偏置候选区间"),
    ]
    fig.legend(handles=handles, loc="upper center", ncol=3, frameon=False, bbox_to_anchor=(0.5, 0.955))
    fig.tight_layout(rect=(0.03, 0.04, 0.97, 0.91))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=160, facecolor="white")
    plt.close(fig)
