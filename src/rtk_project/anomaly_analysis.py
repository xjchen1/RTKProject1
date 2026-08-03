from __future__ import annotations

from dataclasses import dataclass
import warnings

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


def continuity_metrics(
    times,
    start,
    end,
    nominal_interval_s: float | None = None,
) -> dict[str, object]:
    """Measure epoch continuity inside a requested window.

    The theoretical count always covers the complete requested window. Missing
    epochs at the window boundaries affect completeness, but only gaps between
    adjacent observed epochs can count as interruptions.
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
    """Load a RINEX observation file into a unique, ordered epoch summary."""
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
    """Summarize base-rover satellite intersection at exact shared epochs."""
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
