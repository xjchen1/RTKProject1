"""Generate the formal circular-track electronic-map matching report.

关键算法索引：
1. 固定轨道中心线：`build_main_loop()` 构造闭合中心线，`build_fixed_centerline_pieces()` 包装成唯一地图对象。
2. 轨迹融合：主站 single LLH 轨迹 + moving base RTK ENU 基线 -> 两个从站 LLH 轨迹。
3. 地图匹配：`match_trajectory_to_map()` 将三车轨迹投影到固定中心线最近线段。
4. 基线验证：`validate_horizontal_baseline_against_map()` 比较 RTK E/N 向量和中心线投影点参考向量。
5. 累计里程差：`project_to_loop()` + `unwrap_station_from_common_zero()` 在闭合中心线上展开连续里程。
6. 速度与圈次：相邻水平位移 / 历元时间差，并用固定中心线累计里程确定第 2、3 圈开始。
"""

import math
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from docx import Document
from docx.shared import Inches


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import (  # noqa: E402
    MapPiece,
    filter_time_range,
    fuse_baseline_with_base,
    load_baseline_solution,
    load_electronic_map,
    load_llh_solution,
    match_trajectory_to_map,
    plot_horizontal_baseline_validation,
    plot_map_validation,
    summarize_horizontal_baseline_errors,
    summarize_map_errors,
    validate_horizontal_baseline_against_map,
    lonlat_to_xy,
)
from generate_环形道_single_base_report import build_main_loop, project_to_loop  # noqa: E402


START = "2026-04-16 07:11:31"
END = "2026-04-16 07:45:00"
FULL_START = "2026-04-16 07:00:00"
PREP_START = "2026-04-16 07:10:21"
PREP_END = "2026-04-16 07:11:21"

MAP_DIR = ROOT / "data" / "环形道" / "环形道电子地图"
RESULT_DIR = ROOT / "outputs" / "环形道" / "results"
BASE_SINGLE_POS = RESULT_DIR / "rtk_absolute" / "主站_RTK绝对轨迹.pos"
BASELINE_1 = RESULT_DIR / "主站_从站1_全程_0700_0745_ON.dat"
BASELINE_2 = RESULT_DIR / "主站_从站2_全程_0700_0745_ON.dat"

REPORT_ROOT = ROOT / "outputs" / "环形道" / "reports"
FORMAL_MAP_DIR = REPORT_ROOT / "formal_motion_map_validation"
FORMAL_BASELINE_DIR = REPORT_ROOT / "formal_motion_baseline_validation"
FORMAL_FIG_DIR = ROOT / "outputs" / "环形道" / "figures" / "formal_motion_baseline_validation"
MAP_VALIDATION_DIR = REPORT_ROOT / "map_validation"
MAP_VALIDATION_FIG_DIR = ROOT / "outputs" / "环形道" / "figures" / "map_validation"
REPORT_MD = REPORT_ROOT / "环形道正式运动段电子地图匹配实验报告.md"
REPORT_DOCX = REPORT_ROOT / "环形道正式运动段电子地图匹配实验报告.docx"


def main() -> int:
    configure_matplotlib()
    FORMAL_MAP_DIR.mkdir(parents=True, exist_ok=True)
    FORMAL_BASELINE_DIR.mkdir(parents=True, exist_ok=True)
    FORMAL_FIG_DIR.mkdir(parents=True, exist_ok=True)
    MAP_VALIDATION_DIR.mkdir(parents=True, exist_ok=True)
    MAP_VALIDATION_FIG_DIR.mkdir(parents=True, exist_ok=True)

    electronic_map_pieces = load_electronic_map(MAP_DIR)
    fixed_centerline_loop = build_main_loop(electronic_map_pieces)
    fixed_centerline_pieces = build_fixed_centerline_pieces(fixed_centerline_loop)

    full_base_trajectory = filter_time_range(load_llh_solution(BASE_SINGLE_POS, status_filter="single"), FULL_START, END)
    full_rover_baselines = {
        "从站1": filter_time_range(load_baseline_solution(BASELINE_1, status_filter="rtk"), FULL_START, END),
        "从站2": filter_time_range(load_baseline_solution(BASELINE_2, status_filter="rtk"), FULL_START, END),
    }
    full_period_trajectories = {
        "主站": full_base_trajectory,
        "从站1": filter_time_range(fuse_baseline_with_base(full_rover_baselines["从站1"], full_base_trajectory), FULL_START, END),
        "从站2": filter_time_range(fuse_baseline_with_base(full_rover_baselines["从站2"], full_base_trajectory), FULL_START, END),
    }
    speed_summary, projected_speed_summary, lap_summary = build_speed_and_lap_outputs(
        fixed_centerline_loop,
        fixed_centerline_pieces,
        full_period_trajectories,
    )

    formal_base_trajectory = filter_time_range(load_llh_solution(BASE_SINGLE_POS, status_filter="single"), START, END)
    formal_rover_baselines = {
        "从站1": filter_time_range(load_baseline_solution(BASELINE_1, status_filter="rtk"), START, END),
        "从站2": filter_time_range(load_baseline_solution(BASELINE_2, status_filter="rtk"), START, END),
    }
    formal_trajectories = {
        "主站": formal_base_trajectory,
        "从站1": filter_time_range(fuse_baseline_with_base(formal_rover_baselines["从站1"], formal_base_trajectory), START, END),
        "从站2": filter_time_range(fuse_baseline_with_base(formal_rover_baselines["从站2"], formal_base_trajectory), START, END),
    }
    matched_by_vehicle = {
        vehicle: match_trajectory_to_map(trajectory, fixed_centerline_pieces)
        for vehicle, trajectory in formal_trajectories.items()
    }

    map_summary = build_formal_map_outputs(matched_by_vehicle, fixed_centerline_pieces)
    baseline_summary, baseline_validations = build_formal_baseline_outputs(matched_by_vehicle, formal_rover_baselines)
    mileage_summary = build_formal_mileage_diff_outputs(fixed_centerline_loop, matched_by_vehicle, formal_rover_baselines)
    plot_formal_baseline_length(baseline_validations)

    report = build_report(map_summary, baseline_summary, mileage_summary, speed_summary, projected_speed_summary, lap_summary)
    REPORT_MD.write_text(report, encoding="utf-8")
    markdown_to_docx(REPORT_MD, REPORT_DOCX)
    return 0


