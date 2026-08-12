"""分析地图匹配异常、定位连续性和指定坐标段的重复通过情况。

核心流程先以点到固定中心线距离识别异常历元，再按时间间隔合并成区段；
随后可结合 RINEX 观测、定位解时间轴和空间走廊判断异常是否持续、是否伴随
数据中断，以及多车多圈是否可重复。函数只返回表格，不直接生成报告图片。
"""

from __future__ import annotations

from dataclasses import dataclass
import warnings

import numpy as np
import pandas as pd


# ============================== 常用调整区 ==============================
# 实际坐标段中定位解最大中断为 26 秒；额外留 9 秒余量可让一次中断通过仍被
# 识别为同次访问，又不会把相隔很久的两次访问错误配成同一次通过。
MAX_VISIT_GAP_S = 35.0


@dataclass(frozen=True)
class AnomalyRules:
    """异常区段判定阈值，距离单位为米、时间单位为秒。

    高于 ``distance_threshold_m`` 的历元视为异常；相邻异常间隔不超过
    ``merge_gap_s`` 时合并。合并段首尾时长严格大于
    ``persistent_duration_s`` 才标为“持续异常段”。
    """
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
RINEX_SUMMARY_COLUMNS = [
    "observed_sats",
    "satellite_count",
    "gps_count",
    "glo_count",
    "bds_count",
    "snr_median_dbhz",
    "snr_p10_dbhz",
    "gps_l1_doppler_usable_count",
]
CONTINUITY_METRIC_COLUMNS = [
    "请求窗口开始",
    "请求窗口结束",
    "有效窗口开始",
    "有效窗口结束",
    "名义采样间隔_s",
    "理论历元数",
    "实际历元数",
    "完整率_pct",
    "缺失历元数",
    "最大时间间隔_s",
    "中断次数",
]
CONTINUITY_DIAGNOSIS_COLUMNS = [
    "对象",
    "异常类型",
    "异常开始",
    "异常结束",
    *[f"RINEX_{column}" for column in CONTINUITY_METRIC_COLUMNS],
    *[f"定位解_{column}" for column in CONTINUITY_METRIC_COLUMNS],
    "连续性结论",
]
COORDINATE_PASS_COLUMNS = [
    "对象",
    "圈次",
    "进入时间",
    "离开时间",
    "通过时长_s",
    "通过历元数",
    "走廊内有效历元数",
    "定位解最大间隔_s",
    "是否定位解中断",
    "起点最近距离_m",
    "终点最近距离_m",
    "是否完整通过坐标段",
]


def detect_anomaly_segments(
    vehicle: str,
    matched: pd.DataFrame,
    rules: AnomalyRules = AnomalyRules(),
) -> pd.DataFrame:
    """识别并汇总某辆车的高距离异常区段。

    输入必须以无 NaT 的时间索引，并包含米制 ``distance_m``。区段统计窗口
    覆盖首末异常历元之间的所有记录，因此“异常历元数”可能小于“区段历元数”。
    没有异常时返回带固定列名的空表。
    """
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
    """把所有异常区段首尾之间的时间标为 True，返回与输入索引对齐的掩码。"""
    timestamps = pd.DatetimeIndex(index)
    mask = pd.Series(False, index=index)
    for _, row in segments.iterrows():
        start = pd.Timestamp(row["开始时间"])
        end = pd.Timestamp(row["结束时间"])
        mask.loc[(timestamps >= start) & (timestamps <= end)] = True
    return mask


def summarize_anomaly_segments(detail: pd.DataFrame) -> pd.DataFrame:
    """按固定的主站、从站1、从站2顺序汇总异常段数和最大距离。"""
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
    """返回每辆车按时间排序的持续异常区间；没有异常的车辆仍保留空列表。"""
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


def _local_xy(lon, lat, reference_lon, reference_lat):
    """将小范围经纬度近似为参考点局部东/北坐标（米）。"""
    radius_m = 6371008.8
    lon_values = np.asarray(lon, dtype=float)
    lat_values = np.asarray(lat, dtype=float)
    if lon_values.shape != lat_values.shape:
        raise ValueError("lon and lat must have the same shape")
    x = (
        np.radians(lon_values - float(reference_lon))
        * radius_m
        * np.cos(np.radians(float(reference_lat)))
    )
    y = np.radians(lat_values - float(reference_lat)) * radius_m
    return x, y


