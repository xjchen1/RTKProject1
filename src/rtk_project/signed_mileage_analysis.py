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
