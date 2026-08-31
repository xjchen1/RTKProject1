"""候选区间局部并行轨道几何核查工具。

本模块只做探索性核查：复用正式 ``S_match``、matched 投影和 signed
cross-track 结果，搜索其它电子地图多段线是否在 C05/C06 内形成连续的近邻
中心线，并输出可复核的区域统计。它不会修改正式地图匹配或 signed 文件。
"""

from __future__ import annotations

from pathlib import Path
from typing import Mapping, Sequence

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
import numpy as np
import pandas as pd


VEHICLES = ("主站", "从站1", "从站2")
REGIONS: dict[str, tuple[float, float]] = {
    "C05": (4550.0, 5400.0),
    "C06": (5850.0, 5950.0),
    # C05 的同量级环段对照；C06 另保留一个 100 m 控制段。
    "control_c05": (7000.0, 7850.0),
    "control_c06": (7000.0, 7100.0),
}

CSV_ENCODING = "utf-8-sig"
REGION_LABELS = {
    "C05": "C05 4550–5400 m",
    "C06": "C06 5850–5950 m",
    "control_c05": "Control 7000–7850 m",
    "control_c06": "Control 7000–7100 m",
}


def _finite(values: object) -> np.ndarray:
    """Return a one-dimensional finite float array."""
    array = pd.to_numeric(pd.Series(values), errors="coerce").to_numpy(float)
    return array[np.isfinite(array)]


def _quantile(values: object, quantile: float) -> float:
    array = _finite(values)
    return float(np.percentile(array, quantile)) if len(array) else np.nan


def _wrap_heading_delta(values: np.ndarray) -> np.ndarray:
    """Wrap degree differences to ``[-180, 180)``."""
    return (np.asarray(values, dtype=float) + 180.0) % 360.0 - 180.0


def add_heading_rates(
    frame: pd.DataFrame,
    *,
    max_gap_s: float = 2.0,
    track_heading_column: str = "track_heading_deg",
    track_rate_prefix: str = "track_heading_rate",
) -> pd.DataFrame:
    """Add heading change rates without crossing gaps.

    ``track_heading_column`` may be the piecewise matched heading or an
    interpolated centerline heading used only for smooth shape auditing.
    """
    required = {"time", "trajectory_heading_deg", track_heading_column}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"frame missing required columns: {sorted(missing)}")
    result = frame.copy()
    times = pd.to_datetime(result["time"], errors="coerce")
    dt_s = times.diff().dt.total_seconds().to_numpy(float)
    valid_dt = np.isfinite(dt_s) & (dt_s > 0.0) & (dt_s <= float(max_gap_s))
    for column, output in (
        ("trajectory_heading_deg", "trajectory_heading_rate_deg_s"),
        (track_heading_column, f"{track_rate_prefix}_deg_s"),
    ):
        values = pd.to_numeric(result[column], errors="coerce").to_numpy(float)
        delta = np.full(len(values), np.nan, dtype=float)
        finite_pair = np.isfinite(values[1:]) & np.isfinite(values[:-1])
        valid = valid_dt.copy()
        valid[0] = False
        valid[1:] &= finite_pair
        delta[valid] = _wrap_heading_delta(values[1:][valid[1:]] - values[:-1][valid[1:]]) / dt_s[valid]
        result[output] = delta
        result[f"{output.replace('_rate_deg_s', '_rate_abs_deg_s')}"] = np.abs(delta)
    track_rate_column = f"{track_rate_prefix}_deg_s"
    difference_prefix = "heading_rate_difference" if track_rate_prefix == "track_heading_rate" else f"heading_rate_difference_{track_rate_prefix}"
    if {"trajectory_heading_rate_deg_s", track_rate_column}.issubset(result.columns):
        result[f"{difference_prefix}_deg_s"] = result["trajectory_heading_rate_deg_s"] - result[track_rate_column]
        result[f"{difference_prefix}_abs_deg_s"] = result[f"{difference_prefix}_deg_s"].abs()
    return result


