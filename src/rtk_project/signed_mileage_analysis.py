"""按正式累计里程分析三车有符号垂直轨道方向误差。"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Mapping, Optional

import numpy as np
import pandas as pd


VEHICLES = ("主站", "从站1", "从站2")
FLOAT_ATOL = 1e-8


class InputConsistencyError(ValueError):
    """正式 signed 与 matched 数据不一致。"""


@dataclass(frozen=True)
class AnalysisInputs:
    """通过一致性检查的正式逐历元输入。"""

    frames: Mapping[str, pd.DataFrame]
    loop_length_m: float
    signed_paths: Mapping[str, Path]
    matched_paths: Mapping[str, Path]


def load_loop_length(manifest_path: Path) -> float:
    """从正式重算 manifest 读取闭环长度。"""
    value = float(
        json.loads(manifest_path.read_text(encoding="utf-8"))["loop_length_m"]
    )
    if not np.isfinite(value) or value <= 0.0:
        raise InputConsistencyError(
            f"invalid loop_length_m in {manifest_path}: {value}"
        )
    return value


def _raise_mismatch(
    vehicle: str,
    signed_path: Path,
    matched_path: Path,
    row: int,
    field: str,
    left: object,
    right: object,
) -> None:
    raise InputConsistencyError(
        f"{vehicle}: {signed_path} vs {matched_path}, row {row + 1}, "
        f"field {field}: signed={left!r}, matched={right!r}"
    )


def validate_vehicle_sources(
    signed: pd.DataFrame,
    matched: pd.DataFrame,
    vehicle: str,
    signed_path: Path,
    matched_path: Path,
    loop_length_m: float,
) -> None:
    """逐行核对一辆车的 signed 与正式 matched 表。"""
    if len(signed) != len(matched):
        raise InputConsistencyError(
            f"{vehicle}: row count mismatch: {signed_path}={len(signed)}, "
            f"{matched_path}={len(matched)}"
        )

    signed_time = pd.to_datetime(signed["time_gp_s"])
    matched_time = pd.to_datetime(matched["time"])
    if signed_time.duplicated().any() or not signed_time.is_monotonic_increasing:
        raise InputConsistencyError(
            f"{vehicle}: signed timestamps must be unique and strictly increasing"
        )
    if matched_time.duplicated().any() or not matched_time.is_monotonic_increasing:
        raise InputConsistencyError(
            f"{vehicle}: matched timestamps must be unique and strictly increasing"
        )

    time_bad = np.flatnonzero(
        signed_time.to_numpy(dtype="datetime64[ns]")
        != matched_time.to_numpy(dtype="datetime64[ns]")
    )
    if len(time_bad):
        row = int(time_bad[0])
        _raise_mismatch(
            vehicle,
            signed_path,
            matched_path,
            row,
            "time",
            signed_time.iloc[row],
            matched_time.iloc[row],
        )

    for field in ("official_station_m", "distance_m"):
        left = signed[field].to_numpy(dtype=float)
        right = matched[field].to_numpy(dtype=float)
        bad = np.flatnonzero(
            ~np.isclose(
                left, right, rtol=0.0, atol=FLOAT_ATOL, equal_nan=False
            )
        )
        if len(bad):
            row = int(bad[0])
            _raise_mismatch(
                vehicle,
                signed_path,
                matched_path,
                row,
                field,
                left[row],
                right[row],
            )

    signed_value = signed["signed_cross_track_m"].to_numpy(dtype=float)
    distance = signed["distance_m"].to_numpy(dtype=float)
    magnitude_bad = np.flatnonzero(
        ~np.isclose(
            np.abs(signed_value),
            distance,
            rtol=0.0,
            atol=FLOAT_ATOL,
            equal_nan=False,
        )
    )
    if len(magnitude_bad):
        row = int(magnitude_bad[0])
        _raise_mismatch(
            vehicle,
            signed_path,
            matched_path,
            row,
            "signed_cross_track_m",
            signed_value[row],
            distance[row],
        )

    station = signed["official_station_m"].to_numpy(dtype=float)
    station_bad = np.flatnonzero(
        ~np.isfinite(station)
        | (station < 0.0)
        | (station > float(loop_length_m))
    )
    if len(station_bad):
        row = int(station_bad[0])
        raise InputConsistencyError(
            f"{vehicle}: {signed_path}, row {row + 1}, field "
            f"official_station_m outside [0, {loop_length_m}]: {station[row]!r}"
        )


def build_bin_edges(
    loop_length_m: float, bin_width_m: float = 50.0
) -> np.ndarray:
    """构造从 0 到闭环终点的完整里程分箱边界。"""
    if (
        not np.isfinite(loop_length_m)
        or loop_length_m <= 0.0
        or not np.isfinite(bin_width_m)
        or bin_width_m <= 0.0
    ):
        raise ValueError("loop length and bin width must be positive")
    starts = np.arange(0.0, loop_length_m, bin_width_m, dtype=float)
    return np.append(starts, float(loop_length_m))


def _dominant_sign(median: float) -> int:
    if not np.isfinite(median) or abs(median) <= 0.05:
        return 0
    return 1 if median > 0.0 else -1


def summarize_vehicle_bins(
    frames: Mapping[str, pd.DataFrame], edges: np.ndarray
) -> pd.DataFrame:
    """按车输出所有正式里程分箱的 signed 统计。"""
    rows = []
    for vehicle in VEHICLES:
        frame = frames[vehicle]
        station = frame["official_station_m"].to_numpy(dtype=float)
        signed = frame["signed_cross_track_m"].to_numpy(dtype=float)
        bin_index = np.searchsorted(edges, station, side="right") - 1
        bin_index = np.clip(bin_index, 0, len(edges) - 2)
        for index in range(len(edges) - 1):
            values = signed[bin_index == index]
            count = int(len(values))
            median = float(np.median(values)) if count else np.nan
            sign = _dominant_sign(median)
            positive_ratio = (
                float(np.mean(values > 0.0)) if count else np.nan
            )
            negative_ratio = (
                float(np.mean(values < 0.0)) if count else np.nan
            )
            rows.append(
                {
                    "vehicle": vehicle,
                    "mileage_bin_start": float(edges[index]),
                    "mileage_bin_end": float(edges[index + 1]),
                    "count": count,
                    "median": median,
                    "p25": (
                        float(np.quantile(values, 0.25))
                        if count
                        else np.nan
                    ),
                    "p75": (
                        float(np.quantile(values, 0.75))
                        if count
                        else np.nan
                    ),
                    "mean": float(np.mean(values)) if count else np.nan,
                    "positive_ratio": positive_ratio,
                    "negative_ratio": negative_ratio,
                    "dominant_sign": sign if count else np.nan,
                    "dominant_sign_ratio": (
                        positive_ratio
                        if sign == 1
                        else negative_ratio
                        if sign == -1
                        else np.nan
                    ),
                }
            )
    return pd.DataFrame(rows)


def build_candidate_bins(
    binned: pd.DataFrame,
    min_count: int = 5,
    sign_ratio: float = 0.75,
) -> pd.DataFrame:
    """按三车共同符号、同号率和全部有效箱 Q75 筛选候选箱。"""
    aliases = {"主站": "base", "从站1": "rover1", "从站2": "rover2"}
    rows = []
    for start, group in binned.groupby("mileage_bin_start", sort=True):
        by_vehicle = group.set_index("vehicle")
        row = {
            "mileage_bin_start": float(start),
            "mileage_bin_end": float(group["mileage_bin_end"].iloc[0]),
        }
        medians = []
        signs = []
        for vehicle, alias in aliases.items():
            source = by_vehicle.loc[vehicle]
            count = int(source["count"])
            median = float(source["median"])
            sign = (
                int(source["dominant_sign"])
                if pd.notna(source["dominant_sign"])
                else 0
            )
            row[f"{alias}_count"] = count
            row[f"{alias}_median"] = median
            medians.append(median)
            signs.append(sign)

        common_sign = signs[0] if signs[0] != 0 and signs.count(signs[0]) == 3 else 0
        row["common_sign"] = common_sign
        for vehicle, alias in aliases.items():
            source = by_vehicle.loc[vehicle]
            row[f"{alias}_same_sign_ratio"] = (
                float(source["dominant_sign_ratio"])
                if common_sign
                else np.nan
            )
        row["cross_vehicle_typical_bias"] = float(
            np.median(np.abs(medians))
        )
        rows.append(row)

    result = pd.DataFrame(rows)
    count_columns = ["base_count", "rover1_count", "rover2_count"]
    ratio_columns = [
        "base_same_sign_ratio",
        "rover1_same_sign_ratio",
        "rover2_same_sign_ratio",
    ]
    valid = result[count_columns].ge(int(min_count)).all(axis=1)
    if not valid.any():
        raise ValueError("no mileage bin has at least min_count epochs for all vehicles")
    q75 = float(
        result.loc[valid, "cross_vehicle_typical_bias"].quantile(0.75)
    )
    result["Q75_bias"] = q75
    result["candidate_bin"] = (
        valid
        & result["common_sign"].ne(0)
        & result[ratio_columns].ge(float(sign_ratio)).all(axis=1)
        & result["cross_vehicle_typical_bias"].ge(q75)
    )
    return result


def _linear_overlap(
    start: float, end: float, region: tuple[float, float]
) -> float:
    return max(0.0, min(end, region[1]) - max(start, region[0]))


def merge_candidate_intervals(
    candidate_bins: pd.DataFrame,
    loop_length_m: float,
    upper_half: tuple[float, float],
) -> pd.DataFrame:
    """合并恒定共同符号的连续候选箱，并处理闭环 0/L 相邻性。"""
    candidate_bins = candidate_bins.reset_index(drop=True)
    runs: list[list[int]] = []
    current: list[int] = []
    current_sign = 0
    for index, row in candidate_bins.iterrows():
        flag = bool(row["candidate_bin"])
        sign = int(row["common_sign"])
        if flag and (not current or sign == current_sign):
            current.append(index)
            current_sign = sign
        else:
            if current:
                runs.append(current)
            current = [index] if flag else []
            current_sign = sign if flag else 0
    if current:
        runs.append(current)

    last_index = len(candidate_bins) - 1
    if (
        len(runs) >= 2
        and runs[0][0] == 0
        and runs[-1][-1] == last_index
        and int(candidate_bins.iloc[runs[0][0]]["common_sign"])
        == int(candidate_bins.iloc[runs[-1][0]]["common_sign"])
    ):
        circular = runs[-1] + runs[0]
        runs = [circular] + runs[1:-1]

    rows = []
    for run in runs:
        if len(run) < 2:
            continue
        selected = candidate_bins.iloc[run]
        crosses = bool(np.any(np.diff(run) < 0))
        start = float(selected.iloc[0]["mileage_bin_start"])
        end = float(selected.iloc[-1]["mileage_bin_end"])
        pieces = (
            [(start, float(loop_length_m)), (0.0, end)]
            if crosses
            else [(start, end)]
        )
        length = sum(piece_end - piece_start for piece_start, piece_end in pieces)
        overlap = sum(
            _linear_overlap(piece_start, piece_end, upper_half)
            for piece_start, piece_end in pieces
        )
        rows.append(
            {
                "interval_id": f"C{len(rows) + 1:02d}",
                "start_mileage": start,
                "end_mileage": end,
                "number_of_bins": int(len(run)),
                "common_sign": int(selected["common_sign"].iloc[0]),
                "median_typical_bias": float(
                    selected["cross_vehicle_typical_bias"].median()
                ),
                "max_typical_bias": float(
                    selected["cross_vehicle_typical_bias"].max()
                ),
                "crosses_loop_origin": crosses,
                "overlap_upper_half_m": float(overlap),
                "overlap_upper_half_ratio": float(overlap / length),
            }
        )

    return pd.DataFrame(
        rows,
        columns=[
            "interval_id",
            "start_mileage",
            "end_mileage",
            "number_of_bins",
            "common_sign",
            "median_typical_bias",
            "max_typical_bias",
            "crosses_loop_origin",
            "overlap_upper_half_m",
            "overlap_upper_half_ratio",
        ],
    )


def derive_upper_half_station_range(
    track: object,
    expected_rounded: Optional[tuple[float, float]] = (2280.0, 6380.0),
) -> tuple[float, float]:
    """由电子地图 Northing 中线交点独立推导几何上半环里程。"""
    northing = np.asarray(track.northing_m, dtype=float)
    station_values = np.asarray(track.station_m, dtype=float)
    midline = (float(northing.min()) + float(northing.max())) / 2.0
    entries = []
    exits = []
    for index in range(len(station_values) - 1):
        n0 = float(northing[index])
        n1 = float(northing[index + 1])
        if n0 < midline <= n1 or n0 >= midline > n1:
            fraction = (midline - n0) / (n1 - n0)
            station = float(
                station_values[index]
                + fraction * (station_values[index + 1] - station_values[index])
            )
            if n0 < midline <= n1:
                entries.append(station)
            else:
                exits.append(station)
    if len(entries) != 1 or len(exits) != 1 or entries[0] >= exits[0]:
        raise InputConsistencyError(
            "expected one non-circular upper-half interval, "
            f"got entries={entries}, exits={exits}"
        )
    derived = (entries[0], exits[0])
    if expected_rounded is None:
        return derived
    rounded = tuple(float(round(value / 10.0) * 10.0) for value in derived)
    if rounded != expected_rounded:
        raise InputConsistencyError(
            f"derived upper half {derived} rounds to {rounded}, "
            f"expected {expected_rounded}"
        )
    return expected_rounded


def summarize_regions(
    frames: Mapping[str, pd.DataFrame],
    loop_length_m: float,
    upper_half: tuple[float, float] = (2280.0, 6380.0),
) -> pd.DataFrame:
    """分别汇总几何上半环与其余环段的逐车 signed 统计。"""
    if upper_half[0] < 0.0 or upper_half[1] > loop_length_m:
        raise ValueError("upper-half range must be inside the formal loop")
    rows = []
    for vehicle, frame in frames.items():
        station = frame["official_station_m"].to_numpy(dtype=float)
        upper_mask = (station >= upper_half[0]) & (station <= upper_half[1])
        for region, mask in (("上半环", upper_mask), ("其余环段", ~upper_mask)):
            values = frame.loc[mask, "signed_cross_track_m"].to_numpy(
                dtype=float
            )
            if not len(values):
                raise ValueError(f"{vehicle} has no epochs in {region}")
            median = float(np.median(values))
            sign = _dominant_sign(median)
            positive_ratio = float(np.mean(values > 0.0))
            negative_ratio = float(np.mean(values < 0.0))
            absolute = np.abs(values)
            rows.append(
                {
                    "vehicle": vehicle,
                    "region": region,
                    "N": int(len(values)),
                    "signed_mean": float(np.mean(values)),
                    "signed_median": median,
                    "positive_ratio": positive_ratio,
                    "negative_ratio": negative_ratio,
                    "dominant_sign": sign,
                    "dominant_sign_ratio": (
                        positive_ratio
                        if sign == 1
                        else negative_ratio
                        if sign == -1
                        else np.nan
                    ),
                    "abs_gt_5m_count": int(np.sum(absolute > 5.0)),
                    "abs_gt_5m_ratio": float(np.mean(absolute > 5.0)),
                    "abs_signed_median": float(np.median(absolute)),
                    "abs_signed_p95": float(np.quantile(absolute, 0.95)),
                }
            )
    return pd.DataFrame(rows)