def coordinate_corridor_mask(
    lon,
    lat,
    start_lonlat,
    end_lonlat,
    lateral_buffer_m: float = 20.0,
    endpoint_extension_m: float = 10.0,
):
    """判断点是否落在两个端点形成的有限缓冲走廊内。

    横向距离不超过 ``lateral_buffer_m``，纵向范围允许在两端各外延
    ``endpoint_extension_m``。两端必须有限且不重合。
    """
    lateral_buffer_m = _positive_finite("lateral_buffer_m", lateral_buffer_m)
    endpoint_extension_m = _positive_finite(
        "endpoint_extension_m", endpoint_extension_m
    )
    reference_lon = (float(start_lonlat[0]) + float(end_lonlat[0])) / 2.0
    reference_lat = (float(start_lonlat[1]) + float(end_lonlat[1])) / 2.0
    px, py = _local_xy(lon, lat, reference_lon, reference_lat)
    start_x, start_y = _local_xy(
        [start_lonlat[0]], [start_lonlat[1]], reference_lon, reference_lat
    )
    end_x, end_y = _local_xy(
        [end_lonlat[0]], [end_lonlat[1]], reference_lon, reference_lat
    )
    vx = float(end_x[0] - start_x[0])
    vy = float(end_y[0] - start_y[0])
    length_m = float(np.hypot(vx, vy))
    if not np.isfinite(length_m) or length_m <= 0:
        raise ValueError("coordinate segment endpoints must be finite and distinct")
    along_m = ((px - start_x[0]) * vx + (py - start_y[0]) * vy) / length_m
    cross_m = np.abs((px - start_x[0]) * vy - (py - start_y[0]) * vx) / length_m
    finite = np.isfinite(px) & np.isfinite(py)
    return (
        finite
        & (cross_m <= lateral_buffer_m + 1e-9)
        & (along_m >= -endpoint_extension_m)
        & (along_m <= length_m + endpoint_extension_m)
    )


def _endpoint_distance_m(lon, lat, endpoint):
    """计算各经纬度点到指定端点的局部水平距离（米）。"""
    x, y = _local_xy(lon, lat, endpoint[0], endpoint[1])
    return np.hypot(x, y)


def _positive_finite(name: str, value) -> float:
    """把阈值转为 float，并确保其为正有限数。"""
    numeric = float(value)
    if not np.isfinite(numeric) or numeric <= 0:
        raise ValueError(f"{name} must be a positive finite number")
    return numeric


