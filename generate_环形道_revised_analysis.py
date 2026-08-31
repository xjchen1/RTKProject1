"""生成环形道 Tasks 1–6 专业重算与 technical review；不修改 Word。"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from pyproj import Proj
from scipy.stats import fisher_exact


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.anomaly_analysis import (  # noqa: E402
    AnomalyRules,
    build_rinex_epoch_summary,
    continuity_metrics,
    detect_anomaly_segments,
)
from rtk_project.map_validation import (  # noqa: E402
    filter_time_range,
    llh_to_enu_delta,
    load_baseline_solution,
    load_electronic_map,
    load_llh_solution,
)
from rtk_project.revised_analysis import (  # noqa: E402
    FORMAL_END,
    FORMAL_START,
    create_output_layout,
    first_sustained_crossing,
    grid_vector_to_true_enu,
    merge_buffered_windows,
    resolve_revised_output_root,
    split_intervals_at_boundaries,
    summarize_threshold,
    validate_analysis_inputs,
    validate_rb_consistency,
    wrap_degrees,
)
from rtk_project.utm_map_matching import build_fixed_utm_track  # noqa: E402


VEHICLES = ("主站", "从站1", "从站2")
ROVERS = ("从站1", "从站2")
MAP_NAMES = (
    "1zT3合并总(无属性版)_pos_Pieces.txt",
    "new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt",
)
MAP_DIR = ROOT / "data/环形道/环形道电子地图"
REPORT_ROOT = ROOT / "outputs/环形道/reports/utm_formal"
RESULT_ROOT = ROOT / "outputs/环形道/results"
LOG_ROOT = ROOT / "outputs/环形道/logs"
BASE_OBS = ROOT / "data/环形道/环形道主站原始数据NMNE17310001U_2026-04-16_07-48-56.26O"
ROVER_OBS = {
    "从站1": ROOT / "data/环形道/环形道从站1原始数据NMPM17510019U_2026-04-16_07-46-12.26O",
    "从站2": ROOT / "data/环形道/环形道从站2原始数据NMPM17490017E_2026-04-16_07-45-50.26O",
}
BASE_NAV = ROOT / (
    "data/环形道/环形道主站原始数据NMNE17310001U_2026-04-16_07-48-56/"
    "Converted_On_20260422_T1604/RINEXv3_01/环形道主站原始数据NMNE17310001U_2026-04-16_07-48-56.26N"
)
BASE_POS = RESULT_ROOT / "rtk_absolute/主站_RTK绝对轨迹.pos"
BASELINES = {
    "从站1": RESULT_ROOT / "主站_从站1_全程_0700_0745_ON.dat",
    "从站2": RESULT_ROOT / "主站_从站2_全程_0700_0745_ON.dat",
}
BASELINE_CONFIGS = {
    "从站1": LOG_ROOT / "主站_从站1_全程_0700_0745_ON.conf",
    "从站2": LOG_ROOT / "主站_从站2_全程_0700_0745_ON.conf",
}
WORD_REPORT = ROOT / "outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_UTM正式里程综合修订版.docx"
LOOP_LENGTH_M = 8354.0688
CSV_ENCODING = "utf-8-sig"
HEIGHT_CONVENTION = "common_auxiliary_only_not_map_truth"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_csv(frame: pd.DataFrame, path: Path, index: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(path, index=index, encoding=CSV_ENCODING)


def input_sources() -> list[tuple[str, Path, str]]:
    sources = [("report", WORD_REPORT, "report/original_report.docx")]
    sources.extend(
        [
            ("rinex", BASE_OBS.resolve(), "rinex/main.26O"),
            ("rinex", ROVER_OBS["从站1"].resolve(), "rinex/rover1.26O"),
            ("rinex", ROVER_OBS["从站2"].resolve(), "rinex/rover2.26O"),
            ("rinex", BASE_NAV.resolve(), "rinex/main.26N"),
            ("map", MAP_DIR / MAP_NAMES[0], f"map/{MAP_NAMES[0]}"),
            ("map", MAP_DIR / MAP_NAMES[1], f"map/{MAP_NAMES[1]}"),
            ("solution", BASE_POS, "solutions/main_single.pos"),
            ("solution", BASELINES["从站1"], "solutions/main_rover1.dat"),
            ("solution", BASELINES["从站2"], "solutions/main_rover2.dat"),
            ("config", BASELINE_CONFIGS["从站1"], "configs/main_rover1.conf"),
            ("config", BASELINE_CONFIGS["从站2"], "configs/main_rover2.conf"),
        ]
    )
    return sources


def backup_and_audit(output: Path) -> tuple[pd.DataFrame, dict]:
    backup_root = output / "_backup/20260813"
    rows = []
    manifest_inputs = []
    for kind, source, relative in input_sources():
        source = Path(source)
        if not source.exists():
            raise FileNotFoundError(source)
        destination = backup_root / relative
        source_hash = sha256(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            if sha256(destination) != source_hash:
                raise RuntimeError(f"existing backup hash differs; refusing overwrite: {destination}")
        else:
            shutil.copy2(source, destination)
        if sha256(destination) != source_hash or destination.stat().st_size != source.stat().st_size:
            raise RuntimeError(f"backup verification failed: {source}")
        row = {
            "input_kind": kind,
            "source_path": str(source.resolve()),
            "backup_path": str(destination.resolve()),
            "size_bytes": source.stat().st_size,
            "sha256": source_hash,
            "backup_verified": True,
        }
        rows.append(row)
        manifest_inputs.append(row.copy())
    audit = pd.DataFrame(rows)
    write_csv(audit, output / "input_audit.csv")
    return audit, {"inputs": manifest_inputs}


def load_matched() -> dict[str, pd.DataFrame]:
    frames = {}
    for vehicle in VEHICLES:
        path = REPORT_ROOT / f"map_validation/{vehicle}_正式运动段_matched_points.csv"
        frame = pd.read_csv(path, encoding=CSV_ENCODING, parse_dates=["time"]).set_index("time")
        frames[vehicle] = filter_time_range(frame, str(FORMAL_START), str(FORMAL_END))
    validate_analysis_inputs(frames)
    return frames


def build_track():
    pieces = load_electronic_map(MAP_DIR)
    return build_fixed_utm_track(pieces, MAP_NAMES, epsg=32650)


def signed_cross_track_outputs(
    output: Path, matched: dict[str, pd.DataFrame], track
) -> pd.DataFrame:
    summaries = []
    for vehicle, source in matched.items():
        frame = source.copy()
        segment = frame["map_segment_index"].astype(int).to_numpy()
        dx = track.easting_m[segment + 1] - track.easting_m[segment]
        dy = track.northing_m[segment + 1] - track.northing_m[segment]
        cross = dx * (frame["utm_n_m"].to_numpy() - frame["proj_utm_n_m"].to_numpy()) - dy * (
            frame["utm_e_m"].to_numpy() - frame["proj_utm_e_m"].to_numpy()
        )
        signed = np.where(
            np.abs(cross) <= 1e-12,
            0.0,
            np.copysign(frame["distance_m"].to_numpy(), cross),
        )
        if not np.allclose(np.abs(signed), frame["distance_m"], atol=1e-6):
            raise AssertionError("signed cross-track magnitude differs from distance_m")
        frame.insert(0, "vehicle", vehicle)
        frame["signed_cross_track_m"] = signed
        frame["cross_side"] = np.where(signed > 0, "left", np.where(signed < 0, "right", "on"))
        frame["distance_unit"] = "m"
        details = frame.reset_index().rename(columns={"time": "time_gp_s"})
        write_csv(details, output / f"signed_cross_track/{vehicle}_signed_cross_track.csv")
        values = pd.Series(signed)
        distance = frame["distance_m"]
        summaries.append(
            {
                "vehicle": vehicle,
                "valid_n": len(frame),
                "signed_bias_m": values.mean(),
                "signed_median_m": values.median(),
                "signed_std_m": values.std(ddof=1),
                "signed_abs_p95_m": np.percentile(np.abs(values), 95),
                "left_pct": float((values > 0).mean() * 100),
                "right_pct": float((values < 0).mean() * 100),
                "on_pct": float((values == 0).mean() * 100),
                "distance_median_m": distance.median(),
                "distance_rmse_m": math.sqrt(float(np.mean(distance**2))),
                "distance_p95_m": np.percentile(distance, 95),
                "strict_gt_5m_pct": float((distance > 5.0).mean() * 100),
            }
        )
    summary = pd.DataFrame(summaries)
    write_csv(summary, output / "signed_cross_track/signed_cross_track_summary.csv")
    return summary


def interval_union_seconds(segments: pd.DataFrame) -> float:
    intervals = []
    for _, row in segments.iterrows():
        intervals.append((pd.Timestamp(row["开始时间"]), pd.Timestamp(row["结束时间"])))
    if not intervals:
        return 0.0
    intervals.sort()
    merged = [intervals[0]]
    for start, end in intervals[1:]:
        if start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return float(sum((end - start).total_seconds() for start, end in merged))


def along_track_coverage(frame: pd.DataFrame, mask: pd.Series) -> float:
    selected = frame.loc[mask, "official_station_m"].sort_index()
    if len(selected) < 2:
        return 0.0
    time_gap = selected.index.to_series().diff().dt.total_seconds().to_numpy()
    step = selected.diff().abs().to_numpy()
    step = np.minimum(step, LOOP_LENGTH_M - step)
    valid = (time_gap <= 2.0) & np.isfinite(step)
    return float(np.nansum(step[valid]))


def threshold_outputs(output: Path, matched: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, pd.DataFrame]:
    summary_rows = []
    detail_rows = []
    spatial_rows = []
    bin_sets: dict[tuple[str, float, int], set[int]] = {}
    thresholds = (4.0, 5.0, 6.0, 8.0)
    for vehicle, frame in matched.items():
        for threshold in thresholds:
            segments = detect_anomaly_segments(
                vehicle, frame, AnomalyRules(threshold, 3.0, 10.0)
            )
            if len(segments):
                detail = segments.copy()
                detail.insert(1, "threshold_m", threshold)
                detail_rows.append(detail)
            exceed = frame["distance_m"] > threshold
            basic = summarize_threshold(frame, threshold)
            union_s = interval_union_seconds(segments)
            summary_rows.append(
                {
                    "vehicle": vehicle,
                    **basic,
                    "merged_segments": int(len(segments)),
                    "short_segments": int((segments.get("异常类型", pd.Series(dtype=str)) == "短时异常段").sum()),
                    "persistent_segments": int((segments.get("异常类型", pd.Series(dtype=str)) == "持续异常段").sum()),
                    "segment_union_s": union_s,
                    "formal_time_coverage_pct": union_s / (FORMAL_END - FORMAL_START).total_seconds() * 100,
                    "valid_epoch_coverage_pct": basic["strict_exceedance_pct"],
                    "along_track_coverage_m": along_track_coverage(frame, exceed),
                }
            )
            for bin_size in (25, 50, 100):
                bins = set(np.floor(frame.loc[exceed, "official_station_m"] / bin_size).astype(int))
                bin_sets[(vehicle, threshold, bin_size)] = bins
    for vehicle in VEHICLES:
        classifications = []
        for bin_size in (25, 50, 100):
            reference = bin_sets[(vehicle, 5.0, bin_size)]
            for threshold in thresholds:
                candidate = bin_sets[(vehicle, threshold, bin_size)]
                union = reference | candidate
                jaccard = len(reference & candidate) / len(union) if union else 1.0
                retained = reference <= candidate if threshold < 5.0 else candidate <= reference
                classification = "high_overlap" if jaccard >= 0.75 else "limited_overlap"
                classifications.append((threshold, bin_size, classification))
                spatial_rows.append(
                    {
                        "vehicle": vehicle,
                        "threshold_m": threshold,
                        "bin_size_m": bin_size,
                        "threshold_bin_count": len(candidate),
                        "reference_5m_bin_count": len(reference),
                        "jaccard_vs_5m": jaccard,
                        "nested_as_expected": retained,
                        "overlap_class": classification,
                        "parameter_role": "analysis_discretization_not_domain_standard",
                    }
                )
        by_threshold = {}
        for threshold, _, classification in classifications:
            by_threshold.setdefault(threshold, set()).add(classification)
        robust = all(len(values) == 1 for values in by_threshold.values())
        for row in spatial_rows:
            if row["vehicle"] == vehicle:
                row["three_bin_conclusion_consistent"] = robust
                row["jaccard_reporting_role"] = "robustness_evidence" if robust else "auxiliary_only"
    summary = pd.DataFrame(summary_rows)
    spatial = pd.DataFrame(spatial_rows)
    detail = pd.concat(detail_rows, ignore_index=True) if detail_rows else pd.DataFrame()
    write_csv(summary, output / "threshold_sensitivity/threshold_sensitivity_summary.csv")
    write_csv(spatial, output / "threshold_sensitivity/spatial_stability_25_50_100m.csv")
    write_csv(detail, output / "threshold_sensitivity/threshold_segment_detail.csv")
    return summary, spatial


def load_doppler() -> dict[str, pd.DataFrame]:
    result = {}
    for vehicle in VEHICLES:
        path = REPORT_ROOT / f"speed/{vehicle}_GNSS_Doppler速度时间序列.csv"
        frame = pd.read_csv(path, encoding=CSV_ENCODING, parse_dates=["time"]).set_index("time")
        result[vehicle] = frame.loc[FORMAL_START:FORMAL_END]
    return result


def common_speed_series(frames: dict[str, pd.DataFrame], column: str) -> pd.DataFrame:
    columns = []
    for vehicle, frame in frames.items():
        values = pd.to_numeric(frame[column], errors="coerce").rolling(5, center=True, min_periods=1).median()
        columns.append(values.rename(vehicle))
    joined = pd.concat(columns, axis=1).sort_index()
    joined["available_vehicle_count"] = joined[list(VEHICLES)].notna().sum(axis=1)
    joined["common_median_kmh"] = joined[list(VEHICLES)].median(axis=1).where(
        joined["available_vehicle_count"] >= 2
    )
    joined["common_median_31s_kmh"] = joined["common_median_kmh"].rolling(
        31, center=True, min_periods=1
    ).median()
    return joined.loc[FORMAL_START:FORMAL_END]


def doppler_stage_outputs(output: Path, doppler: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, list[pd.Timestamp]]:
    doppler_common = common_speed_series(doppler, "doppler_speed_kmh")
    d50 = first_sustained_crossing(doppler_common["common_median_31s_kmh"], 40.0, search_start=FORMAL_START)
    d80 = first_sustained_crossing(doppler_common["common_median_31s_kmh"], 65.0, search_start=d50)
    projected = {}
    for vehicle in VEHICLES:
        path = REPORT_ROOT / f"speed/{vehicle}_电子地图投影后速度时间序列.csv"
        projected[vehicle] = pd.read_csv(path, encoding=CSV_ENCODING, parse_dates=["time"]).set_index("time")
    projected_common = common_speed_series(projected, "projected_speed_kmh_5epoch_median")
    p50 = first_sustained_crossing(projected_common["common_median_31s_kmh"], 40.0, search_start=FORMAL_START)
    p80 = first_sustained_crossing(projected_common["common_median_31s_kmh"], 65.0, search_start=p50)
    old = [pd.Timestamp("2026-04-16 07:26:17"), pd.Timestamp("2026-04-16 07:37:51")]
    rows = []
    for label, threshold, doppler_time, projected_time, old_time in zip(
        ("50 km/h stage", "80 km/h stage"), (40.0, 65.0), (d50, d80), (p50, p80), old
    ):
        rows.append(
            {
                "stage": label,
                "threshold_kmh": threshold,
                "doppler_boundary_gp_s": doppler_time,
                "projected_speed_boundary_gp_s": projected_time,
                "old_boundary_gp_s": old_time,
                "doppler_minus_old_s": (doppler_time - old_time).total_seconds(),
                "projected_minus_doppler_s": (projected_time - doppler_time).total_seconds(),
                "formal_boundary_source": "Doppler",
                "projected_speed_role": "cross_check",
            }
        )
    summary = pd.DataFrame(rows)
    write_csv(summary, output / "doppler_stage_review/doppler_stage_review.csv")
    write_csv(doppler_common.reset_index().rename(columns={"time": "time_gp_s"}), output / "doppler_stage_review/doppler_common_speed.csv")
    write_csv(projected_common.reset_index().rename(columns={"time": "time_gp_s"}), output / "doppler_stage_review/projected_common_speed_crosscheck.csv")
    return summary, [d50, d80]


def overlaps(a: tuple[pd.Timestamp, pd.Timestamp], b: tuple[pd.Timestamp, pd.Timestamp]) -> bool:
    return a[0] <= b[1] and b[0] <= a[1]


def stage_for_window(window, boundaries):
    points = [FORMAL_START, *boundaries, FORMAL_END]
    for index, (start, end) in enumerate(zip(points[:-1], points[1:]), start=1):
        if window[0] >= start and window[1] <= end:
            return index, start, end
    raise ValueError(f"window crosses a stage after splitting: {window}")


def sample_controls(abnormal, boundaries, seed):
    rng = np.random.default_rng(seed)
    used = []
    rows = []
    for abnormal_id, window in enumerate(abnormal, start=1):
        stage, stage_start, stage_end = stage_for_window(window, boundaries)
        duration_s = int((window[1] - window[0]).total_seconds())
        latest = stage_end - pd.Timedelta(seconds=duration_s)
        candidates = pd.date_range(stage_start, latest, freq="s") if latest >= stage_start else []
        order = rng.permutation(len(candidates)) if len(candidates) else []
        selected = None
        for index in order:
            start = pd.Timestamp(candidates[index])
            candidate = (start, start + pd.Timedelta(seconds=duration_s))
            if any(overlaps(candidate, other) for other in abnormal):
                continue
            if any(overlaps(candidate, other) for other in used):
                continue
            selected = candidate
            used.append(candidate)
            break
        rows.append(
            {
                "abnormal_window_id": abnormal_id,
                "stage_id": stage,
                "abnormal_start": window[0],
                "abnormal_end": window[1],
                "window_duration_s": duration_s,
                "control_start": selected[0] if selected else pd.NaT,
                "control_end": selected[1] if selected else pd.NaT,
                "match_status": "matched" if selected else "no_eligible_control",
            }
        )
    return pd.DataFrame(rows)


def window_metrics(
    vehicle: str,
    window,
    rinex: pd.DataFrame,
    solution: pd.DataFrame,
    doppler: pd.DataFrame,
) -> dict:
    start, end = window
    rmetrics = continuity_metrics(rinex.index, start, end, nominal_interval_s=1.0)
    smetrics = continuity_metrics(solution.index, start, end, nominal_interval_s=1.0)
    rwindow = rinex.loc[start:end]
    dwindow = doppler.loc[start:end]
    swindow = solution.loc[start:end]
    expected = rmetrics["理论历元数"]
    result = {
        "rinex_interrupted": bool(rmetrics["缺失历元数"] > 0 or rmetrics["中断次数"] > 0),
        "solution_interrupted": bool(smetrics["缺失历元数"] > 0 or smetrics["中断次数"] > 0),
        "rinex_completeness_pct": rmetrics["完整率_pct"],
        "solution_completeness_pct": smetrics["完整率_pct"],
        "doppler_solved_pct": float(dwindow["doppler_speed_kmh"].notna().sum() / expected * 100) if expected else np.nan,
        "gps_l1_usable_median": float(rwindow["gps_l1_doppler_usable_count"].median()) if len(rwindow) else np.nan,
        "satellite_count_median": float(rwindow["satellite_count"].median()) if len(rwindow) else np.nan,
    }
    if vehicle in ROVERS:
        q = pd.to_numeric(swindow["Q"], errors="coerce")
        result.update(
            {
                "fix_pct": float((q == 1).mean() * 100) if len(q) else np.nan,
                "float_pct": float((q == 2).mean() * 100) if len(q) else np.nan,
                "ar_ratio_median": float(pd.to_numeric(swindow["ratio"], errors="coerce").median()) if len(swindow) else np.nan,
            }
        )
    return result


def abnormal_control_outputs(
    output: Path,
    matched: dict[str, pd.DataFrame],
    doppler: dict[str, pd.DataFrame],
    boundaries: list[pd.Timestamp],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    rinex_sources = {"主站": BASE_OBS, **ROVER_OBS}
    cache_dir = output / "abnormal_vs_normal/rinex_epoch_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    rinex = {}
    for vehicle, source in rinex_sources.items():
        cache = cache_dir / f"{vehicle}_rinex_epoch_summary.csv"
        if cache.exists():
            rinex[vehicle] = pd.read_csv(cache, encoding=CSV_ENCODING, parse_dates=["time"]).set_index("time")
        else:
            frame = build_rinex_epoch_summary(source, FORMAL_START, FORMAL_END)
            serializable = frame.copy()
            serializable["observed_sats"] = serializable["observed_sats"].map(lambda values: ",".join(values))
            write_csv(serializable.reset_index().rename(columns={"index": "time"}), cache)
            rinex[vehicle] = frame
    solutions = {"主站": matched["主站"]}
    for rover in ROVERS:
        solutions[rover] = filter_time_range(load_baseline_solution(BASELINES[rover], "all"), str(FORMAL_START), str(FORMAL_END))
    all_window_rows = []
    sampling_rows = []
    contingency_rows = []
    for vehicle in VEHICLES:
        segments = detect_anomaly_segments(vehicle, matched[vehicle], AnomalyRules(5.0, 3.0, 10.0))
        raw = [(pd.Timestamp(row["开始时间"]), pd.Timestamp(row["结束时间"])) for _, row in segments.iterrows()]
        merged = merge_buffered_windows(raw, 30, FORMAL_START, FORMAL_END)
        abnormal = split_intervals_at_boundaries(merged, boundaries)
        if any(start < boundary < end for start, end in abnormal for boundary in boundaries):
            raise AssertionError("abnormal window still crosses Doppler stage boundary")
        abnormal_metrics = {
            index: window_metrics(vehicle, window, rinex[vehicle], solutions[vehicle], doppler[vehicle])
            for index, window in enumerate(abnormal, start=1)
        }
        for seed in range(20260813, 20260913):
            controls = sample_controls(abnormal, boundaries, seed)
            matched_count = int((controls["match_status"] == "matched").sum())
            pair_rows = []
            for _, pair in controls.iterrows():
                abnormal_id = int(pair["abnormal_window_id"])
                ametrics = abnormal_metrics[abnormal_id]
                base = {
                    "seed": seed,
                    "vehicle": vehicle,
                    "abnormal_window_id": abnormal_id,
                    "stage_id": int(pair["stage_id"]),
                    "window_duration_s": int(pair["window_duration_s"]),
                    "match_status": pair["match_status"],
                }
                pair_rows.append({**base, "window_type": "abnormal", **ametrics})
                if pair["match_status"] == "matched":
                    control_window = (pd.Timestamp(pair["control_start"]), pd.Timestamp(pair["control_end"]))
                    cmetrics = window_metrics(
                        vehicle, control_window, rinex[vehicle], solutions[vehicle], doppler[vehicle]
                    )
                    pair_rows.append({**base, "window_type": "normal_control", **cmetrics})
                if seed == 20260813:
                    all_window_rows.append(
                        {
                            "vehicle": vehicle,
                            **pair.to_dict(),
                            **{f"abnormal_{key}": value for key, value in ametrics.items()},
                        }
                    )
            pair_frame = pd.DataFrame(pair_rows)
            sampling_rows.append(
                {
                    "seed": seed,
                    "vehicle": vehicle,
                    "abnormal_windows": len(abnormal),
                    "matched_windows": matched_count,
                    "match_rate_pct": matched_count / len(abnormal) * 100 if abnormal else 100.0,
                    "abnormal_rinex_interruption_pct": float(pair_frame.query("window_type == 'abnormal'")["rinex_interrupted"].mean() * 100) if len(pair_frame) else np.nan,
                    "control_rinex_interruption_pct": float(pair_frame.query("window_type == 'normal_control'")["rinex_interrupted"].mean() * 100) if matched_count else np.nan,
                    "abnormal_solution_interruption_pct": float(pair_frame.query("window_type == 'abnormal'")["solution_interrupted"].mean() * 100) if len(pair_frame) else np.nan,
                    "control_solution_interruption_pct": float(pair_frame.query("window_type == 'normal_control'")["solution_interrupted"].mean() * 100) if matched_count else np.nan,
                }
            )
            paired = pair_frame[pair_frame["match_status"] == "matched"]
            for metric in ("rinex_interrupted", "solution_interrupted"):
                abnormal_values = paired.query("window_type == 'abnormal'")[metric].astype(bool)
                control_values = paired.query("window_type == 'normal_control'")[metric].astype(bool)
                a, b = int(abnormal_values.sum()), int((~abnormal_values).sum())
                c, d = int(control_values.sum()), int((~control_values).sum())
                odds, pvalue = fisher_exact([[a, b], [c, d]]) if (a + b and c + d) else (np.nan, np.nan)
                contingency_rows.append(
                    {
                        "seed": seed,
                        "vehicle": vehicle,
                        "metric": metric,
                        "a_abnormal_gap": a,
                        "b_abnormal_no_gap": b,
                        "c_control_gap": c,
                        "d_control_no_gap": d,
                        "p_gap_given_abnormal_pct": a / (a + b) * 100 if a + b else np.nan,
                        "p_gap_given_control_pct": c / (c + d) * 100 if c + d else np.nan,
                        "odds_ratio": odds,
                        "fisher_p_value": pvalue,
                        "interpretation_scope": "association_not_causation",
                    }
                )
    sampling = pd.DataFrame(sampling_rows)
    stability_rows = []
    for vehicle, group in sampling.groupby("vehicle"):
        row = {"vehicle": vehicle}
        for column in [
            "match_rate_pct",
            "abnormal_rinex_interruption_pct",
            "control_rinex_interruption_pct",
            "abnormal_solution_interruption_pct",
            "control_solution_interruption_pct",
        ]:
            values = group[column].dropna()
            row[f"{column}_median"] = float(values.median()) if len(values) else np.nan
            row[f"{column}_p05"] = float(values.quantile(0.05)) if len(values) else np.nan
            row[f"{column}_p95"] = float(values.quantile(0.95)) if len(values) else np.nan
        stability_rows.append(row)
    windows = pd.DataFrame(all_window_rows)
    stability = pd.DataFrame(stability_rows)
    write_csv(windows, output / "abnormal_vs_normal/abnormal_control_windows_seed20260813.csv")
    write_csv(sampling, output / "abnormal_vs_normal/control_sampling_100_seeds.csv")
    write_csv(stability, output / "abnormal_vs_normal/abnormal_vs_normal_control_summary.csv")
    write_csv(pd.DataFrame(contingency_rows), output / "abnormal_vs_normal/contingency_fisher_100_seeds.csv")
    return stability, windows


def run_rtk_replay(output: Path, rover: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    replay_dir = output / "coordinate_frame_replay" / rover
    replay_dir.mkdir(parents=True, exist_ok=True)
    enu_path, rover_path, rb_path = replay_dir / "replay_enu.pos", replay_dir / "replay_rover_llh.pos", replay_dir / "candidate_rb_single.pos"
    if not (enu_path.exists() and rover_path.exists() and rb_path.exists()):
        base_config = BASELINE_CONFIGS[rover].read_text(encoding="utf-8")
        enu_config = replay_dir / "replay_enu.conf"
        llh_config = replay_dir / "replay_llh.conf"
        rb_config = replay_dir / "candidate_rb_single.conf"
        enu_config.write_text(base_config, encoding="utf-8")
        llh_text = base_config.replace("out-solformat=enu", "out-solformat=llh")
        llh_config.write_text(llh_text, encoding="utf-8")
        rb_config.write_text(llh_text.replace("pos1-posmode=movingbase", "pos1-posmode=single"), encoding="utf-8")
        common = ["-ts", "2026/04/16", "07:00:00", "-te", "2026/04/16", "07:45:00"]
        commands = [
            [ROOT / "rnx2rtkp", "-k", enu_config, "-o", enu_path, *common, ROVER_OBS[rover], BASE_OBS, BASE_NAV],
            [ROOT / "rnx2rtkp", "-k", llh_config, "-o", rover_path, *common, ROVER_OBS[rover], BASE_OBS, BASE_NAV],
            [ROOT / "rnx2rtkp", "-k", rb_config, "-o", rb_path, *common, BASE_OBS, BASE_NAV],
        ]
        for command in commands:
            process = subprocess.run([str(value) for value in command], capture_output=True, text=True)
            if process.returncode != 0:
                raise RuntimeError(process.stderr or process.stdout)
    return load_baseline_solution(enu_path), load_llh_solution(rover_path), load_llh_solution(rb_path)


def reconstruct_enu(rb: pd.DataFrame, rover_llh: pd.DataFrame) -> pd.DataFrame:
    aligned = rb[["lat", "lon", "h"]].join(
        rover_llh[["lat", "lon", "h"]], lsuffix="_rb", rsuffix="_rover", how="inner"
    )
    east, north, up = llh_to_enu_delta(
        aligned["lat_rb"].to_numpy(), aligned["lon_rb"].to_numpy(), aligned["h_rb"].to_numpy(),
        aligned["lat_rover"].to_numpy(), aligned["lon_rover"].to_numpy(), aligned["h_rover"].to_numpy(),
    )
    return pd.DataFrame({"e": east, "n": north, "u": up}, index=aligned.index)


def rb_audit(output: Path) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    rows = []
    locked_rb = {}
    sample_times = pd.to_datetime(
        [
            "2026-04-16 07:11:31", "2026-04-16 07:15:00", "2026-04-16 07:20:00",
            "2026-04-16 07:26:18", "2026-04-16 07:30:00", "2026-04-16 07:37:50",
            "2026-04-16 07:40:00", "2026-04-16 07:44:59",
        ]
    )
    for rover in ROVERS:
        replay_enu, rover_llh, rb = run_rtk_replay(output, rover)
        reconstructed = reconstruct_enu(rb, rover_llh)
        official = load_baseline_solution(BASELINES[rover], "all")
        common_samples = sample_times.intersection(official.index).intersection(reconstructed.index)
        result = validate_rb_consistency(
            official.loc[common_samples, ["e", "n", "u"]],
            reconstructed.loc[common_samples, ["e", "n", "u"]],
            tolerance_m=0.01,
        )
        replay_result = validate_rb_consistency(
            replay_enu.loc[common_samples, ["e", "n", "u"]],
            reconstructed.loc[common_samples, ["e", "n", "u"]],
            tolerance_m=0.005,
        )
        rows.append(
            {
                "audit_item": "rtklib_rb_candidate_vs_official_dat",
                "baseline": f"主站-{rover}",
                "candidate_rb_source": "GPS-only single solution replayed with formal moving-base config",
                "candidate_rover_source": "LLH output of same formal moving-base replay",
                **result,
                "replay_internal_max_abs_m": max(replay_result[f"{c}_max_abs_m"] for c in "enu"),
                "coordinate_frame": "RTKLIB rb local true ENU",
                "formal_use": "locked" if result["locked_for_formal_analysis"] else "blocked",
            }
        )
        rows.append(
            {
                "audit_item": "candidate_rb_internal_replay_consistency",
                "baseline": f"主站-{rover}",
                "candidate_rb_source": "GPS-only single solution replayed with formal moving-base config",
                "candidate_rover_source": "LLH output of same formal moving-base replay",
                **replay_result,
                "coordinate_frame": "RTKLIB replay rb local true ENU",
                "formal_use": "method_validation_only_not_old_official_dat",
            }
        )
        locked_rb[rover] = rb.loc[FORMAL_START:FORMAL_END]
    audit = pd.DataFrame(rows)
    return audit, locked_rb


def true_enu_validation(
    rover: str,
    matched: dict[str, pd.DataFrame],
    rb: pd.DataFrame,
) -> tuple[pd.DataFrame, dict]:
    baseline = filter_time_range(load_baseline_solution(BASELINES[rover], "all"), str(FORMAL_START), str(FORMAL_END))
    base_ref = matched["主站"][["proj_lon", "proj_lat", "proj_utm_e_m", "proj_utm_n_m", "distance_m"]].add_prefix("base_")
    rover_ref = matched[rover][["proj_lon", "proj_lat", "proj_utm_e_m", "proj_utm_n_m", "distance_m"]].add_prefix("rover_")
    frame = baseline.join(base_ref, how="inner").join(rover_ref, how="inner").join(rb[["lat", "lon", "h"]], how="inner")
    zeros = np.zeros(len(frame))
    base_e, base_n, _ = llh_to_enu_delta(
        frame["lat"], frame["lon"], frame["h"], frame["base_proj_lat"], frame["base_proj_lon"], zeros
    )
    rover_e, rover_n, _ = llh_to_enu_delta(
        frame["lat"], frame["lon"], frame["h"], frame["rover_proj_lat"], frame["rover_proj_lon"], zeros
    )
    frame["ref_e_true_enu_m"] = rover_e - base_e
    frame["ref_n_true_enu_m"] = rover_n - base_n
    frame["height_convention"] = HEIGHT_CONVENTION
    frame["common_auxiliary_height_m"] = 0.0
    frame["vertical_conclusion_allowed"] = False
    grid_e = frame["rover_proj_utm_e_m"] - frame["base_proj_utm_e_m"]
    grid_n = frame["rover_proj_utm_n_m"] - frame["base_proj_utm_n_m"]
    projection = Proj("EPSG:32650")
    factors_base = [projection.get_factors(lon, lat) for lon, lat in zip(frame["base_proj_lon"], frame["base_proj_lat"])]
    factors_rover = [projection.get_factors(lon, lat) for lon, lat in zip(frame["rover_proj_lon"], frame["rover_proj_lat"])]
    convergence = np.asarray([(a.meridian_convergence + b.meridian_convergence) / 2 for a, b in zip(factors_base, factors_rover)])
    scale = np.asarray([(a.meridional_scale + b.meridional_scale) / 2 for a, b in zip(factors_base, factors_rover)])
    cross_e, cross_n = grid_vector_to_true_enu(grid_e.to_numpy() / scale, grid_n.to_numpy() / scale, convergence)
    frame["utm_meridian_convergence_deg"] = convergence
    frame["utm_mean_scale"] = scale
    frame["ref_e_grid_convergence_check_m"] = cross_e
    frame["ref_n_grid_convergence_check_m"] = cross_n
    frame["grid_check_delta_e_m"] = cross_e - frame["ref_e_true_enu_m"]
    frame["grid_check_delta_n_m"] = cross_n - frame["ref_n_true_enu_m"]
    frame["delta_e_m"] = frame["e"] - frame["ref_e_true_enu_m"]
    frame["delta_n_m"] = frame["n"] - frame["ref_n_true_enu_m"]
    frame["horizontal_vector_error_m"] = np.hypot(frame["delta_e_m"], frame["delta_n_m"])
    frame["solved_horizontal_length_m"] = np.hypot(frame["e"], frame["n"])
    frame["ref_horizontal_length_m"] = np.hypot(frame["ref_e_true_enu_m"], frame["ref_n_true_enu_m"])
    frame["signed_length_error_m"] = frame["solved_horizontal_length_m"] - frame["ref_horizontal_length_m"]
    frame["theta_rtk_deg"] = np.degrees(np.arctan2(frame["e"], frame["n"]))
    frame["theta_map_deg"] = np.degrees(np.arctan2(frame["ref_e_true_enu_m"], frame["ref_n_true_enu_m"]))
    frame["heading_error_deg"] = wrap_degrees(frame["theta_rtk_deg"] - frame["theta_map_deg"])
    frame["solution_status"] = frame["Q"].map({1: "FIX", 2: "FLOAT", 5: "SINGLE"}).fillna("OTHER")
    frame["ratio_name"] = "AR ratio / ambiguity validation ratio"
    frame["formal_coordinate_frame"] = "rb_local_true_enu"
    cross_audit = {
        "audit_item": "utm_grid_convergence_scale_crosscheck_vs_ecef_true_enu",
        "baseline": f"主站-{rover}",
        "sample_n": len(frame),
        "e_bias_m": frame["grid_check_delta_e_m"].mean(),
        "e_rmse_m": math.sqrt(float(np.mean(frame["grid_check_delta_e_m"] ** 2))),
        "e_max_abs_m": frame["grid_check_delta_e_m"].abs().max(),
        "n_bias_m": frame["grid_check_delta_n_m"].mean(),
        "n_rmse_m": math.sqrt(float(np.mean(frame["grid_check_delta_n_m"] ** 2))),
        "n_max_abs_m": frame["grid_check_delta_n_m"].abs().max(),
        "tolerance_m": 0.30,
        "tolerance_basis": "first-order UTM scale/convergence crosscheck over baselines up to about 2 km",
        "locked_for_formal_analysis": bool(
            frame["grid_check_delta_e_m"].abs().max() < 0.30
            and frame["grid_check_delta_n_m"].abs().max() < 0.30
        ),
        "coordinate_frame": "UTM grid vector corrected for scale and meridian convergence",
        "height_convention": HEIGHT_CONVENTION,
    }
    if not cross_audit["locked_for_formal_analysis"]:
        raise RuntimeError(f"UTM/ECEF horizontal crosscheck failed: {cross_audit}")
    return frame, cross_audit


def fix_run_stats(frame: pd.DataFrame) -> dict:
    is_fix = frame["Q"].eq(1)
    groups = (is_fix != is_fix.shift()).cumsum()
    lengths = []
    for _, group in frame[is_fix].groupby(groups[is_fix]):
        lengths.append(float((group.index.max() - group.index.min()).total_seconds() + 1.0))
    return {
        "fix_run_count": len(lengths),
        "fix_run_total_s": sum(lengths),
        "fix_run_median_s": float(np.median(lengths)) if lengths else np.nan,
        "fix_run_longest_s": max(lengths) if lengths else np.nan,
    }


def distribution(values: pd.Series, prefix: str) -> dict:
    values = pd.to_numeric(values, errors="coerce").dropna()
    return {
        f"{prefix}_bias": float(values.mean()),
        f"{prefix}_median": float(values.median()),
        f"{prefix}_rmse": math.sqrt(float(np.mean(values**2))),
        f"{prefix}_p95_abs": float(np.percentile(values.abs(), 95)),
    }


def baseline_outputs(output: Path, matched, rb_frames, initial_audit):
    audits = initial_audit.to_dict("records")
    split_rows = []
    heading_rows = []
    validations = {}
    official_rows = initial_audit[
        initial_audit["audit_item"] == "rtklib_rb_candidate_vs_official_dat"
    ]
    rb_all_locked = bool(
        len(official_rows) == len(ROVERS)
        and official_rows["locked_for_formal_analysis"].fillna(False).all()
    )
    if not rb_all_locked:
        blocked = pd.DataFrame(
            [
                {
                    "baseline": f"主站-{rover}",
                    "status": "BLOCKED",
                    "valid_n": 0,
                    "formal_coordinate_frame": "not_locked",
                    "block_reason": (
                        "candidate rb plus replay rover LLH reproduces current replay, but does not "
                        "reproduce the archived official .dat within 0.01 m; independent rover LLH "
                        "from the archived run is unavailable"
                    ),
                    "ratio_term": "AR ratio / ambiguity validation ratio",
                }
                for rover in ROVERS
            ]
        )
        heading_blocked = blocked.rename(columns={"status": "review_status"}).copy()
        heading_blocked["azimuth_convention"] = "atan2(E,N), pending rb lock"
        audit = initial_audit.copy()
        for rover in ROVERS:
            _, method_crosscheck = true_enu_validation(rover, matched, rb_frames[rover])
            method_crosscheck["component_check_passed"] = method_crosscheck[
                "locked_for_formal_analysis"
            ]
            method_crosscheck["locked_for_formal_analysis"] = False
            method_crosscheck["formal_use"] = (
                "horizontal_conversion_method_validation_only_rb_not_locked"
            )
            old_path = ROOT / f"outputs/环形道/reports/utm_formal/baseline_validation/主站_{rover}_正式运动段基线地图误差.csv"
            old = pd.read_csv(old_path, encoding=CSV_ENCODING)
            audit = pd.concat(
                [
                    audit,
                    pd.DataFrame([method_crosscheck]),
                    pd.DataFrame(
                        [
                            {
                                "audit_item": "historical_utm_grid_baseline_result",
                                "baseline": f"主站-{rover}",
                                "sample_n": len(old),
                                "horizontal_vector_rmse_m": math.sqrt(float(np.mean(old["horizontal_vector_error_m"] ** 2))),
                                "coordinate_frame": "historical UTM-grid contaminated comparison",
                                "locked_for_formal_analysis": False,
                                "formal_use": "historical_audit_only_not_scientific_conclusion",
                            }
                        ]
                    ),
                ],
                ignore_index=True,
            )
        audit = pd.concat(
            [
                audit,
                pd.DataFrame(
                    [
                        {
                            "audit_item": "map_2d_height_convention",
                            "baseline": "all",
                            "coordinate_frame": "WGS84 map points to ECEF then candidate-rb ENU",
                            "height_convention": HEIGHT_CONVENTION,
                            "common_auxiliary_height_m": 0.0,
                            "vertical_conclusion_allowed": False,
                            "locked_for_formal_analysis": False,
                            "formal_use": "convention_record_only_pending_rb_lock",
                        }
                    ]
                ),
            ],
            ignore_index=True,
        )
        write_csv(blocked, output / "fix_float_split/fix_float_split_summary.csv")
        write_csv(heading_blocked, output / "baseline_heading/baseline_heading_residual_summary.csv")
        write_csv(audit, output / "coordinate_frame_audit.csv")
        return blocked, heading_blocked, audit, validations
    for rover in ROVERS:
        frame, cross_audit = true_enu_validation(rover, matched, rb_frames[rover])
        audits.append(cross_audit)
        validations[rover] = frame
        write_csv(frame.reset_index().rename(columns={"dt": "time_gp_s"}), output / f"baseline_heading/主站_{rover}_true_enu_epoch.csv")
        for status, q_value in (("FIX", 1), ("FLOAT", 2)):
            group = frame[frame["Q"] == q_value]
            row = {
                "baseline": f"主站-{rover}",
                "status": status,
                "valid_n": len(group),
                **distribution(group["horizontal_vector_error_m"], "horizontal_vector_error_m"),
                **distribution(group["delta_e_m"], "delta_e_m"),
                **distribution(group["delta_n_m"], "delta_n_m"),
                **distribution(group["signed_length_error_m"], "signed_length_error_m"),
                **distribution(group["heading_error_deg"], "heading_error_deg"),
                "heading_error_deg_mae": group["heading_error_deg"].abs().mean(),
                "heading_error_deg_max_abs": group["heading_error_deg"].abs().max(),
                "ns_median": group["ns"].median(),
                "ar_ratio_median": group["ratio"].median(),
                "ar_ratio_p95": group["ratio"].quantile(0.95),
                "sde_median_m": group["sde"].median(),
                "sdn_median_m": group["sdn"].median(),
                "sdu_median_m": group["sdu"].median(),
                "ratio_term": "AR ratio / ambiguity validation ratio",
                "coordinate_frame": "rb_local_true_enu",
            }
            split_rows.append(row)
        heading_rows.append(
            {
                "baseline": f"主站-{rover}",
                "valid_n": len(frame),
                **distribution(frame["heading_error_deg"], "heading_error_deg"),
                "heading_error_deg_mae": frame["heading_error_deg"].abs().mean(),
                "heading_error_deg_max_abs": frame["heading_error_deg"].abs().max(),
                **fix_run_stats(frame),
                "azimuth_convention": "atan2(E,N), 0 deg north, clockwise positive",
                "coordinate_frame": "rb_local_true_enu",
            }
        )
        old_path = ROOT / f"outputs/环形道/reports/utm_formal/baseline_validation/主站_{rover}_正式运动段基线地图误差.csv"
        old = pd.read_csv(old_path, encoding=CSV_ENCODING)
        audits.append(
            {
                "audit_item": "historical_utm_grid_baseline_result",
                "baseline": f"主站-{rover}",
                "sample_n": len(old),
                "horizontal_vector_rmse_m": math.sqrt(float(np.mean(old["horizontal_vector_error_m"] ** 2))),
                "coordinate_frame": "historical UTM-grid contaminated comparison",
                "locked_for_formal_analysis": False,
                "formal_use": "historical_audit_only_not_scientific_conclusion",
            }
        )
        audits.append(
            {
                "audit_item": "formal_true_enu_baseline_result",
                "baseline": f"主站-{rover}",
                "sample_n": len(frame),
                "horizontal_vector_rmse_m": math.sqrt(float(np.mean(frame["horizontal_vector_error_m"] ** 2))),
                "coordinate_frame": "rb_local_true_enu",
                "locked_for_formal_analysis": True,
                "formal_use": "formal_horizontal_analysis",
                "height_convention": HEIGHT_CONVENTION,
            }
        )
    split = pd.DataFrame(split_rows)
    heading = pd.DataFrame(heading_rows)
    audit = pd.DataFrame(audits)
    write_csv(split, output / "fix_float_split/fix_float_split_summary.csv")
    write_csv(heading, output / "baseline_heading/baseline_heading_residual_summary.csv")
    write_csv(audit, output / "coordinate_frame_audit.csv")
    return split, heading, audit, validations


def make_figures(output, signed_summary, threshold_summary, validations, doppler):
    fig, ax = plt.subplots(figsize=(8, 4.5))
    for vehicle in VEHICLES:
        detail = pd.read_csv(output / f"signed_cross_track/{vehicle}_signed_cross_track.csv", encoding=CSV_ENCODING, parse_dates=["time_gp_s"])
        ax.plot(detail["time_gp_s"], detail["signed_cross_track_m"], linewidth=0.6, label=vehicle)
    ax.axhline(0, color="black", linewidth=0.7)
    ax.set_ylabel("Signed cross-track (m)")
    ax.legend(ncol=3)
    fig.tight_layout(); fig.savefig(output / "figures/signed_cross_track.png", dpi=160); plt.close(fig)

    fig, ax = plt.subplots(figsize=(7, 4.5))
    for vehicle, group in threshold_summary.groupby("vehicle"):
        ax.plot(group["threshold_m"], group["strict_exceedance_pct"], marker="o", label=vehicle)
    ax.set_xlabel("Threshold (m)"); ax.set_ylabel("Strict exceedance (%)"); ax.legend()
    fig.tight_layout(); fig.savefig(output / "figures/threshold_sensitivity.png", dpi=160); plt.close(fig)

    if validations:
        fig, axes = plt.subplots(2, 1, figsize=(9, 6), sharex=True)
        for ax, rover in zip(axes, ROVERS):
            frame = validations[rover]
            ax.plot(frame.index, frame["heading_error_deg"], linewidth=0.7)
            ax.set_ylabel(f"主站-{rover}\nheading residual (deg)")
        fig.tight_layout(); fig.savefig(output / "figures/baseline_heading_residual.png", dpi=160); plt.close(fig)

    common = common_speed_series(doppler, "doppler_speed_kmh")
    fig, ax = plt.subplots(figsize=(9, 4.5))
    ax.plot(common.index, common["common_median_31s_kmh"], label="Doppler common median")
    ax.set_ylabel("Speed (km/h)"); ax.legend()
    fig.tight_layout(); fig.savefig(output / "figures/doppler_stage_review.png", dpi=160); plt.close(fig)


def technical_review(
    output, signed, threshold, spatial, controls, split, heading, stages, audit
) -> Path:
    robust = spatial.groupby("vehicle")["three_bin_conclusion_consistent"].first().to_dict()
    rb_locked = bool(
        len(audit)
        and audit.loc[
            audit["audit_item"] == "rtklib_rb_candidate_vs_official_dat",
            "locked_for_formal_analysis",
        ].fillna(False).all()
    )
    split_text = (
        ", ".join(f"{r.baseline} {r.status}={int(r.valid_n)}" for r in split.itertuples())
        if rb_locked
        else "未发布；rb 与归档正式 .dat 的非循环一致性门未通过"
    )
    rb_review = (
        "RTKLIB rb 候选已通过归档正式 `.dat` 的三分量一致性门，正式 true-ENU 结果可发布。"
        if rb_locked
        else (
            "RTKLIB rb 候选与当前同配置重放的 rover LLH 可把当前重放 ENU 复原到毫米以内，"
            "但当前重放在部分 FLOAT 历元不能复现 7 月归档正式 `.dat`（最大差见 `coordinate_frame_audit.csv`）。"
            "由于没有保存归档运行对应的独立 rover LLH，不能对旧 `.dat` 完成非循环 rb 证明；"
            "因此 true-ENU、FIX/FLOAT 和方向角正式汇总均按硬门槛阻塞。"
        )
    )
    lines = [
        "# 环形道 Tasks 1–6 技术审查",
        "",
        "## 审查结论",
        "",
        "本轮已完成 signed cross-track、4/5/6/8 m 灵敏度、异常/正常对照、RTKLIB rb 一致性审计和 Doppler 阶段复核。Word 未修改。Task 5 的 true-ENU 正式结果受 rb 硬门槛阻塞，未发布伪结果。",
        "",
        rb_review,
        "",
        "地图为二维 DTM。地图点统一使用 0 m 共同辅助椭球高，字段标记为 `common_auxiliary_only_not_map_truth`；该值只用于水平 ECEF 转换，本文不生成垂向误差或高程结论。",
        "",
        "旧 UTM-grid 基线结果仅保留在 `coordinate_frame_audit.csv` 的历史对照行，不作为正式科学结论。在 rb 门槛解除前，没有任何 FIX/FLOAT 或方向角结果被标记为正式 true-ENU。",
        "",
        "## 数字审查",
        "",
        f"- signed cross-track 有效 N：{', '.join(f'{r.vehicle}={int(r.valid_n)}' for r in signed.itertuples())}。符号由地图正式累计里程正方向定义，绝对值逐历元等于原 `distance_m`。",
        f"- 5 m 严格超限历元：{', '.join(f'{r.vehicle}={int(r.strict_exceedance_epochs)}' for r in threshold[threshold.threshold_m == 5].itertuples())}；等于 5.0000 m 不计入。",
        f"- 25/50/100 m 离散化主要空间结论一致性：{robust}。Jaccard 是分析参数，不是领域标准；不一致时仅作辅助指标。",
        f"- FIX/FLOAT：{split_text}。Q=5 仍不进入该表。",
        f"- Doppler 阶段边界：{', '.join(f'{r.stage}={pd.Timestamp(r.doppler_boundary_gp_s)}' for r in stages.itertuples())}；投影后速度仅交叉核查。",
        "",
        "## 异常/正常对照限制",
        "",
        "异常段先扩展 ±30 s、裁剪并合并，再严格在 Doppler 阶段边界切分。正常窗口按同车、同阶段、等长度无放回匹配；无法安放的窗口标记为 `no_eligible_control`，未缩短、未跨阶段、未静默删除。主表报告 100 个固定种子的匹配率和 P05–P95。Fisher 检验只解释关联，不解释因果。",
        "",
        "## 解状态与字段解释",
        "",
        "Q=1 为 FIX，Q=2 为 FLOAT。`ratio` 统一称为 AR ratio / ambiguity validation ratio，不解释为定位置信度或 Fix 概率。`age` 在正式时段无诊断信息量。rb 未锁定，因此本轮不计算或解释连续 FIX run 与 true-ENU 残差。",
        "",
        "## 速度审查",
        "",
        "阶段边界由三车 Doppler 速度 5 历元中值、三车共同中值和 31 s 中值组合确定；确认窗为 20 s，要求 60% 历元超过阈值。Doppler 拟合残差只表示观测方程内部拟合，不等同于车辆速度真值误差。",
        "",
        "## 可追溯性与停止点",
        "",
        "输入与只读备份的 SHA256 记录于 `input_audit.csv` 和 `manifest.json`。全部新产物位于 `outputs/环形道/revised_analysis/`。本轮按要求停止于 technical review，不进入 Word 修改。",
    ]
    path = output / "technical_review.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def finalize_manifest(output: Path, manifest: dict) -> None:
    outputs = []
    for path in sorted(output.rglob("*")):
        if path.is_file() and path.name != "manifest.json":
            outputs.append(
                {
                    "path": str(path.relative_to(output)),
                    "size_bytes": path.stat().st_size,
                    "sha256": sha256(path),
                }
            )
    manifest.update(
        {
            "formal_interval_gp_s": [str(FORMAL_START), str(FORMAL_END)],
            "map_piece_order": list(MAP_NAMES),
            "loop_length_m": LOOP_LENGTH_M,
            "map_height_convention": HEIGHT_CONVENTION,
            "ratio_terminology": "AR ratio / ambiguity validation ratio",
            "outputs": outputs,
        }
    )
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def run(output_arg: Path | None = None) -> Path:
    output = resolve_revised_output_root(ROOT, output_arg)
    create_output_layout(output)
    _, manifest = backup_and_audit(output)
    matched = load_matched()
    track = build_track()
    if not math.isclose(track.loop_length_m, LOOP_LENGTH_M, abs_tol=0.01):
        raise AssertionError(f"unexpected formal map length: {track.loop_length_m}")
    signed = signed_cross_track_outputs(output, matched, track)
    threshold, spatial = threshold_outputs(output, matched)
    doppler = load_doppler()
    stages, boundaries = doppler_stage_outputs(output, doppler)
    controls, _ = abnormal_control_outputs(output, matched, doppler, boundaries)
    rb_initial, rb_frames = rb_audit(output)
    split, heading, audit, validations = baseline_outputs(output, matched, rb_frames, rb_initial)
    make_figures(output, signed, threshold, validations, doppler)
    technical_review(output, signed, threshold, spatial, controls, split, heading, stages, audit)
    finalize_manifest(output, manifest)
    return output


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    print(run(args.output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
