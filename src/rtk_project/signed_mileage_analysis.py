"""按正式累计里程分析三车有符号垂直轨道方向误差。"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Mapping, Optional

import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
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


def load_analysis_inputs(project_root: Path) -> AnalysisInputs:
    """读取三车正式 signed/matched CSV，并在返回前逐行核对。"""
    signed_root = (
        project_root
        / "outputs/环形道/revised_analysis/signed_cross_track"
    )
    matched_root = (
        project_root
        / "outputs/环形道/reports/utm_formal/map_validation"
    )
    manifest_path = (
        project_root / "outputs/环形道/revised_analysis/manifest.json"
    )
    loop_length_m = load_loop_length(manifest_path)
    signed_paths = {
        vehicle: signed_root / f"{vehicle}_signed_cross_track.csv"
        for vehicle in VEHICLES
    }
    matched_paths = {
        vehicle: matched_root / f"{vehicle}_正式运动段_matched_points.csv"
        for vehicle in VEHICLES
    }
    frames = {}
    for vehicle in VEHICLES:
        signed = pd.read_csv(
            signed_paths[vehicle],
            encoding="utf-8-sig",
            parse_dates=["time_gp_s"],
        )
        matched = pd.read_csv(
            matched_paths[vehicle],
            encoding="utf-8-sig",
            parse_dates=["time"],
        )
        validate_vehicle_sources(
            signed,
            matched,
            vehicle,
            signed_paths[vehicle],
            matched_paths[vehicle],
            loop_length_m,
        )
        frames[vehicle] = signed
    return AnalysisInputs(
        frames=frames,
        loop_length_m=loop_length_m,
        signed_paths=signed_paths,
        matched_paths=matched_paths,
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


def symmetric_y_limit(frames: Mapping[str, pd.DataFrame]) -> float:
    """返回含 5% 留白并向外取整的零对称纵轴半宽。"""
    max_abs = max(
        float(frame["signed_cross_track_m"].abs().max())
        for frame in frames.values()
    )
    return float(np.ceil(1.05 * max_abs))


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
        raise InputConsistencyError("no supported local CJK font found")
    plt.rcParams.update({"font.family": selected, "axes.unicode_minus": False})
    return selected


def _interval_plot_pieces(
    start: float,
    end: float,
    crosses_loop_origin: bool,
    loop_length_m: float,
) -> list[tuple[float, float]]:
    if crosses_loop_origin:
        return [(start, loop_length_m), (0.0, end)]
    return [(start, end)]


def _mileage_ticks(
    loop_length_m: float,
    regular_step_m: float = 1000.0,
    minimum_endpoint_gap_m: float = 500.0,
) -> list[float]:
    """生成含闭环精确终点、且避免末端标签过密的里程刻度。"""
    ticks = list(np.arange(0.0, float(loop_length_m), regular_step_m))
    if (
        len(ticks) > 1
        and float(loop_length_m) - ticks[-1] < minimum_endpoint_gap_m
    ):
        ticks.pop()
    if not ticks or not np.isclose(ticks[-1], loop_length_m):
        ticks.append(float(loop_length_m))
    return [float(tick) for tick in ticks]


def plot_signed_error_mileage(
    frames: Mapping[str, pd.DataFrame],
    binned: pd.DataFrame,
    intervals: pd.DataFrame,
    loop_length_m: float,
    upper_half: tuple[float, float],
    output_path: Path,
    *,
    show_candidates: bool,
    y_limit_m: float,
) -> None:
    """用同一绘图函数输出基础图或候选区间诊断图。"""
    _configure_cjk_font()
    blue_point = "#2F6B9A"
    blue_line = "#174A73"
    blue_iqr = "#79A9D1"
    # Keep the two spatial encodings deliberately distinct: the upper-half
    # region is a cool blue-gray map-derived background, while the candidate
    # intervals use a warm orange accent with visible boundaries and labels.
    upper_gray = "#B8C7D8"
    upper_edge = "#6E8298"
    candidate_gold = "#E8A23A"
    candidate_edge = "#A95F12"
    ink = "#343A40"
    threshold_gray = "#6C757D"

    fig, axes = plt.subplots(
        3,
        1,
        figsize=(14, 12),
        sharex=True,
        sharey=True,
        facecolor="white",
    )
    clipped_counts: list[tuple[str, int, int]] = []
    for ax, vehicle in zip(axes, VEHICLES):
        source = frames[vehicle]
        stats = binned[
            (binned["vehicle"] == vehicle) & binned["count"].gt(0)
        ].copy()
        centers = (
            stats["mileage_bin_start"].to_numpy(dtype=float)
            + stats["mileage_bin_end"].to_numpy(dtype=float)
        ) / 2.0

        ax.axvspan(
            upper_half[0],
            upper_half[1],
            facecolor=upper_gray,
            alpha=0.34,
            zorder=0,
        )
        for boundary in upper_half:
            ax.axvline(
                boundary,
                color=upper_edge,
                linewidth=1.1,
                linestyle=(0, (3, 2)),
                alpha=0.88,
                zorder=1,
            )
        if show_candidates:
            for candidate_index, row in enumerate(
                intervals.itertuples(index=False)
            ):
                pieces = _interval_plot_pieces(
                    float(row.start_mileage),
                    float(row.end_mileage),
                    bool(row.crosses_loop_origin),
                    float(loop_length_m),
                )
                for start, end in pieces:
                    ax.axvspan(
                        start,
                        end,
                        facecolor=candidate_gold,
                        alpha=0.34,
                        edgecolor=candidate_edge,
                        linewidth=0.9,
                        zorder=1,
                    )
                    # Label every candidate directly on every vehicle panel;
                    # the labels remain readable even when the plot is scaled
                    # down for a report or slide.
                    ax.text(
                        (start + end) / 2.0,
                        0.95 if candidate_index % 2 == 0 else 0.87,
                        str(row.interval_id),
                        transform=ax.get_xaxis_transform(),
                        ha="center",
                        va="top",
                        fontsize=8.5,
                        fontweight="bold",
                        color=candidate_edge,
                        bbox=dict(
                            boxstyle="round,pad=0.14",
                            facecolor="white",
                            edgecolor="none",
                            alpha=0.72,
                        ),
                        zorder=7,
                    )

        ax.text(
            upper_half[0] + 55.0,
            0.985,
            f"几何上半环 {upper_half[0]:.0f}–{upper_half[1]:.0f} m",
            transform=ax.get_xaxis_transform(),
            ha="left",
            va="top",
            fontsize=8.5,
            color=upper_edge,
            fontweight="bold",
            bbox=dict(
                boxstyle="round,pad=0.16",
                facecolor="white",
                edgecolor=upper_edge,
                linewidth=0.6,
                alpha=0.82,
            ),
            zorder=7,
        )

        source_x = source["official_station_m"].to_numpy(dtype=float)
        source_y = source["signed_cross_track_m"].to_numpy(dtype=float)
        ax.scatter(
            source_x,
            source_y,
            s=10,
            alpha=0.25,
            color=blue_point,
            edgecolors="none",
            rasterized=True,
            zorder=2,
        )
        high_mask = source_y > float(y_limit_m)
        low_mask = source_y < -float(y_limit_m)
        high_count = int(np.sum(high_mask))
        low_count = int(np.sum(low_mask))
        clipped_counts.append((vehicle, high_count, low_count))
        if high_count:
            ax.scatter(
                source_x[high_mask],
                np.full(high_count, float(y_limit_m) * 0.985),
                marker="^",
                s=28,
                color=candidate_edge,
                edgecolors="white",
                linewidths=0.5,
                clip_on=False,
                zorder=8,
            )
        if low_count:
            ax.scatter(
                source_x[low_mask],
                np.full(low_count, -float(y_limit_m) * 0.985),
                marker="v",
                s=28,
                color=candidate_edge,
                edgecolors="white",
                linewidths=0.5,
                clip_on=False,
                zorder=8,
            )
        if high_count or low_count:
            ax.text(
                0.995,
                0.035,
                f"超出显示范围：+{high_count} / -{low_count} 点",
                transform=ax.transAxes,
                ha="right",
                va="bottom",
                fontsize=8.5,
                color=candidate_edge,
                bbox=dict(
                    boxstyle="round,pad=0.16",
                    facecolor="white",
                    edgecolor=candidate_edge,
                    linewidth=0.5,
                    alpha=0.82,
                ),
                zorder=8,
            )
        ax.fill_between(
            centers,
            stats["p25"].to_numpy(dtype=float),
            stats["p75"].to_numpy(dtype=float),
            color=blue_iqr,
            alpha=0.22,
            linewidth=0.0,
            zorder=3,
        )
        ax.plot(
            centers,
            stats["median"].to_numpy(dtype=float),
            color=blue_line,
            linewidth=1.8,
            zorder=4,
        )
        ax.axhline(0.0, color=ink, linewidth=1.0, zorder=5)
        ax.axhline(
            5.0,
            color=threshold_gray,
            linewidth=1.0,
            linestyle="--",
            zorder=5,
        )
        ax.axhline(
            -5.0,
            color=threshold_gray,
            linewidth=1.0,
            linestyle="--",
            zorder=5,
        )
        ax.set_title(vehicle, loc="left", fontsize=13, color=ink, pad=6)
        ax.set_ylabel("有符号垂直轨道方向误差 / m", fontsize=11)
        ax.set_xlim(0.0, float(loop_length_m))
        ax.set_ylim(-float(y_limit_m), float(y_limit_m))
        ax.grid(
            axis="both", color="#D9DEE5", linewidth=0.6, alpha=0.65
        )
        ax.set_axisbelow(True)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    xticks = _mileage_ticks(loop_length_m)
    axes[-1].set_xticks(xticks)
    axes[-1].set_xticklabels(
        [f"{tick:.0f}" if tick < loop_length_m else f"{tick:.1f}" for tick in xticks]
    )
    tick_labels = axes[-1].get_xticklabels()
    tick_labels[0].set_horizontalalignment("left")
    tick_labels[-1].set_horizontalalignment("right")
    axes[-1].set_xlabel("正式累计里程 S_match / m", fontsize=12)
    fig.suptitle(
        "有符号垂直轨道方向误差—正式累计里程",
        fontsize=17,
        y=0.988,
        color=ink,
    )

    handles = [
        Line2D(
            [],
            [],
            marker="o",
            linestyle="none",
            color=blue_point,
            alpha=0.55,
            label="逐历元",
        ),
        Line2D([], [], color=blue_line, linewidth=1.8, label="50 m 中位数"),
        Patch(facecolor=blue_iqr, alpha=0.22, label="P25–P75"),
        Line2D([], [], color=ink, linewidth=1.0, label="0 m"),
        Line2D(
            [],
            [],
            color=threshold_gray,
            linewidth=1.0,
            linestyle="--",
            label="±5 m 工程筛查阈值",
        ),
        Patch(
            facecolor=upper_gray,
            edgecolor=upper_edge,
            linewidth=0.8,
            alpha=0.55,
            label=f"几何上半环（{upper_half[0]:.0f}–{upper_half[1]:.0f} m）",
        ),
    ]
    if show_candidates:
        handles.append(
            Patch(
                facecolor=candidate_gold,
                edgecolor=candidate_edge,
                linewidth=0.8,
                alpha=0.55,
                label="空间集中偏置候选区间（C01–C06）",
            )
        )
    if any(high or low for _, high, low in clipped_counts):
        handles.append(
            Line2D(
                [],
                [],
                marker="^",
                linestyle="none",
                color=candidate_edge,
                markeredgecolor="white",
                markeredgewidth=0.5,
                markersize=6,
                label=f"超出显示范围 ±{y_limit_m:.0f} m 的点",
            )
        )
    fig.legend(
        handles=handles,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.957),
        ncol=4,
        frameon=False,
        fontsize=10,
    )
    footer_text = (
        "正值：相对正式累计里程递增方向位于轨道中心线左侧；负值：位于右侧。"
        "±5 m 为当前工程筛查阈值。"
    )
    if any(high or low for _, high, low in clipped_counts):
        footer_text += (
            f"  本图为细节放大版，纵轴显示范围为 ±{y_limit_m:.0f} m；"
            "边界三角表示超出显示范围的逐历元点。"
        )
    fig.text(
        0.5,
        0.014,
        footer_text,
        ha="center",
        fontsize=10,
        color=ink,
    )
    fig.subplots_adjust(
        left=0.09, right=0.985, bottom=0.075, top=0.90, hspace=0.20
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=260, facecolor="white")
    plt.close(fig)


def _format_markdown_table(
    columns: list[str], rows: list[list[object]]
) -> str:
    header = "| " + " | ".join(columns) + " |"
    separator = "|" + "|".join("---" for _ in columns) + "|"
    body = ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join([header, separator, *body])


def _whole_loop_rows(inputs: AnalysisInputs) -> tuple[list[list[object]], dict[str, int]]:
    rows = []
    signs = {}
    for vehicle in VEHICLES:
        values = inputs.frames[vehicle]["signed_cross_track_m"].to_numpy(
            dtype=float
        )
        median = float(np.median(values))
        sign = _dominant_sign(median)
        signs[vehicle] = sign
        rows.append(
            [
                vehicle,
                len(values),
                f"{np.mean(values):.3f}",
                f"{median:.3f}",
                f"{np.mean(values > 0.0):.1%}",
                f"{np.mean(values < 0.0):.1%}",
            ]
        )
    return rows, signs


def _opposite_bin_text(binned: pd.DataFrame, vehicle: str, sign: int) -> str:
    rows = binned[
        (binned["vehicle"] == vehicle)
        & binned["count"].gt(0)
        & binned["dominant_sign"].eq(-sign)
    ]
    if rows.empty:
        return "无反号中位数分箱"
    ranges = [
        f"{row.mileage_bin_start:.0f}–{row.mileage_bin_end:.0f} m"
        for row in rows.itertuples(index=False)
    ]
    return "、".join(ranges)


def _candidate_interval_rows(
    intervals: pd.DataFrame, candidate_bins: pd.DataFrame, loop_length_m: float
) -> list[list[object]]:
    rows = []
    for interval in intervals.itertuples(index=False):
        if bool(interval.crosses_loop_origin):
            mask = candidate_bins["candidate_bin"] & (
                candidate_bins["mileage_bin_start"].ge(interval.start_mileage)
                | candidate_bins["mileage_bin_end"].le(interval.end_mileage)
            )
            range_text = (
                f"{interval.start_mileage:.0f}–{loop_length_m:.1f} / "
                f"0–{interval.end_mileage:.0f} m（跨 0/L）"
            )
        else:
            mask = (
                candidate_bins["candidate_bin"]
                & candidate_bins["mileage_bin_start"].ge(
                    interval.start_mileage
                )
                & candidate_bins["mileage_bin_end"].le(interval.end_mileage)
            )
            range_text = (
                f"{interval.start_mileage:.0f}–{interval.end_mileage:.0f} m"
            )
        selected = candidate_bins.loc[mask]
        minimum_ratios = [
            float(selected[column].min())
            for column in (
                "base_same_sign_ratio",
                "rover1_same_sign_ratio",
                "rover2_same_sign_ratio",
            )
        ]
        rows.append(
            [
                interval.interval_id,
                range_text,
                int(interval.number_of_bins),
                "+1（左）" if int(interval.common_sign) == 1 else "-1（右）",
                f"{interval.median_typical_bias:.3f}",
                "/".join(f"{ratio:.1%}" for ratio in minimum_ratios),
            ]
        )
    return rows


def build_analysis_notes(
    inputs: AnalysisInputs,
    binned: pd.DataFrame,
    candidate_bins: pd.DataFrame,
    intervals: pd.DataFrame,
    region_summary: pd.DataFrame,
    derived_upper_half: tuple[float, float],
    fixed_upper_half: tuple[float, float],
    y_limit_m: float,
) -> str:
    """由保存的统计表生成面向实验报告的谨慎分析说明。"""
    q75 = float(candidate_bins["Q75_bias"].dropna().iloc[0])
    whole_rows, whole_signs = _whole_loop_rows(inputs)
    whole_table = _format_markdown_table(
        ["vehicle", "N", "signed mean / m", "signed median / m", "positive ratio", "negative ratio"],
        whole_rows,
    )
    source_lines = [
        f"- {vehicle}: `{inputs.signed_paths[vehicle]}`，{len(inputs.frames[vehicle])} 个历元；"
        f"对应 matched 文件 `{inputs.matched_paths[vehicle]}`。"
        for vehicle in VEHICLES
    ]
    reverse_lines = [
        f"- {vehicle}: {_opposite_bin_text(binned, vehicle, whole_signs[vehicle])}。"
        for vehicle in VEHICLES
    ]

    interval_rows = _candidate_interval_rows(
        intervals, candidate_bins, inputs.loop_length_m
    )
    interval_table = (
        _format_markdown_table(
            [
                "ID",
                "正式里程",
                "连续箱数",
                "共同符号",
                "典型偏置中位数 / m",
                "三车同号率（主/从1/从2）",
            ],
            interval_rows,
        )
        if interval_rows
        else "没有区间同时满足全部探索性判据。"
    )
    if intervals.empty:
        priority_text = "当前没有可排序的空间集中偏置候选区间。"
        upper_overlap_text = "当前没有候选区间可用于评价与几何上半环的重叠。"
    else:
        longest = intervals.nlargest(2, "number_of_bins").sort_values(
            "start_mileage"
        )
        longest_ranges = []
        for row in longest.itertuples(index=False):
            if bool(row.crosses_loop_origin):
                longest_ranges.append(
                    f"{row.start_mileage:.0f}–{inputs.loop_length_m:.1f} / "
                    f"0–{row.end_mileage:.0f} m"
                )
            else:
                longest_ranges.append(
                    f"{row.start_mileage:.0f}–{row.end_mileage:.0f} m"
                )
        priority_text = (
            "按连续候选分箱数排序，最值得优先核查的里程段为 "
            + "、".join(longest_ranges)
            + "。"
        )
        upper_overlap_text = (
            "全部候选区间均完全落在几何上半环范围内。"
            if intervals["overlap_upper_half_ratio"].eq(1.0).all()
            else "部分候选区间与几何上半环重叠，具体比例见候选区间 CSV。"
        )

    region_rows = []
    upper_more_concentrated = True
    for vehicle in VEHICLES:
        vehicle_rows = region_summary[region_summary["vehicle"] == vehicle]
        upper = vehicle_rows[vehicle_rows["region"] == "上半环"].iloc[0]
        other = vehicle_rows[vehicle_rows["region"] == "其余环段"].iloc[0]
        upper_more_concentrated &= (
            abs(float(upper["signed_median"]))
            > abs(float(other["signed_median"]))
            and float(upper["abs_gt_5m_ratio"])
            > float(other["abs_gt_5m_ratio"])
        )
        for row in (upper, other):
            region_rows.append(
                [
                    row["vehicle"],
                    row["region"],
                    int(row["N"]),
                    f"{row['signed_median']:.3f}",
                    f"{row['dominant_sign_ratio']:.1%}",
                    f"{row['abs_gt_5m_ratio']:.1%}",
                    f"{row['abs_signed_median']:.3f}",
                    f"{row['abs_signed_p95']:.3f}",
                ]
            )
    region_table = _format_markdown_table(
        [
            "vehicle",
            "region",
            "N",
            "signed median / m",
            "dominant sign ratio",
            "abs(d⊥) > 5 m",
            "median abs(d⊥) / m",
            "P95 abs(d⊥) / m",
        ],
        region_rows,
    )

    concentration_text = (
        "三车在上半环的 signed 中位数绝对值和 `|signed d⊥| > 5 m` 比例均高于其余环段，"
        "支持高幅同侧偏置主要集中在几何上半环的判断；这种按 S_match 重复出现的里程结构也支持空间集中性，而不是单纯时间随机波动。"
        if upper_more_concentrated
        else "不同车辆的上半环与其余环段对比并非全部同向，当前结果只能提示局部空间集中，不能概括为三车一致集中于上半环。"
    )
    any_opposite = any(
        bool((inputs.frames[vehicle]["signed_cross_track_m"] < 0.0).any())
        for vehicle in VEHICLES
    )
    whole_loop_text = (
        "三车全环均以正号（正式里程递增方向左侧）为主，但存在负号历元和局部反号分箱；因此不能写成“整圈全部偏左”。"
        if any_opposite
        else "三车在当前样本中均为正号，但这一结果仍只描述相对固定中心线的样本关系，不能外推为独立轨道真值。"
    )

    notes = f"""# 有符号垂直轨道方向误差—正式累计里程分析说明