def find_coordinate_segment_passes(
    vehicle: str,
    trajectory: pd.DataFrame,
    lap_windows,
    start_lonlat,
    end_lonlat,
    endpoint_tolerance_m: float = 30.0,
    lateral_buffer_m: float = 20.0,
    endpoint_extension_m: float = 10.0,
    maximum_visit_gap_s: float = MAX_VISIT_GAP_S,
    maximum_passage_duration_s: float = 120.0,
    minimum_partial_progress_fraction: float = 0.25,
) -> pd.DataFrame:
    """在每个圈次窗口内寻找一次坐标走廊通过。

    起终点候选只能在同一次空间访问中、且通过时长不超过
    ``maximum_passage_duration_s`` 时配对，防止把两次访问的端点拼接起来。
    最后一圈若恰因定位中断而结束，可在至少两个历元且已完成指定比例进度时
    保留为“不完整通过”。返回通过时段、最大定位间隔及端点距离等固定列。
    """
    if not {"lon", "lat"}.issubset(trajectory.columns):
        raise ValueError("trajectory must contain lon and lat columns")
    if not isinstance(trajectory.index, pd.DatetimeIndex) or trajectory.index.hasnans:
        raise ValueError("trajectory index must be a NaT-free DatetimeIndex")
    endpoint_tolerance_m = _positive_finite(
        "endpoint_tolerance_m", endpoint_tolerance_m
    )
    lateral_buffer_m = _positive_finite("lateral_buffer_m", lateral_buffer_m)
    endpoint_extension_m = _positive_finite(
        "endpoint_extension_m", endpoint_extension_m
    )
    maximum_visit_gap_s = _positive_finite(
        "maximum_visit_gap_s", maximum_visit_gap_s
    )
    maximum_passage_duration_s = _positive_finite(
        "maximum_passage_duration_s", maximum_passage_duration_s
    )
    minimum_partial_progress_fraction = float(minimum_partial_progress_fraction)
    if (
        not np.isfinite(minimum_partial_progress_fraction)
        or not 0 < minimum_partial_progress_fraction < 1
    ):
        raise ValueError(
            "minimum_partial_progress_fraction must be a finite fraction between 0 and 1"
        )

    # Validate the segment even when the trajectory or lap list is empty.
    coordinate_corridor_mask(
        [],
        [],
        start_lonlat,
        end_lonlat,
        lateral_buffer_m=lateral_buffer_m,
        endpoint_extension_m=endpoint_extension_m,
    )
    ordered = trajectory.sort_index()
    ordered = ordered[~ordered.index.duplicated(keep="last")]
    rows = []
    for lap, raw_window_start, raw_window_end in lap_windows:
        window_start = pd.Timestamp(raw_window_start)
        window_end = pd.Timestamp(raw_window_end)
        if window_end < window_start:
            raise ValueError("lap window end must not be earlier than start")
        window = ordered.loc[window_start:window_end]
        if len(window) < 2:
            continue

        lon = pd.to_numeric(window["lon"], errors="coerce").to_numpy(dtype=float)
        lat = pd.to_numeric(window["lat"], errors="coerce").to_numpy(dtype=float)
        corridor = coordinate_corridor_mask(
            lon,
            lat,
            start_lonlat,
            end_lonlat,
            lateral_buffer_m=lateral_buffer_m,
            endpoint_extension_m=endpoint_extension_m,
        )
        start_distance = _endpoint_distance_m(lon, lat, start_lonlat)
        end_distance = _endpoint_distance_m(lon, lat, end_lonlat)
        endpoint_zone = coordinate_corridor_mask(
            lon,
            lat,
            start_lonlat,
            end_lonlat,
            lateral_buffer_m=lateral_buffer_m,
            endpoint_extension_m=endpoint_tolerance_m,
        )
        start_candidates = np.flatnonzero(
            endpoint_zone & (start_distance <= endpoint_tolerance_m)
        )
        end_candidates = np.flatnonzero(
            endpoint_zone & (end_distance <= endpoint_tolerance_m)
        )
        visit_mask = corridor.copy()
        visit_mask[start_candidates] = True
        visit_mask[end_candidates] = True

        # A corridor visit is a run of adjacent observed positions that are
        # either inside the finite corridor or within the explicit 30 m endpoint
        # tolerance. Missing solution epochs up to 35 seconds keep one visit
        # together; any observed point outside that spatial mask or a larger
        # time gap starts a new visit. Endpoints are never paired across visits.
        visits: list[np.ndarray] = []
        current_visit: list[int] = []
        previous_pos = None
        for raw_pos in np.flatnonzero(visit_mask):
            pos = int(raw_pos)
            time_gap_s = (
                (pd.Timestamp(window.index[pos]) - pd.Timestamp(window.index[previous_pos])).total_seconds()
                if previous_pos is not None
                else 0.0
            )
            if previous_pos is None or (
                pos == previous_pos + 1 and time_gap_s <= maximum_visit_gap_s
            ):
                current_visit.append(pos)
            else:
                visits.append(np.asarray(current_visit, dtype=int))
                current_visit = [pos]
            previous_pos = pos
        if current_visit:
            visits.append(np.asarray(current_visit, dtype=int))

        candidate_pairs = []
        for visit in visits:
            visit_start_candidates = np.intersect1d(start_candidates, visit, assume_unique=True)
            visit_end_candidates = np.intersect1d(end_candidates, visit, assume_unique=True)
            for start_pos in visit_start_candidates:
                for end_pos in visit_end_candidates:
                    if start_pos == end_pos:
                        continue
                    duration_s = abs(
                        (
                            pd.Timestamp(window.index[end_pos])
                            - pd.Timestamp(window.index[start_pos])
                        ).total_seconds()
                    )
                    if duration_s > maximum_passage_duration_s:
                        continue
                    candidate_pairs.append(
                        (
                            float(start_distance[start_pos] + end_distance[end_pos]),
                            duration_s,
                            min(
                                pd.Timestamp(window.index[start_pos]),
                                pd.Timestamp(window.index[end_pos]),
                            ),
                            int(start_pos),
                            int(end_pos),
                        )
                    )
        complete = bool(candidate_pairs)
        if complete:
            _, _, _, start_pos, end_pos = min(candidate_pairs)
        else:
            # A final lap can end while an interrupted solution is still inside
            # the candidate segment. Retain it only when at least two epochs
            # demonstrate substantial progress from one endpoint toward the
            # other; merely approaching one endpoint is not a passage.
            partial_pairs = []
            segment_length_m = float(
                _endpoint_distance_m(
                    [end_lonlat[0]], [end_lonlat[1]], start_lonlat
                )[0]
            )
            minimum_progress_m = segment_length_m * minimum_partial_progress_fraction
            terminal_visit = visits[-1] if visits else np.asarray([], dtype=int)
            terminal_visit_is_track_end = bool(
                len(terminal_visit)
                and terminal_visit[-1] == len(window) - 1
                and len(ordered)
                and pd.Timestamp(window.index[-1]) == pd.Timestamp(ordered.index[-1])
            )
            for visit in [terminal_visit] if terminal_visit_is_track_end else []:
                visit_start_candidates = np.intersect1d(start_candidates, visit, assume_unique=True)
                visit_end_candidates = np.intersect1d(end_candidates, visit, assume_unique=True)
                for near_pos in visit_start_candidates:
                    later = visit[visit > near_pos]
                    if len(later):
                        target_pos = int(later[np.argmin(end_distance[later])])
                        progress_m = float(end_distance[near_pos] - end_distance[target_pos])
                        if progress_m >= minimum_progress_m:
                            partial_pairs.append(
                                (float(start_distance[near_pos]), near_pos, target_pos)
                            )
                for near_pos in visit_end_candidates:
                    later = visit[visit > near_pos]
                    if len(later):
                        target_pos = int(later[np.argmin(start_distance[later])])
                        progress_m = float(start_distance[near_pos] - start_distance[target_pos])
                        if progress_m >= minimum_progress_m:
                            partial_pairs.append(
                                (float(end_distance[near_pos]), near_pos, target_pos)
                            )
            if not partial_pairs:
                continue
            _, first_endpoint_pos, progressed_pos = min(partial_pairs)
            if first_endpoint_pos in start_candidates:
                start_pos, end_pos = int(first_endpoint_pos), int(progressed_pos)
            else:
                start_pos, end_pos = int(progressed_pos), int(first_endpoint_pos)
        first_pos, last_pos = sorted((start_pos, end_pos))
        crossing = window.iloc[first_pos : last_pos + 1]
        crossing_corridor = corridor[first_pos : last_pos + 1]
        enter = pd.Timestamp(crossing.index[0])
        leave = pd.Timestamp(crossing.index[-1])
        diffs = crossing.index.to_series().diff().dt.total_seconds().dropna()
        max_gap_s = float(diffs.max()) if len(diffs) else 0.0
        rows.append(
            {
                "对象": vehicle,
                "圈次": int(lap),
                "进入时间": enter,
                "离开时间": leave,
                "通过时长_s": float((leave - enter).total_seconds()),
                "通过历元数": int(len(crossing)),
                "走廊内有效历元数": int(np.sum(crossing_corridor)),
                "定位解最大间隔_s": max_gap_s,
                "是否定位解中断": bool(max_gap_s > 2.0),
                "起点最近距离_m": float(start_distance[start_pos]),
                "终点最近距离_m": float(end_distance[end_pos]),
                "是否完整通过坐标段": complete,
            }
        )
    return pd.DataFrame(rows, columns=COORDINATE_PASS_COLUMNS)