def interpolate_track_heading(
    station_m: np.ndarray,
    track_station_m: np.ndarray,
    track_easting_m: np.ndarray,
    track_northing_m: np.ndarray,
) -> np.ndarray:
    """Interpolate a continuous formal-centerline tangent heading at S_match.

    The matched segment heading is piecewise constant. For shape-rate auditing,
    use the circular mean of adjacent segment headings at each formal vertex and
    interpolate the unwrapped vertex headings by official mileage. This does not
    alter the formal matched segment or signed result.
    """
    station = np.asarray(station_m, dtype=float)
    track_station = np.asarray(track_station_m, dtype=float)
    east = np.asarray(track_easting_m, dtype=float)
    north = np.asarray(track_northing_m, dtype=float)
    if len(track_station) < 2 or not (len(track_station) == len(east) == len(north)):
        raise ValueError("formal track arrays must have the same length >= 2")
    if np.any(np.diff(track_station) <= 0.0):
        raise ValueError("track_station_m must be strictly increasing")
    segment_heading = np.arctan2(np.diff(east), np.diff(north))
    east_unit = np.sin(segment_heading)
    north_unit = np.cos(segment_heading)
    vertex_east = np.r_[east_unit[0], (east_unit[:-1] + east_unit[1:]) / 2.0, east_unit[-1]]
    vertex_north = np.r_[north_unit[0], (north_unit[:-1] + north_unit[1:]) / 2.0, north_unit[-1]]
    vertex_heading = np.unwrap(np.arctan2(vertex_east, vertex_north))
    interpolated = np.interp(station, track_station, vertex_heading)
    return np.rad2deg(interpolated) % 360.0


def summarize_region_metrics(
    frame: pd.DataFrame,
    region_name: str,
    start_m: float,
    end_m: float,
) -> dict[str, object]:
    """Summarize signed d⊥ and heading difference in one formal-mileage region.

    ``trajectory_track_parallel_score`` is deliberately an exploratory score:
    the fraction of valid heading epochs with ``|Δψ| < 10°``. Cross-track and
    heading valid counts are reported separately because their NaN masks differ.
    """
    required = {"official_station_m", "signed_cross_track_m"}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"frame missing required columns: {sorted(missing)}")
    station = pd.to_numeric(frame["official_station_m"], errors="coerce")
    selected = frame.loc[(station >= float(start_m)) & (station <= float(end_m))].copy()
    signed = _finite(selected["signed_cross_track_m"])
    if "abs_delta_heading_deg" in selected:
        heading = _finite(selected["abs_delta_heading_deg"])
    else:
        heading = np.asarray([], dtype=float)
    shape = _finite(selected["delta_heading_deg"]) if "delta_heading_deg" in selected else np.array([])
    shape_smooth = _finite(selected["delta_heading_shape_smooth_deg"]) if "delta_heading_shape_smooth_deg" in selected else np.array([])
    trajectory_rate = _finite(selected["trajectory_heading_rate_abs_deg_s"]) if "trajectory_heading_rate_abs_deg_s" in selected else np.array([])
    track_rate = _finite(selected["track_heading_rate_abs_deg_s"]) if "track_heading_rate_abs_deg_s" in selected else np.array([])
    rate_difference = _finite(selected["heading_rate_difference_abs_deg_s"]) if "heading_rate_difference_abs_deg_s" in selected else np.array([])
    track_rate_smooth = _finite(selected["track_heading_smooth_rate_abs_deg_s"]) if "track_heading_smooth_rate_abs_deg_s" in selected else np.array([])
    rate_difference_smooth = _finite(selected["heading_rate_difference_track_heading_smooth_rate_abs_deg_s"]) if "heading_rate_difference_track_heading_smooth_rate_abs_deg_s" in selected else np.array([])
    return {
        "region": region_name,
        "mileage_start": float(start_m),
        "mileage_end": float(end_m),
        "N": int(len(signed)),
        "signed_d_mean": float(np.mean(signed)) if len(signed) else np.nan,
        "signed_d_median": float(np.median(signed)) if len(signed) else np.nan,
        "signed_d_std": float(np.std(signed, ddof=1)) if len(signed) > 1 else (0.0 if len(signed) == 1 else np.nan),
        "signed_d_p25": _quantile(signed, 25),
        "signed_d_p75": _quantile(signed, 75),
        "abs_d_p95": _quantile(np.abs(signed), 95),
        "heading_diff_valid_N": int(len(heading)),
        "heading_diff_median": float(np.median(heading)) if len(heading) else np.nan,
        "heading_diff_p95": _quantile(heading, 95),
        "delta_heading_shape_median_deg": float(np.median(shape)) if len(shape) else np.nan,
        "delta_heading_shape_abs_p95_deg": _quantile(np.abs(shape), 95),
        "delta_heading_shape_smooth_median_deg": float(np.median(shape_smooth)) if len(shape_smooth) else np.nan,
        "delta_heading_shape_smooth_abs_p95_deg": _quantile(np.abs(shape_smooth), 95),
        "trajectory_heading_rate_abs_median_deg_s": float(np.median(trajectory_rate)) if len(trajectory_rate) else np.nan,
        "track_heading_segment_rate_abs_median_deg_s": float(np.median(track_rate)) if len(track_rate) else np.nan,
        "track_heading_rate_abs_median_deg_s": float(np.median(track_rate_smooth)) if len(track_rate_smooth) else np.nan,
        "heading_rate_difference_segment_abs_median_deg_s": float(np.median(rate_difference)) if len(rate_difference) else np.nan,
        "heading_rate_difference_abs_median_deg_s": float(np.median(rate_difference_smooth)) if len(rate_difference_smooth) else np.nan,
        "heading_lt_5deg_ratio": float(np.mean(heading < 5.0)) if len(heading) else np.nan,
        "heading_lt_10deg_ratio": float(np.mean(heading < 10.0)) if len(heading) else np.nan,
        "heading_lt_15deg_ratio": float(np.mean(heading < 15.0)) if len(heading) else np.nan,
        "trajectory_track_parallel_score": float(np.mean(heading < 10.0)) if len(heading) else np.nan,
    }