def configure_matplotlib() -> None:
    plt.rcParams["font.sans-serif"] = ["Arial Unicode MS", "SimHei"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.style.use("ggplot")


def write_csv(path: Path, df: pd.DataFrame) -> None:
    output_frame = df.reset_index()
    if "time" not in output_frame.columns:
        output_frame = output_frame.rename(columns={output_frame.columns[0]: "time"})
    output_frame["time"] = pd.to_datetime(output_frame["time"]).dt.strftime("%Y-%m-%d %H:%M:%S.%f").str[:-3]
    output_frame.to_csv(path, index=False, encoding="utf-8-sig")


def build_fixed_centerline_pieces(loop):
    """Wrap the closed fixed-centerline arrays as the only map piece used formally."""
    return [
        MapPiece(
            name="固定轨道中心线",
            lon=loop["lon"],
            lat=loop["lat"],
            alt=loop["lon"] * 0.0,
            columns=[],
        )
    ]


def build_formal_map_outputs(matched_by_vehicle, centerline_pieces):
    """Write formal map-matching CSVs, figures and summary table."""
    summary_rows = []
    figure_dir = ROOT / "outputs" / "环形道" / "figures" / "formal_motion_map_validation"
    figure_dir.mkdir(parents=True, exist_ok=True)
    for vehicle, matched_points in matched_by_vehicle.items():
        write_csv(FORMAL_MAP_DIR / f"{vehicle}_正式运动段_matched_points.csv", matched_points)
        plot_map_validation(
            f"{vehicle} 正式运动段固定中心线匹配",
            matched_points,
            centerline_pieces,
            figure_dir / f"{vehicle}_正式运动段_map_validation.png",
        )
        summary_rows.append(summarize_map_errors(f"{vehicle} 正式运动段", matched_points))
    summary = pd.DataFrame(summary_rows)
    summary.to_csv(FORMAL_MAP_DIR / "环形道_正式运动段_map_validation_summary.csv", index=False, encoding="utf-8-sig")
    return summary


def build_speed_and_lap_outputs(loop, centerline_pieces, trajectories):
    """Generate speed time series and lap-start rows.

    速度图保留 `FULL_START` 之后的数据，用来展示准备段和起跑判定；正式误差统计
    仍只在 `START` 到 `END` 之间计算。
    """
    raw_speed_by_vehicle = {}
    projected_speed_by_vehicle = {}
    lap_rows = []
    raw_summary_rows = []
    projected_summary_rows = []

    for vehicle, trajectory in trajectories.items():
        raw_speed = compute_speed_series(trajectory, loop["projection"], "speed")
        raw_speed_by_vehicle[vehicle] = raw_speed
        write_csv(MAP_VALIDATION_DIR / f"{vehicle}_速度时间序列.csv", raw_speed)
        raw_summary_rows.append(speed_summary_row(vehicle, raw_speed["speed_kmh"], "速度"))

        matched = match_trajectory_to_map(trajectory, centerline_pieces)
        projected_speed = compute_projected_speed_series(matched, loop["projection"])
        projected_speed_by_vehicle[vehicle] = projected_speed
        write_csv(MAP_VALIDATION_DIR / f"{vehicle}_电子地图投影后速度时间序列.csv", projected_speed)
        projected_summary_rows.append(speed_summary_row(vehicle, projected_speed["projected_speed_kmh"], "投影后速度"))

        lap_rows.extend(compute_lap_rows(vehicle, trajectory, loop))

    raw_summary = pd.DataFrame(raw_summary_rows)
    projected_summary = pd.DataFrame(projected_summary_rows)
    lap_summary = pd.DataFrame(lap_rows)
    raw_summary.to_csv(MAP_VALIDATION_DIR / "环形道_三车速度统计.csv", index=False, encoding="utf-8-sig")
    projected_summary.to_csv(MAP_VALIDATION_DIR / "环形道_三车电子地图投影后速度统计.csv", index=False, encoding="utf-8-sig")
    lap_summary.to_csv(MAP_VALIDATION_DIR / "环形道_三车每圈开始时刻_准备段结束起算.csv", index=False, encoding="utf-8-sig")
    plot_raw_speed(raw_speed_by_vehicle, lap_summary)
    plot_projected_speed(projected_speed_by_vehicle, lap_summary)
    return raw_summary, projected_summary, lap_summary


def compute_speed_series(trajectory, projection, prefix):
    """Compute epoch-to-epoch horizontal speed from raw trajectory positions."""
    east_m, north_m = lonlat_to_xy(trajectory["lon"].to_numpy(), trajectory["lat"].to_numpy(), projection)
    epoch_interval_s = trajectory.index.to_series().diff().dt.total_seconds().to_numpy()
    horizontal_step_m = np.concatenate([[np.nan], np.hypot(np.diff(east_m), np.diff(north_m))])
    speed_mps = horizontal_step_m / epoch_interval_s
    speed_mps[(epoch_interval_s <= 0.0) | (epoch_interval_s > 2.0)] = np.nan
    return pd.DataFrame(
        {
            f"{prefix}_mps": speed_mps,
            f"{prefix}_kmh": speed_mps * 3.6,
            "dt_s": epoch_interval_s,
            "horizontal_step_m": horizontal_step_m,
            "Q": trajectory["Q"] if "Q" in trajectory.columns else np.nan,
        },
        index=trajectory.index,
    )


def compute_projected_speed_series(matched, projection):
    """Compute speed after each epoch has been projected to the fixed centerline."""
    projected_east_m, projected_north_m = lonlat_to_xy(
        matched["proj_lon"].to_numpy(),
        matched["proj_lat"].to_numpy(),
        projection,
    )
    epoch_interval_s = matched.index.to_series().diff().dt.total_seconds().to_numpy()
    projected_step_m = np.concatenate([[np.nan], np.hypot(np.diff(projected_east_m), np.diff(projected_north_m))])
    speed_mps = projected_step_m / epoch_interval_s
    speed_mps[(epoch_interval_s <= 0.0) | (epoch_interval_s > 2.0)] = np.nan
    speed_kmh = speed_mps * 3.6
    return pd.DataFrame(
        {
            "projected_speed_mps": speed_mps,
            "projected_speed_kmh": speed_kmh,
            "projected_speed_kmh_5epoch_median": pd.Series(speed_kmh, index=matched.index).rolling(5, center=True, min_periods=1).median(),
            "dt_s": epoch_interval_s,
            "projected_horizontal_step_m": projected_step_m,
            "map_piece": matched["map_piece"],
            "map_segment_index": matched["map_segment_index"],
            "Q": matched["Q"] if "Q" in matched.columns else np.nan,
        },
        index=matched.index,
    )


def speed_summary_row(vehicle, speed_kmh, prefix):
    valid_speed = pd.to_numeric(speed_kmh, errors="coerce").dropna()
    return {
        "对象": vehicle,
        "历元数": int(len(valid_speed)),
        f"{prefix}均值_kmh": float(valid_speed.mean()),
        f"{prefix}中位数_kmh": float(valid_speed.median()),
        f"{prefix}P95_kmh": float(np.percentile(valid_speed, 95)),
        f"{prefix}最大值_kmh": float(valid_speed.max()),
    }


def compute_lap_rows(vehicle, trajectory, loop):
    """Return lap start times after the formal start epoch.

    `project_to_loop()` returns station coordinates on the closed fixed centerline.
    `unwrap_station_from_common_zero()` turns those modulo-loop stations into a
    continuous mileage curve, so crossing the map zero point does not create a jump.
    """
    formal_trajectory = trajectory[trajectory.index >= pd.Timestamp(START)]
    loop_station_m, _, _, _ = project_to_loop(
        loop,
        formal_trajectory["lon"].to_numpy(),
        formal_trajectory["lat"].to_numpy(),
    )
    continuous_mileage_m = unwrap_station_from_common_zero(loop_station_m, loop_station_m[0], loop["length"])
    rows = [
        {
            "对象": vehicle,
            "圈次": 1,
            "开始时间": formal_trajectory.index[0].strftime("%Y-%m-%d %H:%M:%S"),
            "累计里程_m": 0.0,
            "固定中心线长度_m": float(loop["length"]),
            "说明": "共同静止准备段结束后的正式起跑时刻，定义为累计里程零点",
        }
    ]
    for lap in [2, 3]:
        lap_start_threshold_m = (lap - 1) * loop["length"]
        threshold_hits = np.flatnonzero(continuous_mileage_m >= lap_start_threshold_m)
        if len(threshold_hits):
            epoch_index = int(threshold_hits[0])
            rows.append(
                {
                    "对象": vehicle,
                    "圈次": lap,
                    "开始时间": formal_trajectory.index[epoch_index].strftime("%Y-%m-%d %H:%M:%S"),
                    "累计里程_m": float(continuous_mileage_m[epoch_index]),
                    "固定中心线长度_m": float(loop["length"]),
                    "说明": f"从累计里程零点起沿固定轨道中心线累计超过{lap - 1}圈",
                }
            )
    return rows


def plot_raw_speed(raw_series, lap_summary):
    fig, axes = plt.subplots(2, 1, figsize=(15, 8), sharex=True, gridspec_kw={"height_ratios": [2.2, 1.0]})
    colors = {"主站": "#0057b8", "从站1": "#ff7f0e", "从站2": "#2ca02c"}
    for vehicle, data in raw_series.items():
        speed = data["speed_kmh"]
        smooth = speed.rolling(5, center=True, min_periods=1).median()
        axes[0].plot(data.index, speed, lw=1.0, color=colors[vehicle], label=f"{vehicle} 速度")
        axes[1].plot(data.index, speed - smooth, lw=0.7, color=colors[vehicle], alpha=0.9, label=f"{vehicle} 原始-平滑")
    decorate_speed_axes(axes, lap_summary)
    axes[0].set_title("环形道三车速度随时间变化（准备段结束起算）")
    axes[0].set_ylabel("Speed (km/h)")
    axes[1].set_title("速度短时波动（原始速度 - 5历元滑动中值）")
    axes[1].set_ylabel("Diff (km/h)")
    axes[1].set_xlabel("Time (GPST)")
    axes[0].legend(loc="upper right")
    axes[1].legend(loc="upper right")
    fig.tight_layout()
    fig.savefig(MAP_VALIDATION_FIG_DIR / "环形道_三车速度随时间变化_准备段结束起算.png", dpi=180)
    plt.close(fig)


def plot_projected_speed(projected_series, lap_summary):
    fig, axes = plt.subplots(3, 1, figsize=(15, 10), sharex=True)
    colors = {"主站": "#0057b8", "从站1": "#ff7f0e", "从站2": "#2ca02c"}
    for ax, vehicle in zip(axes, ["主站", "从站1", "从站2"]):
        data = projected_series[vehicle]
        ax.plot(data.index, data["projected_speed_kmh"], lw=0.55, color=colors[vehicle], alpha=0.25, label="逐历元投影速度")
        ax.plot(data.index, data["projected_speed_kmh_5epoch_median"], lw=1.25, color=colors[vehicle], label="5历元滑动中值")
        ax.set_title(f"{vehicle} 固定轨道中心线投影后速度随时间变化（准备段结束起算）")
        ax.set_ylabel("Speed (km/h)")
        ax.legend(loc="upper right")
    decorate_speed_axes(axes, lap_summary)
    axes[-1].set_xlabel("Time (GPST)")
    fig.tight_layout()
    fig.savefig(MAP_VALIDATION_FIG_DIR / "环形道_三车电子地图投影后速度随时间变化_准备段结束起算.png", dpi=180)
    plt.close(fig)


def decorate_speed_axes(axes, lap_summary):
    prep_start = pd.Timestamp(PREP_START)
    prep_end = pd.Timestamp(PREP_END)
    start = pd.Timestamp(START)
    for ax in axes:
        ax.axvspan(prep_start, prep_end, color="#808080", alpha=0.16, label="共同静止准备段")
        ax.axvline(start, color="black", lw=1.1)
        ax.grid(True, alpha=0.25)
    for _, row in lap_summary.iterrows():
        if int(row["圈次"]) <= 1:
            continue
        t = pd.Timestamp(row["开始时间"])
        for ax in axes:
            ax.axvline(t, color="#606060", lw=0.8, ls="--", alpha=0.65)


def build_formal_baseline_outputs(matched, baselines):
    """Write formal moving-base baseline validation outputs."""
    summary_rows = []
    validation_by_rover = {}
    for rover in ["从站1", "从站2"]:
        validation = validate_horizontal_baseline_against_map(
            f"主站-{rover}",
            baselines[rover],
            matched["主站"],
            matched[rover],
        )
        validation_by_rover[rover] = validation
        write_csv(FORMAL_BASELINE_DIR / f"主站_{rover}_正式运动段基线地图误差.csv", validation)
        plot_horizontal_baseline_validation(
            f"主站-{rover} 正式运动段",
            validation,
            FORMAL_FIG_DIR / f"主站_{rover}_正式运动段基线地图验证.png",
        )
        summary_rows.append(summarize_horizontal_baseline_errors(f"主站-{rover}", validation))
    summary = pd.DataFrame(summary_rows)
    summary.to_csv(FORMAL_BASELINE_DIR / "环形道_正式运动段_baseline_map_validation_summary.csv", index=False, encoding="utf-8-sig")
    return summary, validation_by_rover


def build_formal_mileage_diff_outputs(loop, matched, baselines):
    """Compute signed cumulative mileage difference on the fixed centerline.

    数学模型：
    - S_i(t)：车辆 i 投影到闭合中心线后的里程坐标，范围是 [0, loop_length)。
    - S_base(t0)：正式起点时主站投影里程，作为三车共同地图零点。
    - s_i(t) = unwrap(S_i(t) - S_base(t0))，用于消除跨越闭合零点时的跳变。
    - Delta_s_rover(t) = s_rover(t) - s_base(t)，保留从站相对主站的初始沿线偏移。
    """
    summary_rows = []
    for rover in ["从站1", "从站2"]:
        rover_baseline = baselines[rover]
        aligned_epochs = (
            matched["主站"]
            .join(matched[rover], how="inner", lsuffix="_base", rsuffix="_rover")
            .join(rover_baseline[["e", "n"]], how="inner")
        )
        base_loop_station_m, base_centerline_distance_m, _, _ = project_to_loop(
            loop,
            aligned_epochs["lon_base"].to_numpy(),
            aligned_epochs["lat_base"].to_numpy(),
        )
        rover_loop_station_m, rover_centerline_distance_m, _, _ = project_to_loop(
            loop,
            aligned_epochs["lon_rover"].to_numpy(),
            aligned_epochs["lat_rover"].to_numpy(),
        )
        base_continuous_station_m = unwrap_station_from_common_zero(
            base_loop_station_m,
            base_loop_station_m[0],
            loop["length"],
        )
        rover_continuous_station_m = unwrap_station_from_common_zero(
            rover_loop_station_m,
            base_loop_station_m[0],
            loop["length"],
        )
        signed_mileage_diff_m = rover_continuous_station_m - base_continuous_station_m
        abs_mileage_diff_m = np.abs(signed_mileage_diff_m)
        valid_centerline_epoch = (base_centerline_distance_m <= 5.0) & (rover_centerline_distance_m <= 5.0)
        detail = pd.DataFrame(
            {
                "base_main_loop_station_m": base_loop_station_m,
                "rover_main_loop_station_m": rover_loop_station_m,
                "base_common_station_m": base_continuous_station_m,
                "rover_common_station_m": rover_continuous_station_m,
                "signed_mileage_diff_m": signed_mileage_diff_m,
                "abs_mileage_diff_m": abs_mileage_diff_m,
                "base_main_loop_distance_m": base_centerline_distance_m,
                "rover_main_loop_distance_m": rover_centerline_distance_m,
                "main_loop_valid_epoch": valid_centerline_epoch,
            },
            index=aligned_epochs.index,
        )
        write_csv(FORMAL_BASELINE_DIR / f"{rover}_正式运动段_cumulative_mileage_diff.csv", detail)
        valid_detail = detail[detail["main_loop_valid_epoch"]]
        summary_rows.append(
            {
                "rover": f"主站-{rover}",
                "epochs": int(len(detail)),
                "loop_length_m": float(loop["length"]),
                "initial_signed_mileage_diff_m": float(signed_mileage_diff_m[0]),
                "final_signed_mileage_diff_m": float(signed_mileage_diff_m[-1]),
                "abs_mileage_diff_p95_m": percentile(abs_mileage_diff_m, 95),
                "abs_mileage_diff_max_m": float(np.nanmax(abs_mileage_diff_m)),
                "main_loop_valid_epochs": int(len(valid_detail)),
                "main_loop_valid_percent": float(len(valid_detail) / len(detail) * 100.0),
                "valid_abs_mileage_diff_p95_m": percentile(valid_detail["abs_mileage_diff_m"], 95),
                "valid_abs_mileage_diff_max_m": float(valid_detail["abs_mileage_diff_m"].max()),
            }
        )
    summary = pd.DataFrame(summary_rows)
    summary.to_csv(FORMAL_BASELINE_DIR / "环形道_正式运动段_cumulative_mileage_diff_summary.csv", index=False, encoding="utf-8-sig")
    return summary


def unwrap_station_from_common_zero(station: np.ndarray, common_zero_station: float, loop_length: float) -> np.ndarray:
    """Unwrap modulo-loop station coordinates into a continuous mileage series.

    闭合中心线的原始里程坐标在 [0, L) 内循环。相邻历元跨越 0/L 断点时，
    直接相减会产生接近 L 的假跳变。这里把每个相邻差值折回 [-L/2, L/2)，
    再累加成连续里程。
    """
    loop_station_m = np.asarray(station, dtype=float)
    initial_offset_m = ((loop_station_m[0] - common_zero_station + loop_length / 2.0) % loop_length) - loop_length / 2.0
    if len(loop_station_m) == 1:
        return np.asarray([initial_offset_m], dtype=float)
    station_delta_m = np.diff(loop_station_m)
    station_delta_m = ((station_delta_m + loop_length / 2.0) % loop_length) - loop_length / 2.0
    return initial_offset_m + np.concatenate([[0.0], np.cumsum(station_delta_m)])


def plot_formal_baseline_length(validations) -> None:
    fig, axes = plt.subplots(4, 1, figsize=(15, 11), sharex=True, gridspec_kw={"height_ratios": [2.0, 1.0, 2.0, 1.0]})
    for i, rover in enumerate(["从站1", "从站2"]):
        validation = validations[rover]
        ax_len = axes[i * 2]
        ax_err = axes[i * 2 + 1]
        ax_len.plot(validation.index, validation["ref_horizontal_length_m"], color="#ff7f0e", lw=1.05, ls="--", alpha=0.85, label="固定中心线参考水平长度")
        ax_len.plot(validation.index, validation["solved_horizontal_length_m"], color="#0057b8", lw=1.25, alpha=0.95, label="RTK解算水平基线长度")
        ax_len.set_title(f"主站-{rover} 正式运动段基线长度随时间变化")
        ax_len.set_ylabel("Length (m)")
        ax_len.grid(True, alpha=0.25)
        ax_len.legend(loc="upper right")
        diff = validation["solved_horizontal_length_m"] - validation["ref_horizontal_length_m"]
        ax_err.plot(validation.index, diff, color="#2ca02c", lw=0.9, label="长度差值：RTK - 电子地图")
        ax_err.axhline(0.0, color="black", lw=0.8)
        ax_err.axhline(diff.mean(), color="#d62728", lw=1.0, ls="--", label=f"均值 {diff.mean():.3f} m")
        ax_err.set_ylabel("Diff (m)")
        ax_err.grid(True, alpha=0.25)
        ax_err.legend(loc="upper right")
    axes[-1].set_xlabel("Time (GPST)")
    fig.tight_layout()
    fig.savefig(FORMAL_FIG_DIR / "环形道_正式运动段基线长度随时间变化_增强显示.png", dpi=180)
    plt.close(fig)


def rmse(values) -> float:
    arr = np.asarray(values, dtype=float)
    arr = arr[np.isfinite(arr)]
    return float(math.sqrt(float(np.mean(arr * arr)))) if len(arr) else float("nan")


def percentile(values, q) -> float:
    arr = np.asarray(values, dtype=float)
    arr = arr[np.isfinite(arr)]
    return float(np.percentile(arr, q)) if len(arr) else float("nan")


def f3(value) -> str:
    return f"{float(value):.3f}"


def f2(value) -> str:
    return f"{float(value):.2f}%"


def table(headers, rows) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return "\n".join(lines)


def row_by_label(df, label):
    return df[df["label"] == label].iloc[0]


def build_report(map_summary, baseline_summary, mileage_summary, speed_summary, projected_speed_summary, lap_summary) -> str:
    main = row_by_label(map_summary, "主站 正式运动段")
    rover1 = row_by_label(map_summary, "从站1 正式运动段")
    rover2 = row_by_label(map_summary, "从站2 正式运动段")
    b1 = baseline_summary[baseline_summary["label"] == "主站-从站1"].iloc[0]
    b2 = baseline_summary[baseline_summary["label"] == "主站-从站2"].iloc[0]
    m1 = mileage_summary[mileage_summary["rover"] == "主站-从站1"].iloc[0]
    m2 = mileage_summary[mileage_summary["rover"] == "主站-从站2"].iloc[0]

    return "\n".join(
        [
            "# 环形道正式运动段电子地图匹配实验报告",
            "",
            "## 1. 实验口径修正",
            f"本报告针对前期分析中发现的问题重新定义统计口径。三辆车在 {PREP_START} 至 {PREP_END} 存在共同静止准备段；从 {START} 开始三辆车进入正式运动过程。因此，本报告将 {START} 定义为第1圈开始和累计里程零点，{START} 之前的历元仅作为准备阶段说明，不纳入正式地图匹配、基线误差和累计里程差统计。",
            "",
            "本报告仍以环形道电子地图作为水平真值。电子地图不提供有效高程，因此只评价水平位置、水平基线和沿线累计里程。",
            "",
            "## 2. 主要结论",
            f"1. 正式运动段地图匹配 RMSE 为：主站 {f3(main['rmse_m'])} m，从站1 {f3(rover1['rmse_m'])} m，从站2 {f3(rover2['rmse_m'])} m。",
            f"2. moving base RTK 相对基线与固定中心线参考基线整体一致。主站-从站1水平向量误差 RMSE 为 {f3(b1['horizontal_vector_error_rmse_m'])} m；主站-从站2为 {f3(b2['horizontal_vector_error_rmse_m'])} m。",
            f"3. 不再使用 RTK 直线基线的几何换算，改为直接比较同一固定中心线里程坐标下的主从累计里程差。正式运动段起点，主站-从站1累计里程差为 {f3(m1['initial_signed_mileage_diff_m'])} m，主站-从站2为 {f3(m2['initial_signed_mileage_diff_m'])} m；中心线有效历元下，两组绝对累计里程差 P95 分别为 {f3(m1['valid_abs_mileage_diff_p95_m'])} m 和 {f3(m2['valid_abs_mileage_diff_p95_m'])} m。",
            "4. 原始轨迹速度图和电子地图投影后速度图均保留。速度图用于识别准备阶段、正式运动段和每圈开始；正式统计不再从 07:00:00 起算。",
            "",
            "## 3. 数据与方法",
            table(
                ["项目", "内容"],
                [
                    ["正式统计时段", f"{START} 至 {END}"],
                    ["准备阶段", f"{PREP_START} 至 {PREP_END}，不纳入正式误差统计"],
                    ["累计里程零点", f"{START}，定义为第1圈开始"],
                    ["主站轨迹", "主站 .O/.N 后处理 single 轨迹"],
                    ["从站轨迹", "主站 single 轨迹叠加 moving base RTK 相对基线"],
                    ["地图匹配", "轨迹点投影到固定轨道中心线最近线段，统计点到线水平距离"],
                    ["基线验证", "主从固定轨道中心线投影点构造参考水平基线，与 moving base RTK E/N 向量比较"],
                    ["累计里程差", "以主站在正式运动段起点的固定轨道中心线投影点作为共同地图零点，三辆车都使用同一闭合中心线里程坐标；从站不再各自清零，而是保留相对主站的初始里程偏移"],
                ],
            ),
            "",
            "## 4. 坐标转换与公式",
            "地图匹配时，轨迹点和固定轨道中心线点先转换到局部东-北水平坐标系。局部原点取轨迹点和固定轨道中心线点经纬度均值，记为 lon0、lat0。在 WGS84 椭球上计算原点纬度处的子午圈曲率半径 M 和卯酉圈曲率半径 N：",
            "",
            "公式（1）：M = a(1 - e²) / (1 - e² sin²(lat0))^(3/2)。",
            "",
            "公式（2）：N = a / sqrt(1 - e² sin²(lat0))。",
            "",
            "经纬度转换为局部东-北坐标：",
            "",
            "公式（3）：E = radians(lon - lon0) × N × cos(lat0)。",
            "",
            "公式（4）：N_local = radians(lat - lat0) × M。",
            "",
            "基线验证时，固定轨道中心线投影点之间的参考基线使用 LLH→ECEF→ENU 转换得到，随后计算水平长度和 E/N 向量误差。",
            "",
            "## 5. 正式运动段地图匹配结果",
            table(
                ["对象", "历元数", "Mean(m)", "Median(m)", "RMSE(m)", "P95(m)", "P99(m)", "Max(m)", "状态"],
                [
                    ["主站", str(int(main["epochs"])), f3(main["mean_m"]), f3(main["median_m"]), f3(main["rmse_m"]), f3(main["p95_m"]), f3(main["p99_m"]), f3(main["max_m"]), "Single 100.00%"],
                    ["从站1", str(int(rover1["epochs"])), f3(rover1["mean_m"]), f3(rover1["median_m"]), f3(rover1["rmse_m"]), f3(rover1["p95_m"]), f3(rover1["p99_m"]), f3(rover1["max_m"]), f"Fix {f2(rover1['fix_rate_percent'])}，Float {f2(rover1['float_rate_percent'])}"],
                    ["从站2", str(int(rover2["epochs"])), f3(rover2["mean_m"]), f3(rover2["median_m"]), f3(rover2["rmse_m"]), f3(rover2["p95_m"]), f3(rover2["p99_m"]), f3(rover2["max_m"]), f"Fix {f2(rover2['fix_rate_percent'])}，Float {f2(rover2['float_rate_percent'])}"],
                ],
            ),
            "",
            "表中 Mean、Median、RMSE、P95、P99、Max 均为轨迹点到固定轨道中心线最近线段的水平距离统计。该结果评价的是轨迹与固定中心线水平参考的一致性，不是独立三维绝对精度。",
            "",
            "地图匹配图由 `generate_环形道_formal_motion_report.py` 调用 `match_trajectory_to_map` 和 `plot_map_validation` 生成，使用的是正式运动段轨迹和固定轨道中心线。每个轨迹点先转换到局部东-北水平坐标系，再投影到固定轨道中心线最近线段。最近线段投影采用：t = clip(((P - A) · (B - A)) / |B - A|², 0, 1)，P' = A + t(B - A)，distance = sqrt((Px - P'x)² + (Py - P'y)²)。",
            "",
            "三张地图匹配图的上半部分横轴为 Longitude，经度，单位 deg；纵轴为 Latitude，纬度，单位 deg；灰色线为固定轨道中心线，彩色点为解算轨迹点，颜色表示轨迹点到固定轨道中心线的水平距离，单位 m。左下图横轴为 Time(GPST)，纵轴为 Distance，单位 m，表示每个历元的点到线距离。右下图横轴为 Distance，单位 m，纵轴为 Epochs，表示不同距离区间内的历元数。",
            "",
            "![主站正式运动段地图匹配](../figures/formal_motion_map_validation/主站_正式运动段_map_validation.png)",
            "",
            "![从站1正式运动段地图匹配](../figures/formal_motion_map_validation/从站1_正式运动段_map_validation.png)",
            "",
            "![从站2正式运动段地图匹配](../figures/formal_motion_map_validation/从站2_正式运动段_map_validation.png)",
            "",
            "## 6. 速度与圈次定义",
            "原始速度由相邻轨迹点水平位移除以时间间隔得到；固定中心线投影后速度由相邻固定中心线投影点水平位移除以时间间隔得到。前者反映后处理轨迹点变化，后者反映轨迹约束到固定中心线后的沿图运动特征。两张图共同用于识别准备阶段和正式起跑时刻。",
            "",
            "原始速度图使用 `主站_速度时间序列.csv`、`从站1_速度时间序列.csv`、`从站2_速度时间序列.csv` 绘制。计算公式为 v = horizontal_step / dt，v_kmh = v_mps × 3.6，其中 horizontal_step 为相邻轨迹点的水平位移，dt 为相邻历元时间间隔。图的上半部分横轴为 Time(GPST)，纵轴为 Speed，单位 km/h；蓝色、橙色、绿色分别表示主站、从站1、从站2速度。下半部分横轴同样为 Time(GPST)，纵轴为 Diff，单位 km/h，表示原始速度减去 5 历元滑动中值后的短时波动，用于观察速度突变。",
            "",
            "电子地图投影后速度图使用 `主站_电子地图投影后速度时间序列.csv`、`从站1_电子地图投影后速度时间序列.csv`、`从站2_电子地图投影后速度时间序列.csv` 绘制。计算公式为 v_proj = distance(P'_i, P'_{i-1}) / dt，v_proj_kmh = v_proj_mps × 3.6，其中 P'_i 为第 i 个轨迹点投影到固定轨道中心线后的点。浅色线为逐历元投影速度，深色线为 5 历元滑动中值。横轴为 Time(GPST)，纵轴为 Speed，单位 km/h。",
            "",
            "两张速度图保留 07:00:00 之后的准备阶段，目的是说明共同静止准备段和正式起跑时刻的判定依据；正式地图匹配、基线误差和累计里程差统计仍只使用 07:11:31 至 07:45:00 的正式运动段。",
            "",
            table(
                ["对象", "第1圈开始", "第2圈开始", "第3圈开始"],
                lap_rows(lap_summary),
            ),
            "",
            "表中第1圈开始统一定义为共同静止准备段结束后的正式起跑时刻，也是累计里程零点；第2圈和第3圈开始为从该零点沿闭合固定中心线累计超过一圈、两圈的时刻。",
            "",
            "![原始轨迹速度图](../figures/map_validation/环形道_三车速度随时间变化_准备段结束起算.png)",
            "",
            "![电子地图投影后速度图](../figures/map_validation/环形道_三车电子地图投影后速度随时间变化_准备段结束起算.png)",
            "",
            "## 7. moving base RTK基线验证",
            table(
                ["对象", "历元数", "解算水平长度均值(m)", "地图参考长度均值(m)", "水平向量RMSE(m)", "水平向量P95(m)", "长度误差RMSE(m)", "长度误差P95(m)", "Fix率", "Float率"],
                [
                    ["主站-从站1", str(int(b1["epochs"])), f3(b1["solved_horizontal_length_mean_m"]), f3(b1["ref_horizontal_length_mean_m"]), f3(b1["horizontal_vector_error_rmse_m"]), f3(b1["horizontal_vector_error_p95_m"]), f3(b1["abs_length_error_rmse_m"]), f3(b1["abs_length_error_p95_m"]), f2(b1["fix_rate_percent"]), f2(b1["float_rate_percent"])],
                    ["主站-从站2", str(int(b2["epochs"])), f3(b2["solved_horizontal_length_mean_m"]), f3(b2["ref_horizontal_length_mean_m"]), f3(b2["horizontal_vector_error_rmse_m"]), f3(b2["horizontal_vector_error_p95_m"]), f3(b2["abs_length_error_rmse_m"]), f3(b2["abs_length_error_p95_m"]), f2(b2["fix_rate_percent"]), f2(b2["float_rate_percent"])],
                ],
            ),
            "",
            "表中“解算水平长度”为 moving base RTK 输出 E/N 分量计算的水平直线长度；“地图参考长度”为主从固定轨道中心线投影点形成的参考水平长度；“水平向量RMSE/P95”评价 E/N 向量差异；“长度误差RMSE/P95”只评价长度大小差异。",
            "",
            "基线长度图由 `generate_环形道_formal_motion_report.py` 中的 `build_formal_baseline_outputs` 和 `plot_formal_baseline_length` 生成。RTK解算水平基线长度由 moving base RTK 输出的 E/N 分量计算：L_rtk = sqrt(E_rtk² + N_rtk²)。固定中心线参考水平基线由同一历元主站、从站的固定轨道中心线投影点计算，先通过 LLH→ECEF→ENU 得到 E_map、N_map、U_map，再计算 L_map = sqrt(E_map² + N_map²)。长度差为 diff = L_rtk - L_map。",
            "",
            "该图共四行。第1行为主站-从站1基线长度，横轴为 Time(GPST)，纵轴为 Length，单位 m；第2行为主站-从站1长度差，横轴为 Time(GPST)，纵轴为 Diff，单位 m。第3、4行分别为主站-从站2的基线长度和长度差。蓝线表示 RTK 解算水平基线长度，橙色虚线表示固定中心线参考水平长度，绿色线表示长度差，红色虚线表示长度差均值。",
            "",
            "![正式运动段基线长度随时间变化](../figures/formal_motion_baseline_validation/环形道_正式运动段基线长度随时间变化_增强显示.png)",
            "",
            "## 8. 环形道累计里程差",
            "根据当前分析口径，不再对 RTK 直线基线长度做几何换算。车辆间沿环形道的相对位置直接由固定轨道中心线投影点的累计里程差表示。",
            "",
            "需要注意，三辆车在正式运动段起点并不位于同一个地图位置。如果每辆车都把自己的起点置为 0，再相减，得到的是各车从各自起点出发后的行驶里程差，不能表示同一时刻的主从沿线间距。因此，本报告采用共同地图零点：以主站在 07:11:31 的固定轨道中心线投影点作为 0 m，主站、从站1、从站2均映射到同一闭合中心线里程坐标。",
            "",
            "公式（5）：s_i(t) = unwrap(S_i(t) - S_base(t0))。",
            "",
            "公式（6）：Delta_s_rover(t) = s_rover(t) - s_base(t)。",
            "",
            "其中 S_i(t) 为车辆 i 在固定轨道中心线上的投影里程，t0 为正式运动段起点，unwrap 用于处理车辆跨过闭合环线零点时的里程连续性。Delta_s 为有符号累计里程差，正值表示从站沿定义的行驶方向位于主站前方，负值表示位于主站后方。",
            "",
            table(
                ["对象", "历元数", "初始有符号里程差(m)", "最终有符号里程差(m)", "绝对里程差P95(m)", "绝对里程差Max(m)"],
                [
                    ["主站-从站1", str(int(m1["epochs"])), f3(m1["initial_signed_mileage_diff_m"]), f3(m1["final_signed_mileage_diff_m"]), f3(m1["abs_mileage_diff_p95_m"]), f3(m1["abs_mileage_diff_max_m"])],
                    ["主站-从站2", str(int(m2["epochs"])), f3(m2["initial_signed_mileage_diff_m"]), f3(m2["final_signed_mileage_diff_m"]), f3(m2["abs_mileage_diff_p95_m"]), f3(m2["abs_mileage_diff_max_m"])],
                ],
            ),
            "",
            "表中“初始有符号里程差”表示正式运动段起点时从站相对主站的沿线偏移；“最终有符号里程差”表示正式运动段结束时的沿线偏移；“绝对里程差P95/Max”用于描述主从沿线间距变化范围。",
            "",
            "为检查固定中心线投影的几何可靠性，另给出中心线有效历元口径：主站和从站原始轨迹点到固定轨道中心线的距离均不超过 5 m。该筛选仅用于排除轨迹偏离固定中心线较大的历元，避免个别异常点影响累计里程差范围判断。",
            "",
            table(
                ["对象", "有效历元数", "保留比例", "绝对里程差P95(m)", "绝对里程差Max(m)"],
                [
                    ["主站-从站1", str(int(m1["main_loop_valid_epochs"])), f2(m1["main_loop_valid_percent"]), f3(m1["valid_abs_mileage_diff_p95_m"]), f3(m1["valid_abs_mileage_diff_max_m"])],
                    ["主站-从站2", str(int(m2["main_loop_valid_epochs"])), f2(m2["main_loop_valid_percent"]), f3(m2["valid_abs_mileage_diff_p95_m"]), f3(m2["valid_abs_mileage_diff_max_m"])],
                ],
            ),
            "",
            "## 9. 最终说明",
            "本报告修正了此前从 07:00:00 起算导致准备阶段混入正式统计的问题。后续若导师提供明确的物理起终点断面，可将当前“共同静止后起跑时刻”零点替换为固定地图断面零点；在此之前，本报告的正式运动段口径更适合当前数据。",
            "",
        ]
    )


def lap_rows(lap_summary):
    rows = []
    for vehicle in ["主站", "从站1", "从站2"]:
        d = lap_summary[lap_summary["对象"] == vehicle].sort_values("圈次")
        times = [pd.Timestamp(t).strftime("%H:%M:%S") for t in d["开始时间"].tolist()]
        while len(times) < 3:
            times.append("无")
        rows.append([vehicle, times[0], times[1], times[2]])
    return rows


def markdown_to_docx(markdown_path: Path, docx_path: Path) -> None:
    document = Document()
    base_dir = markdown_path.parent
    lines = markdown_path.read_text(encoding="utf-8").splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("# "):
            document.add_heading(stripped[2:], level=1)
        elif stripped.startswith("## "):
            document.add_heading(stripped[3:], level=2)
        elif stripped.startswith("![") and "](" in stripped and stripped.endswith(")"):
            image_path = stripped.split("](", 1)[1][:-1]
            full = (base_dir / image_path).resolve()
            if full.exists():
                document.add_picture(str(full), width=Inches(6.4))
        elif stripped.startswith("| ") and " |" in stripped:
            table_lines = []
            while i < len(lines) and lines[i].startswith("| "):
                table_lines.append(lines[i])
                i += 1
            add_markdown_table(document, table_lines)
            continue
        else:
            document.add_paragraph(stripped)
        i += 1
    docx_path.parent.mkdir(parents=True, exist_ok=True)
    document.save(docx_path)


def add_markdown_table(document: Document, lines):
    rows = []
    for line in lines:
        if set(line.replace("|", "").replace("-", "").replace(" ", "")) == set():
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        rows.append(cells)
    if not rows:
        return
    table_obj = document.add_table(rows=len(rows), cols=len(rows[0]))
    table_obj.style = "Table Grid"
    for i, row in enumerate(rows):
        for j, cell in enumerate(row):
            table_obj.cell(i, j).text = cell
    document.add_paragraph("")


if __name__ == "__main__":
    raise SystemExit(main())