def continuity_metrics(
    times,
    start,
    end,
    nominal_interval_s: float | None = None,
) -> dict[str, object]:
    """计算请求时间窗内的历元连续性。

    理论历元数覆盖完整请求窗口，所以边界缺测会降低完整率；“中断次数”只由
    实际相邻历元间隔超过名义间隔判断。未指定名义采样间隔时使用全序列时间差
    中位数，单位为秒。
    """
    requested_start = pd.Timestamp(start)
    requested_end = pd.Timestamp(end)
    if requested_end < requested_start:
        raise ValueError("end must not be earlier than start")

    timestamps = pd.DatetimeIndex(times).dropna().sort_values().unique()
    if nominal_interval_s is None:
        source_diffs = pd.Series(timestamps).diff().dt.total_seconds().dropna()
        nominal_interval_s = float(source_diffs.median()) if len(source_diffs) else 1.0
    nominal_interval_s = float(nominal_interval_s)
    if not np.isfinite(nominal_interval_s) or nominal_interval_s <= 0:
        raise ValueError("nominal_interval_s must be a positive finite number")

    effective_start = requested_start
    effective_end = requested_end
    window = timestamps[(timestamps >= requested_start) & (timestamps <= requested_end)]
    span_s = (requested_end - requested_start).total_seconds()
    expected = int(np.floor(span_s / nominal_interval_s + 1e-9)) + 1

    diffs = pd.Series(window).diff().dt.total_seconds().dropna()
    break_threshold_s = max(2.0, nominal_interval_s * 1.5)
    interruption_count = int((diffs > break_threshold_s).sum())

    actual = int(len(window))
    missing = max(expected - actual, 0)
    return {
        "请求窗口开始": requested_start,
        "请求窗口结束": requested_end,
        "有效窗口开始": effective_start,
        "有效窗口结束": effective_end,
        "名义采样间隔_s": nominal_interval_s,
        "理论历元数": expected,
        "实际历元数": actual,
        "完整率_pct": float(min(actual / expected * 100.0, 100.0)) if expected else np.nan,
        "缺失历元数": missing,
        "最大时间间隔_s": float(diffs.max()) if len(diffs) else 0.0,
        "中断次数": interruption_count,
    }