def classify_second_track_evidence(
    *,
    stable_bias: bool,
    parallel_score: float,
    independent_line: bool,
    distance_reduction: bool,
    is_control: bool,
) -> str:
    """Apply the cautious ``strong/moderate/weak/none`` evidence labels."""
    if is_control or not stable_bias:
        return "none" if is_control else "weak"
    score = float(parallel_score) if np.isfinite(parallel_score) else 0.0
    if independent_line and distance_reduction and score >= 0.75:
        return "strong"
    if score >= 0.75:
        return "moderate"
    return "weak"


def _point_to_polyline_distance(point: np.ndarray, polyline: np.ndarray) -> float:
    """Nearest distance from one XY point to a finite polyline."""
    if len(polyline) < 2:
        return np.nan
    start = polyline[:-1]
    vector = polyline[1:] - start
    denom = np.einsum("ij,ij->i", vector, vector)
    valid = denom > 1e-12
    if not np.any(valid):
        return np.nan
    vector = vector[valid]
    start = start[valid]
    denom = denom[valid]
    t = np.einsum("ij,ij->i", np.broadcast_to(point, start.shape) - start, vector) / denom
    t = np.clip(t, 0.0, 1.0)
    projected = start + t[:, None] * vector
    return float(np.min(np.linalg.norm(projected - point, axis=1)))


def _contiguous_close_fraction(distances: np.ndarray, cumulative: np.ndarray, threshold: float) -> tuple[float, float]:
    """Return longest close arc fraction and close-sample fraction."""
    if len(distances) == 0:
        return 0.0, 0.0
    close = np.asarray(distances <= threshold, dtype=bool)
    sample_fraction = float(np.mean(close))
    if not np.any(close):
        return 0.0, sample_fraction
    best_span = 0.0
    run_start = None
    for index, flag in enumerate(np.r_[close, False]):
        if flag and run_start is None:
            run_start = index
        elif not flag and run_start is not None:
            run_end = index - 1
            best_span = max(best_span, float(cumulative[run_end] - cumulative[run_start]))
            run_start = None
    total = float(cumulative[-1]) if len(cumulative) else 0.0
    return (best_span / total if total > 1e-12 else 0.0), sample_fraction