## 1. 数据与方法

本分析使用正式重算逐历元 signed 结果，并逐行核对对应正式 matched CSV。正式闭环长度为 `{inputs.loop_length_m:.4f} m`；横轴只使用 `official_station_m`（`S_match`），不使用 Time 或展开累计里程。signed d⊥ 沿正式累计里程递增方向左正右负，且已要求 `abs(signed_cross_track_m) ≈ distance_m`。

{chr(10).join(source_lines)}

统计采用从 0 m 起的 50 m 左闭右开分箱，末箱包含闭环终点，空箱保留。`dominant_sign` 使用 ±0.05 m 符号稳定性最小幅值；零值不计入正/负比例。空间集中偏置候选箱要求三车均至少 5 点、中位数稳定同号、三车同号率均不低于 75%，且跨车典型偏置幅度进入所有样本充分分箱的 Top 25%。其中跨车典型偏置幅度为三车分箱 signed 中位数绝对值的中位数，`Q75_bias = {q75:.3f} m`。至少连续两个候选箱且共同符号不变才组成候选区间。

几何上半环独立由电子地图 UTM Northing 范围中线推导，原始交点为 `{derived_upper_half[0]:.1f}–{derived_upper_half[1]:.1f} m`，按设计固定使用 `{fixed_upper_half[0]:.0f}–{fixed_upper_half[1]:.0f} m`。它不参与 Q75 或候选筛选。两张图统一使用 `±{y_limit_m:.0f} m` 的零对称纵轴。

