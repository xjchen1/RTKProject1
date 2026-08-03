from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class AnomalyRules:
    distance_threshold_m: float = 5.0
    merge_gap_s: float = 3.0
    persistent_duration_s: float = 10.0


ANOMALY_COLUMNS = [
    "对象",
    "异常类型",
    "开始时间",
    "结束时间",
    "异常历元数",
    "区段历元数",
    "持续时间_s",
    "距离均值_m",
    "距离P95_m",
    "距离Max_m",
]

VEHICLES = ["主站", "从站1", "从站2"]
ANOMALY_SUMMARY_COLUMNS = [
    "对象",
    "短时异常段数",
    "持续异常段数",
    "异常区段历元数",
    "最大垂直股道距离_m",
]


def detect_anomaly_segments(
    vehicle: str,
    matched: pd.DataFrame,
    rules: AnomalyRules = AnomalyRules(),
) -> pd.DataFrame:
    """Detect and summarize merged high-distance anomaly intervals."""
    if "distance_m" not in matched.columns:
        raise ValueError("matched must contain distance_m")
    if not isinstance(matched.index, pd.DatetimeIndex) or matched.index.hasnans:
        raise ValueError("matched index must be a NaT-free DatetimeIndex")

    ordered = matched.sort_index()
    distances = pd.to_numeric(ordered["distance_m"], errors="coerce")
    high_times = pd.DatetimeIndex(ordered.index[distances > rules.distance_threshold_m])
    if high_times.empty:
        return pd.DataFrame(columns=ANOMALY_COLUMNS)

    groups: list[list[pd.Timestamp]] = [[pd.Timestamp(high_times[0])]]
    for raw_time in high_times[1:]:
        timestamp = pd.Timestamp(raw_time)
        gap_s = (timestamp - groups[-1][-1]).total_seconds()
        if gap_s <= rules.merge_gap_s:
            groups[-1].append(timestamp)
        else:
            groups.append([timestamp])

    rows = []
    for group in groups:
        start, end = group[0], group[-1]
        duration_s = float((end - start).total_seconds())
        window = ordered.loc[start:end]
        window_distances = pd.to_numeric(window["distance_m"], errors="coerce").dropna()
        rows.append(
            {
                "对象": vehicle,
                "异常类型": "持续异常段" if duration_s > rules.persistent_duration_s else "短时异常段",
                "开始时间": start,
                "结束时间": end,
                "异常历元数": len(group),
                "区段历元数": int(len(window)),
                "持续时间_s": duration_s,
                "距离均值_m": float(window_distances.mean()),
                "距离P95_m": float(np.percentile(window_distances, 95)),
                "距离Max_m": float(window_distances.max()),
            }
        )

    return pd.DataFrame(rows, columns=ANOMALY_COLUMNS)


def anomaly_mask(index: pd.Index, segments: pd.DataFrame) -> pd.Series:
    """Return a mask covering every timestamp in each anomaly interval."""
    timestamps = pd.DatetimeIndex(index)
    mask = pd.Series(False, index=index)
    for _, row in segments.iterrows():
        start = pd.Timestamp(row["开始时间"])
        end = pd.Timestamp(row["结束时间"])
        mask.loc[(timestamps >= start) & (timestamps <= end)] = True
    return mask


def summarize_anomaly_segments(detail: pd.DataFrame) -> pd.DataFrame:
    """Summarize detected anomaly intervals for every experiment vehicle."""
    rows = []
    for vehicle in VEHICLES:
        vehicle_detail = detail[detail["对象"] == vehicle]
        rows.append(
            {
                "对象": vehicle,
                "短时异常段数": int((vehicle_detail["异常类型"] == "短时异常段").sum()),
                "持续异常段数": int((vehicle_detail["异常类型"] == "持续异常段").sum()),
                "异常区段历元数": int(vehicle_detail["区段历元数"].sum()),
                "最大垂直股道距离_m": float(vehicle_detail["距离Max_m"].max()),
            }
        )
    return pd.DataFrame(rows, columns=ANOMALY_SUMMARY_COLUMNS)


def persistent_intervals_by_vehicle(
    detail: pd.DataFrame,
) -> dict[str, list[tuple[pd.Timestamp, pd.Timestamp]]]:
    """Return ordered persistent anomaly intervals for every experiment vehicle."""
    intervals = {vehicle: [] for vehicle in VEHICLES}
    persistent = detail[detail["异常类型"] == "持续异常段"].sort_values(
        ["对象", "开始时间", "结束时间"]
    )
    for _, row in persistent.iterrows():
        vehicle = row["对象"]
        if vehicle in intervals:
            intervals[vehicle].append(
                (pd.Timestamp(row["开始时间"]), pd.Timestamp(row["结束时间"]))
            )
    return intervals