def search_independent_map_lines(
    formal_xy: np.ndarray,
    other_lines: Mapping[str, np.ndarray],
    *,
    max_distance_m: float = 15.0,
    min_contiguous_fraction: float = 0.60,
) -> pd.DataFrame:
    """Search non-formal polylines for continuous proximity to a formal line.

    The continuity test uses arc-length coverage rather than only the number of
    close vertices. This prevents an endpoint or a short branch touching the
    formal line from being reported as a parallel centerline.
    """
    formal = np.asarray(formal_xy, dtype=float)
    if formal.ndim != 2 or formal.shape[1] != 2 or len(formal) < 2:
        raise ValueError("formal_xy must be an (N, 2) array with N >= 2")
    rows: list[dict[str, object]] = []
    for source_file, raw_line in other_lines.items():
        line = np.asarray(raw_line, dtype=float)
        line = line[np.isfinite(line).all(axis=1)] if line.ndim == 2 else np.empty((0, 2))
        if line.ndim != 2 or line.shape[1] != 2 or len(line) < 2:
            rows.append({"source_file": source_file, "point_count": int(len(line)), "continuous_candidate": False})
            continue
        distances = np.asarray([_point_to_polyline_distance(point, formal) for point in line])
        cumulative = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))]
        span_fraction, sample_fraction = _contiguous_close_fraction(
            distances, cumulative, float(max_distance_m)
        )
        close_count = int(np.sum(distances <= max_distance_m))
        continuous = bool(
            close_count >= 2
            and span_fraction >= float(min_contiguous_fraction)
        )
        rows.append(
            {
                "source_file": source_file,
                "point_count": int(len(line)),
                "min_distance_m": float(np.min(distances)),
                "median_distance_m": float(np.median(distances)),
                "p95_distance_m": float(np.percentile(distances, 95)),
                "within_5m_count": int(np.sum(distances <= 5.0)),
                "within_10m_count": int(np.sum(distances <= 10.0)),
                "within_15m_count": int(np.sum(distances <= 15.0)),
                "close_sample_fraction": sample_fraction,
                "continuous_close_span_fraction": span_fraction,
                "continuous_candidate": continuous,
            }
        )
    return pd.DataFrame(rows)


def bin_region_statistics(
    frame: pd.DataFrame,
    start_m: float,
    end_m: float,
    *,
    bin_width_m: float = 50.0,
) -> pd.DataFrame:
    """Compute 50 m median/IQR rows for one region and one vehicle."""
    station = pd.to_numeric(frame["official_station_m"], errors="coerce")
    selected = frame.loc[(station >= start_m) & (station <= end_m)].copy()
    edges = np.arange(start_m, end_m, bin_width_m, dtype=float)
    if len(edges) == 0 or edges[-1] < end_m:
        edges = np.r_[edges, float(end_m)]
    rows = []
    for index, left in enumerate(edges[:-1]):
        right = float(edges[index + 1])
        mask = (station.loc[selected.index] >= left) & (
            station.loc[selected.index] <= right if index == len(edges) - 2 else station.loc[selected.index] < right
        )
        part = selected.loc[mask]
        signed = _finite(part["signed_cross_track_m"])
        heading = _finite(part["abs_delta_heading_deg"]) if "abs_delta_heading_deg" in part else np.array([])
        rows.append(
            {
                "mileage_bin_start": float(left),
                "mileage_bin_end": right,
                "count_cross_track": int(len(signed)),
                "signed_median": float(np.median(signed)) if len(signed) else np.nan,
                "signed_p25": _quantile(signed, 25),
                "signed_p75": _quantile(signed, 75),
                "count_heading": int(len(heading)),
                "heading_abs_median_deg": float(np.median(heading)) if len(heading) else np.nan,
                "heading_abs_p25_deg": _quantile(heading, 25),
                "heading_abs_p75_deg": _quantile(heading, 75),
            }
        )
    return pd.DataFrame(rows)