## 2. 全环同侧偏置

{whole_table}

{whole_loop_text} 局部反号分箱如下：

{chr(10).join(reverse_lines)}

## 3. 空间集中偏置候选区间

{interval_table}

{priority_text} {upper_overlap_text}

这些区间只表示满足预设探索性空间一致性规则，不是因果定位，也不是统计显著性结论。

## 4. 上半环与其余环段比较

{region_table}

{concentration_text}

## 5. 对局部轨道结构假设的解释

结果提示三车在相同正式里程段出现一致符号且高幅偏置具有空间集中性，与局部并行轨道、另一条轨道或复杂轨道结构假设相容，并支持进一步检查卫星影像、原始电子地图和可能的并行轨道中心线。该图和统计不能证明存在另一条轨道，也不能把偏置归因于单一原因。

其他可能解释包括：电子地图中心线的代表位置、车辆实际运行轨迹、天线安装参考位置、GNSS 解算共同偏差、遮挡、NLOS、多路径以及局部轨道几何。

## 6. 统计解释限制

1. 同一车辆不同历元不是完全独立样本，多圈通过同一空间位置也存在相关性。
2. 50 m 分箱用于空间模式探索；Top 25% 是探索性筛选规则，不是统计显著性检验。
3. 75% 同号比例是探索性空间一致性标准，不是铁路标准。
4. ±5 m 是当前工程筛查主口径，不是文献或铁路标准。
5. 电子地图不是独立高精度真值；signed d⊥ 仅反映轨迹相对固定中心线的空间关系。
6. 图中的空间重复点支持检查空间稳定性，但未建立独立圈次的统计显著性模型。
"""
    forbidden = (
        "证明存在第二条轨道",
        "确定有另一条轨道",
        "异常由第二条轨道导致",
    )
    if any(phrase in notes for phrase in forbidden):
        raise AssertionError("notes contain prohibited causal wording")
    return notes
