"""按正式累计里程分析三车有符号垂直轨道方向误差。"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Mapping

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