def _plot_region_backgrounds(ax: plt.Axes, *, include_control: bool = True) -> None:
    ax.axvspan(*REGIONS["C05"], color="#ead7a1", alpha=0.20, zorder=0)
    ax.axvspan(*REGIONS["C06"], color="#ead7a1", alpha=0.20, zorder=0)
    if include_control:
        ax.axvspan(*REGIONS["control_c05"], color="#d8dee8", alpha=0.22, zorder=0)


def plot_candidate_cross_track_profile(
    frames: Mapping[str, pd.DataFrame],
    output_path: Path,
    *,
    xlim: tuple[float, float] = (4300.0, 7900.0),
    y_limit: float | None = None,
) -> None:
    """Plot selected-region signed d⊥ epochs and 50 m median/IQR."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig, axes = plt.subplots(3, 1, figsize=(13.5, 10.5), sharex=True, constrained_layout=True)
    color = "#2f6f9f"
    for ax, vehicle in zip(axes, VEHICLES):
        frame = frames[vehicle]
        selected = frame.loc[
            (frame["official_station_m"] >= xlim[0]) & (frame["official_station_m"] <= xlim[1])
        ]
        ax.scatter(selected["official_station_m"], selected["signed_cross_track_m"], s=7, alpha=0.20, color=color, rasterized=True)
        for region in ("C05", "C06", "control_c05"):
            start, end = REGIONS[region]
            stats = bin_region_statistics(frame, start, end)
            valid = stats["signed_median"].notna()
            if valid.any():
                center = (stats.loc[valid, "mileage_bin_start"] + stats.loc[valid, "mileage_bin_end"]) / 2.0
                ax.fill_between(center, stats.loc[valid, "signed_p25"], stats.loc[valid, "signed_p75"], color=color, alpha=0.14)
                ax.plot(center, stats.loc[valid, "signed_median"], color=color, linewidth=1.7)
        ax.axhline(0.0, color="#222222", linewidth=0.8)
        ax.axhline(5.0, color="#777777", linestyle="--", linewidth=0.8)
        ax.axhline(-5.0, color="#777777", linestyle="--", linewidth=0.8)
        _plot_region_backgrounds(ax)
        ax.set_ylabel("signed d⊥ / m")
        ax.set_title(vehicle, loc="left", fontsize=12)
        ax.grid(True, alpha=0.20)
        ax.set_xlim(*xlim)
        if y_limit is not None:
            ax.set_ylim(-y_limit, y_limit)
    axes[0].legend(
        handles=[
            Line2D([0], [0], marker="o", color="w", markerfacecolor=color, alpha=0.55, markersize=5, label="逐历元点"),
            Line2D([0], [0], color=color, linewidth=1.7, label="50 m median"),
            Patch(facecolor=color, alpha=0.14, label="P25–P75"),
            Patch(facecolor="#ead7a1", alpha=0.30, label="C05/C06"),
            Patch(facecolor="#d8dee8", alpha=0.30, label="对照段"),
        ],
        fontsize=8,
        loc="upper right",
        ncol=2,
    )
    axes[-1].set_xlabel("正式累计里程 S_match / m")
    fig.suptitle("候选区间 signed d⊥ 空间剖面", fontsize=15)
    fig.savefig(output_path, dpi=180, facecolor="white")
    plt.close(fig)


def plot_candidate_heading_profile(
    frames: Mapping[str, pd.DataFrame],
    output_path: Path,
    *,
    xlim: tuple[float, float] = (4300.0, 7900.0),
    y_limit: float | None = None,
) -> None:
    """Plot selected-region absolute heading differences and 50 m summaries."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig, axes = plt.subplots(3, 1, figsize=(13.5, 10.5), sharex=True, constrained_layout=True)
    color = "#b56a3c"
    for ax, vehicle in zip(axes, VEHICLES):
        frame = frames[vehicle]
        selected = frame.loc[
            (frame["official_station_m"] >= xlim[0]) & (frame["official_station_m"] <= xlim[1])
        ]
        ax.scatter(selected["official_station_m"], selected["abs_delta_heading_deg"], s=7, alpha=0.18, color=color, rasterized=True)
        for region in ("C05", "C06", "control_c05"):
            start, end = REGIONS[region]
            stats = bin_region_statistics(frame, start, end)
            valid = stats["heading_abs_median_deg"].notna()
            if valid.any():
                center = (stats.loc[valid, "mileage_bin_start"] + stats.loc[valid, "mileage_bin_end"]) / 2.0
                ax.fill_between(center, stats.loc[valid, "heading_abs_p25_deg"], stats.loc[valid, "heading_abs_p75_deg"], color=color, alpha=0.14)
                ax.plot(center, stats.loc[valid, "heading_abs_median_deg"], color=color, linewidth=1.7)
        ax.axhline(5.0, color="#666666", linestyle="--", linewidth=0.8)
        ax.axhline(10.0, color="#333333", linestyle="--", linewidth=0.8)
        _plot_region_backgrounds(ax)
        ax.set_ylabel("|Δψ| / deg")
        ax.set_title(vehicle, loc="left", fontsize=12)
        ax.grid(True, alpha=0.20)
        ax.set_xlim(*xlim)
        if y_limit is not None:
            ax.set_ylim(0.0, y_limit)
    axes[0].legend(
        handles=[
            Line2D([0], [0], marker="o", color="w", markerfacecolor=color, alpha=0.55, markersize=5, label="逐历元点"),
            Line2D([0], [0], color=color, linewidth=1.7, label="50 m median"),
            Patch(facecolor=color, alpha=0.14, label="P25–P75"),
            Patch(facecolor="#ead7a1", alpha=0.30, label="C05/C06"),
            Patch(facecolor="#d8dee8", alpha=0.30, label="对照段"),
        ],
        fontsize=8,
        loc="upper right",
        ncol=2,
    )
    axes[-1].set_xlabel("正式累计里程 S_match / m")
    fig.suptitle("候选区间轨迹航向—轨道切线航向差空间剖面", fontsize=15)
    fig.savefig(output_path, dpi=180, facecolor="white")
    plt.close(fig)