def diagnose_continuity_windows(
    anomaly_detail: pd.DataFrame,
    rinex_epoch_summary_by_vehicle: dict[str, pd.DataFrame],
    solution_times_by_vehicle: dict[str, pd.DatetimeIndex | pd.DataFrame],
    padding_s: float = 30,
) -> pd.DataFrame:
    """Diagnose RINEX observations and positioning solutions independently."""
    rows = []
    for _, segment in anomaly_detail.iterrows():
        vehicle = segment["对象"]
        anomaly_start = pd.Timestamp(segment["开始时间"])
        anomaly_end = pd.Timestamp(segment["结束时间"])
        start = anomaly_start - pd.Timedelta(seconds=padding_s)
        end = anomaly_end + pd.Timedelta(seconds=padding_s)
        rinex_frame = rinex_epoch_summary_by_vehicle[vehicle]
        rinex = continuity_metrics(rinex_frame.index, start, end)
        solution_source = solution_times_by_vehicle[vehicle]
        solution_times = solution_source.index if isinstance(solution_source, pd.DataFrame) else solution_source
        solution = continuity_metrics(
            solution_times,
            start,
            end,
            rinex["名义采样间隔_s"],
        )
        rinex_broken = (
            rinex["实际历元数"] == 0
            or rinex["中断次数"] > 0
            or rinex["缺失历元数"] > 0
        )
        solution_broken = (
            solution["实际历元数"] == 0
            or solution["中断次数"] > 0
            or solution["缺失历元数"] > 0
        )
        if rinex_broken and solution_broken:
            conclusion = "RINEX与定位解均中断"
        elif rinex_broken:
            conclusion = "RINEX中断，但定位解连续"
        elif solution_broken:
            conclusion = "RINEX连续，但定位解中断"
        else:
            conclusion = "RINEX和定位解均连续"
        rows.append(
            {
                "对象": vehicle,
                "异常类型": segment["异常类型"],
                "异常开始": anomaly_start,
                "异常结束": anomaly_end,
                **{f"RINEX_{key}": value for key, value in rinex.items()},
                **{f"定位解_{key}": value for key, value in solution.items()},
                "连续性结论": conclusion,
            }
        )
    return pd.DataFrame(rows, columns=CONTINUITY_DIAGNOSIS_COLUMNS)