def _legend_handles() -> list[object]:
    return [
        Line2D([0], [0], marker="o", color="w", markerfacecolor="#2878a8", markersize=6, label="轨迹点（正/左侧）"),
        Line2D([0], [0], marker="o", color="w", markerfacecolor="#c27a43", markersize=6, label="轨迹点（负/右侧）"),
        Line2D([0], [0], color="#202020", linewidth=1.8, label="正式电子地图中心线"),
        Patch(facecolor="#ead7a1", alpha=0.35, label="候选区间"),
    ]


def plot_candidate_region_geometry(
    track_xy: np.ndarray | Mapping[str, np.ndarray],
    matched_frames: Mapping[str, pd.DataFrame],
    output_path: Path,
    *,
    region_ranges: Mapping[str, tuple[float, float]] | None = None,
    independent_lines: Mapping[str, np.ndarray] | None = None,
) -> None:
    """Plot C05/C06 in real UTM coordinates with projection connectors."""
    ranges = region_ranges or {"C05": REGIONS["C05"], "C06": REGIONS["C06"]}
    independent_lines = independent_lines or {}
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig, axes = plt.subplots(2, 3, figsize=(16.5, 9.5), constrained_layout=True)
    for row, (region, (start, end)) in enumerate(ranges.items()):
        if isinstance(track_xy, Mapping):
            centerline = np.asarray(track_xy[region], dtype=float)
        else:
            map_mask = np.isfinite(track_xy).all(axis=1)
            centerline = track_xy[map_mask]
        # Use the global centerline for nearest plotting bounds, then restrict by
        # vehicle point extents below; this keeps the UTM geometry unwarped.
        for col, vehicle in enumerate(VEHICLES):
            ax = axes[row, col]
            frame = matched_frames[vehicle]
            station = pd.to_numeric(frame["official_station_m"], errors="coerce")
            part = frame.loc[(station >= start) & (station <= end)].copy()
            signed = pd.to_numeric(part.get("signed_cross_track_m"), errors="coerce")
            pos = signed >= 0
            if len(part):
                ax.scatter(part.loc[pos, "utm_e_m"], part.loc[pos, "utm_n_m"], s=8, alpha=0.28, color="#2878a8", rasterized=True)
                ax.scatter(part.loc[~pos, "utm_e_m"], part.loc[~pos, "utm_n_m"], s=8, alpha=0.28, color="#c27a43", rasterized=True)
                step = max(1, len(part) // 160)
                connector = part.iloc[::step]
                arrow_e = []
                arrow_n = []
                arrow_u = []
                arrow_v = []
                arrow_colors = []
                for _, point in connector.iterrows():
                    if np.isfinite([point.get("utm_e_m"), point.get("utm_n_m"), point.get("proj_utm_e_m"), point.get("proj_utm_n_m")]).all():
                        color = "#2878a8" if float(point.get("signed_cross_track_m", 0.0)) >= 0 else "#c27a43"
                        ax.plot([point["proj_utm_e_m"], point["utm_e_m"]], [point["proj_utm_n_m"], point["utm_n_m"]], color=color, alpha=0.18, linewidth=0.55)
                        arrow_e.append(float(point["proj_utm_e_m"]))
                        arrow_n.append(float(point["proj_utm_n_m"]))
                        arrow_u.append(float(point["utm_e_m"] - point["proj_utm_e_m"]))
                        arrow_v.append(float(point["utm_n_m"] - point["proj_utm_n_m"]))
                        arrow_colors.append(color)
                if arrow_e:
                    ax.quiver(
                        arrow_e, arrow_n, arrow_u, arrow_v,
                        color=arrow_colors, angles="xy", scale_units="xy", scale=1.0,
                        width=0.0018, headwidth=3.5, headlength=4.0,
                        alpha=0.32, zorder=3,
                    )
            # When callers provide a region slice, retain the complete exact
            # formal path. Otherwise infer a local path from projection bounds.
            center_mask = np.zeros(len(centerline), dtype=bool)
            if len(centerline) and not isinstance(track_xy, Mapping):
                # Station-to-point lookup is supplied by callers through the
                # matched projection extents; retaining all centerline points in
                # a local bounding box avoids a misleading off-scale global plot.
                if len(part):
                    e0, e1 = float(part["proj_utm_e_m"].min()), float(part["proj_utm_e_m"].max())
                    n0, n1 = float(part["proj_utm_n_m"].min()), float(part["proj_utm_n_m"].max())
                    pad = 12.0
                    center_mask = (centerline[:, 0] >= e0 - pad) & (centerline[:, 0] <= e1 + pad) & (centerline[:, 1] >= n0 - pad) & (centerline[:, 1] <= n1 + pad)
            local = centerline[center_mask] if center_mask.sum() >= 2 else centerline
            if len(local) >= 2:
                ax.plot(local[:, 0], local[:, 1], color="#202020", linewidth=1.8, zorder=2)
            for source_file, line in independent_lines.items():
                if len(line) >= 2:
                    ax.plot(line[:, 0], line[:, 1], color="#5a8f65", linestyle="--", linewidth=1.2, alpha=0.75)
            ax.set_aspect("equal", adjustable="box")
            ax.grid(True, alpha=0.18)
            ax.set_title(f"{region} · {vehicle}", fontsize=11)
            ax.set_xlabel("UTM Easting / m")
            ax.set_ylabel("UTM Northing / m")
            if len(part):
                e_values = np.r_[part["utm_e_m"].to_numpy(float), part["proj_utm_e_m"].to_numpy(float)]
                n_values = np.r_[part["utm_n_m"].to_numpy(float), part["proj_utm_n_m"].to_numpy(float)]
                e_values = e_values[np.isfinite(e_values)]; n_values = n_values[np.isfinite(n_values)]
                if len(e_values) and len(n_values):
                    epad = max(5.0, (e_values.max() - e_values.min()) * 0.08)
                    npad = max(5.0, (n_values.max() - n_values.min()) * 0.08)
                    ax.set_xlim(e_values.min() - epad, e_values.max() + epad)
                    ax.set_ylim(n_values.min() - npad, n_values.max() + npad)
    axes[0, 0].legend(handles=_legend_handles(), fontsize=8, loc="best")
    fig.suptitle("C05/C06 候选区间轨道几何核查（真实 UTM 比例）", fontsize=15)
    fig.savefig(output_path, dpi=180, facecolor="white")
    plt.close(fig)