def build_rinex_epoch_summary(obs_path, start=None, end=None) -> pd.DataFrame:
    """读取 RINEX 观测并生成唯一、有序的逐历元质量摘要。

    可选时间窗必须同时提供起止值。卫星数按任一观测值存在计数；SNR 汇总所有
    S 类观测；GPS L1 多普勒可用要求 D1C/S1C 同时有限且 S1C≥30 dB-Hz。
    重复时间戳会合并为一个历元。
    """
    import georinex as gr

    if (start is None) != (end is None):
        raise ValueError("start and end must be provided together")
    tlim = None
    if start is not None:
        tlim = (pd.Timestamp(start).to_pydatetime(), pd.Timestamp(end).to_pydatetime())
    obs = gr.load(obs_path, tlim=tlim) if tlim is not None else gr.load(obs_path)
    if "time" not in obs.coords or "sv" not in obs.coords:
        raise ValueError("RINEX observations must contain time and sv coordinates")
    times = pd.DatetimeIndex(obs.time.values)
    if times.hasnans:
        raise ValueError("RINEX observations contain NaT epochs")
    satellites = np.asarray(obs.sv.values).astype(str)
    observation_values = np.asarray(
        obs.to_array(dim="variable").transpose("variable", "time", "sv").values,
        dtype=float,
    )
    present_mask = np.isfinite(observation_values).any(axis=0)
    snr_names = [name for name in obs.data_vars if name.startswith("S")]
    gps_mask = np.asarray([satellite.startswith("G") for satellite in satellites], dtype=bool)
    gps_present = present_mask & gps_mask[np.newaxis, :]
    glo_mask = np.asarray([satellite.startswith("R") for satellite in satellites], dtype=bool)
    bds_mask = np.asarray([satellite.startswith("C") for satellite in satellites], dtype=bool)

    if snr_names:
        snr_values = np.stack(
            [
                np.asarray(obs[name].transpose("time", "sv").values, dtype=float)
                for name in snr_names
            ],
            axis=1,
        ).reshape(len(times), -1)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=RuntimeWarning)
            snr_median = np.nanmedian(snr_values, axis=1)
            snr_p10 = np.nanpercentile(snr_values, 10, axis=1)
    else:
        snr_median = np.full(len(times), np.nan)
        snr_p10 = np.full(len(times), np.nan)

    if "D1C" in obs and "S1C" in obs:
        d1c = np.asarray(obs["D1C"].transpose("time", "sv").values, dtype=float)
        s1c = np.asarray(obs["S1C"].transpose("time", "sv").values, dtype=float)
        doppler_usable = (
            np.isfinite(d1c)
            & np.isfinite(s1c)
            & (s1c >= 30.0)
            & gps_mask[np.newaxis, :]
        ).sum(axis=1)
    else:
        doppler_usable = np.zeros(len(times), dtype=int)

    frame = pd.DataFrame(
        {
            "observed_sats": [tuple(satellites[mask].tolist()) for mask in present_mask],
            "satellite_count": present_mask.sum(axis=1).astype(int),
            "gps_count": gps_present.sum(axis=1).astype(int),
            "glo_count": (present_mask & glo_mask[np.newaxis, :]).sum(axis=1).astype(int),
            "bds_count": (present_mask & bds_mask[np.newaxis, :]).sum(axis=1).astype(int),
            "snr_median_dbhz": snr_median,
            "snr_p10_dbhz": snr_p10,
            "gps_l1_doppler_usable_count": doppler_usable.astype(int),
        },
        index=times,
    ).sort_index()
    if frame.index.has_duplicates:
        frame = _merge_duplicate_rinex_epochs(frame)
    return frame[RINEX_SUMMARY_COLUMNS]


def _merge_duplicate_rinex_epochs(frame: pd.DataFrame) -> pd.DataFrame:
    """合并重复 RINEX 历元：卫星取并集，SNR/多普勒采用保守汇总规则。"""
    rows = []
    for timestamp, group in frame.groupby(level=0, sort=True):
        observed_sats = tuple(sorted({sat for sats in group["observed_sats"] for sat in sats}))
        rows.append(
            {
                "time": timestamp,
                "observed_sats": observed_sats,
                "satellite_count": len(observed_sats),
                "gps_count": sum(sat.startswith("G") for sat in observed_sats),
                "glo_count": sum(sat.startswith("R") for sat in observed_sats),
                "bds_count": sum(sat.startswith("C") for sat in observed_sats),
                "snr_median_dbhz": float(group["snr_median_dbhz"].median()),
                "snr_p10_dbhz": float(group["snr_p10_dbhz"].min()),
                "gps_l1_doppler_usable_count": int(group["gps_l1_doppler_usable_count"].max()),
            }
        )
    return pd.DataFrame(rows).set_index("time").sort_index()[RINEX_SUMMARY_COLUMNS]


def common_satellite_metrics(
    base_summary: pd.DataFrame,
    rover_summary: pd.DataFrame,
    start,
    end,
) -> dict[str, object]:
    """在完全相同的时间戳上统计主从站共同卫星数的最小值和中位数。"""
    start = pd.Timestamp(start)
    end = pd.Timestamp(end)
    base = base_summary.loc[start:end, ["observed_sats"]].rename(columns={"observed_sats": "base_sats"})
    rover = rover_summary.loc[start:end, ["observed_sats"]].rename(columns={"observed_sats": "rover_sats"})
    joined = base.join(rover, how="inner")
    counts = [
        len(set(base_sats) & set(rover_sats))
        for base_sats, rover_sats in zip(joined["base_sats"], joined["rover_sats"])
    ]
    return {
        "共同卫星历元数": len(counts),
        "共同卫星数最小": int(min(counts)) if counts else 0,
        "共同卫星数中位数": float(np.median(counts)) if counts else np.nan,
    }
