# -*- coding: utf-8 -*-
"""重绘正式报告中涉及 Doppler 速度角色的两张修订图片。

本脚本读取既有位置、baseline、异常明细和投影速度结果，并重新计算 07:00–
07:45 的 Doppler 速度；它不重新运行 RTKLIB。常用调整区为全时段/正式时段、
输入输出目录和阶段标记。输出图片会覆盖 reports 目录中的同名修订图。
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import compute_环形道_doppler_velocity as dop  # noqa: E402
import generate_环形道_formal_motion_report as report  # noqa: E402
from generate_环形道_single_base_report import build_main_loop, project_to_loop  # noqa: E402
from rtk_project.map_validation import (  # noqa: E402
    filter_time_range,
    fuse_baseline_with_base,
    load_baseline_solution,
    load_electronic_map,
    load_llh_solution,
    lonlat_to_xy,
)


FULL_START = "2026-04-16 07:00:00"
FORMAL_START = "2026-04-16 07:11:31"
FORMAL_END = "2026-04-16 07:45:00"

MAP_REPORT_DIR = ROOT / "outputs" / "环形道" / "reports" / "map_validation"
MAP_FIG_DIR = ROOT / "outputs" / "环形道" / "figures" / "map_validation"
BASELINE_REPORT_DIR = ROOT / "outputs" / "环形道" / "reports" / "formal_motion_baseline_validation"
BASELINE_FIG_DIR = ROOT / "outputs" / "环形道" / "figures" / "formal_motion_baseline_validation"
REVISION_OUTPUT_DIR = ROOT / "outputs" / "环形道" / "reports"


def configure_matplotlib() -> None:
    """配置中文字体和负号显示。"""
    plt.rcParams["font.sans-serif"] = ["Arial Unicode MS", "SimHei"]
    plt.rcParams["axes.unicode_minus"] = False


def build_full_trajectories() -> dict[str, pd.DataFrame]:
    """构造 07:00 至正式结束的三车位置轨迹。"""
    base = filter_time_range(load_llh_solution(report.BASE_SINGLE_POS, status_filter="single"), FULL_START, FORMAL_END)
    baseline1 = filter_time_range(load_baseline_solution(report.BASELINE_1, status_filter="rtk"), FULL_START, FORMAL_END)
    baseline2 = filter_time_range(load_baseline_solution(report.BASELINE_2, status_filter="rtk"), FULL_START, FORMAL_END)
    return {
        "主站": base,
        "从站1": filter_time_range(fuse_baseline_with_base(baseline1, base), FULL_START, FORMAL_END),
        "从站2": filter_time_range(fuse_baseline_with_base(baseline2, base), FULL_START, FORMAL_END),
    }


def compute_full_doppler(trajectories: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """临时扩展 Doppler 模块时间窗，计算后在 finally 中恢复全局值。"""
    old_start, old_end = dop.START, dop.END
    dop.START = FULL_START
    dop.END = FORMAL_END
    try:
        eph_by_sv = dop.build_eph_index(dop.GPS_NAV)
        out = {}
        for vehicle, obs_path in dop.OBS_FILES.items():
            velocity = dop.estimate_doppler_velocity(vehicle, obs_path, trajectories[vehicle], eph_by_sv)
            velocity.to_csv(MAP_REPORT_DIR / f"{vehicle}_GNSS_Doppler速度时间序列_0700_0745.csv", encoding="utf-8-sig")
            out[vehicle] = velocity
        return out
    finally:
        dop.START, dop.END = old_start, old_end


def load_projected_speed(vehicle: str) -> pd.DataFrame:
    """读取某车电子地图投影速度 CSV 并建立有序时间索引。"""
    data = pd.read_csv(MAP_REPORT_DIR / f"{vehicle}_电子地图投影后速度时间序列.csv")
    data["time"] = pd.to_datetime(data["time"])
    return data.set_index("time").sort_index()


def load_persistent_intervals() -> dict[str, list[tuple[pd.Timestamp, pd.Timestamp]]]:
    """严格读取自动识别的持续异常区间，供诊断图叠加色带。

    缺文件或空文件返回三车空列表；字段、车辆、时间或区间方向不合法时报告
    精确 CSV 行号，避免静默画错异常色带。
    """
    detail_path = report.ANOMALY_REPORT_DIR / "环形道_正式运动段_全部异常段明细.csv"
    vehicles = ("主站", "从站1", "从站2")
    empty_intervals = {vehicle: [] for vehicle in vehicles}
    if not detail_path.exists() or detail_path.stat().st_size == 0:
        return empty_intervals
    try:
        detail = pd.read_csv(detail_path, dtype=str, keep_default_na=False)
    except pd.errors.EmptyDataError:
        return empty_intervals

    required_columns = ("对象", "异常类型", "开始时间", "结束时间")
    missing_columns = [column for column in required_columns if column not in detail.columns]
    if missing_columns:
        raise ValueError(f"{detail_path}: 异常明细缺少必需列: {', '.join(missing_columns)}")
    if detail.empty:
        return empty_intervals

    persistent = detail.loc[
        detail["异常类型"].eq("持续异常段"), list(required_columns)
    ].copy()
    if persistent.empty:
        return empty_intervals

    unknown = persistent.loc[~persistent["对象"].isin(vehicles)]
    if not unknown.empty:
        row_index, row = next(unknown.iterrows())
        raise ValueError(
            f"{detail_path}: CSV行号 {int(row_index) + 2} 包含未知对象 {row['对象']!r}; "
            f"允许的对象为 {', '.join(vehicles)}"
        )

    persistent["_start"] = pd.to_datetime(persistent["开始时间"], errors="coerce")
    persistent["_end"] = pd.to_datetime(persistent["结束时间"], errors="coerce")
    invalid_time = persistent.loc[persistent["_start"].isna() | persistent["_end"].isna()]
    if not invalid_time.empty:
        row_index, row = next(invalid_time.iterrows())
        raise ValueError(
            f"{detail_path}: CSV行号 {int(row_index) + 2} 对象 {row['对象']!r} 的持续异常段时间无效; "
            f"开始时间={row['开始时间']!r}, 结束时间={row['结束时间']!r}"
        )
    reversed_interval = persistent.loc[persistent["_start"] > persistent["_end"]]
    if not reversed_interval.empty:
        row_index, row = next(reversed_interval.iterrows())
        raise ValueError(
            f"{detail_path}: CSV行号 {int(row_index) + 2} 对象 {row['对象']!r} 的持续异常段开始时间晚于结束时间; "
            f"开始时间={row['开始时间']!r}, 结束时间={row['结束时间']!r}"
        )

    intervals = {vehicle: [] for vehicle in vehicles}
    for vehicle in vehicles:
        vehicle_rows = persistent.loc[persistent["对象"].eq(vehicle)].sort_values(
            "_start", kind="mergesort"
        )
        intervals[vehicle] = list(zip(vehicle_rows["_start"], vehicle_rows["_end"]))
    return intervals


def add_time_marks(ax) -> None:
    """标出准备段、正式段、里程零点和 50/80 km/h 阶段边界。"""
    prep_start = pd.Timestamp(report.PREP_START)
    prep_end = pd.Timestamp(report.PREP_END)
    formal_start = pd.Timestamp(FORMAL_START)
    formal_end = pd.Timestamp(FORMAL_END)
    ax.axvspan(prep_start, prep_end, color="#808080", alpha=0.18, label="共同静止准备段")
    ax.axvspan(formal_start, formal_end, color="#4c78a8", alpha=0.08, label="正式分析时段")
    ax.axvline(formal_start, color="black", lw=1.15, label="正式起点/里程零点时刻")
    for when, label in [("2026-04-16 07:26:17", "50 km/h阶段开始"), ("2026-04-16 07:37:51", "80 km/h阶段开始")]:
        timestamp = pd.Timestamp(when)
        ax.axvline(timestamp, color="#606060", lw=0.85, ls="--", alpha=0.75)
        ax.text(timestamp, ax.get_ylim()[1] * 0.96, label, rotation=90, va="top", ha="right", fontsize=8, color="#505050")


def build_vehicle_doppler_plot_series(doppler_by_vehicle: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """返回三车各自的 5 历元中值 Doppler 速度，不做跨车聚合。"""
    return pd.concat(
        [
            doppler_by_vehicle[vehicle]["doppler_speed_kmh"]
            .rolling(5, center=True, min_periods=1)
            .median()
            .rename(vehicle)
            for vehicle in ["主站", "从站1", "从站2"]
        ],
        axis=1,
    )


def plot_scope_with_doppler(loop: dict, trajectories: dict[str, pd.DataFrame], doppler_by_vehicle: dict[str, pd.DataFrame]) -> Path:
    """绘制三车 Doppler 时段与固定中心线共同零点。"""
    colors = {"主站": "#0057b8", "从站1": "#ff7f0e", "从站2": "#2ca02c"}
    fig, axes = plt.subplots(2, 1, figsize=(15, 9), gridspec_kw={"height_ratios": [1.35, 1.0]})

    vehicle_doppler = build_vehicle_doppler_plot_series(doppler_by_vehicle)
    for vehicle in ["主站", "从站1", "从站2"]:
        axes[0].plot(
            vehicle_doppler.index,
            vehicle_doppler[vehicle],
            color=colors[vehicle],
            lw=1.25,
            label=f"{vehicle} Doppler速度（5历元滑动中值）",
        )

    axes[0].set_title("实验时段划分：三车独立 Doppler 速度与正式零点")
    axes[0].set_ylabel("Speed (km/h)")
    axes[0].grid(True, alpha=0.25)
    add_time_marks(axes[0])
    report.dedupe_axis_legend(axes[0], loc="upper left", ncols=3, fontsize=8)

    axes[1].plot(loop["x"], loop["y"], color="#555555", lw=1.2, label="固定轨道中心线")
    formal_start = pd.Timestamp(FORMAL_START)
    base_formal = trajectories["主站"][trajectories["主站"].index >= formal_start]
    zero_station, _, zero_lon, zero_lat = project_to_loop(
        loop,
        base_formal["lon"].iloc[:1].to_numpy(),
        base_formal["lat"].iloc[:1].to_numpy(),
    )
    zero_x, zero_y = lonlat_to_xy(zero_lon, zero_lat, loop["projection"])
    axes[1].scatter(zero_x, zero_y, s=90, marker="*", color="#d62728", zorder=5, label="沿线相对位置零点")
    axes[1].annotate(
        f"零点：{FORMAL_START}\nS={zero_station[0]:.3f} m",
        xy=(zero_x[0], zero_y[0]),
        xytext=(zero_x[0] + 130, zero_y[0] + 130),
        arrowprops={"arrowstyle": "->", "lw": 1.0, "color": "#333333"},
        fontsize=10,
    )
    axes[1].set_title("固定中心线上的共同零点位置")
    axes[1].set_xlabel("East (m)")
    axes[1].set_ylabel("North (m)")
    axes[1].set_aspect("equal", adjustable="box")
    axes[1].grid(True, alpha=0.25)
    axes[1].legend(loc="best")

    fig.tight_layout()
    out = REVISION_OUTPUT_DIR / "环形道_实验时段划分与沿线相对位置零点_三车Doppler速度.png"
    fig.savefig(out, dpi=180)
    plt.close(fig)
    return out


def plot_baseline_length_with_doppler(doppler_by_vehicle: dict[str, pd.DataFrame]) -> Path:
    """绘制两组 RTK/地图基线长度并叠加对应车辆 Doppler 速度。"""
    fig, axes = plt.subplots(2, 1, figsize=(15, 8.5), sharex=True)
    colors = {"主站": "#0057b8", "从站1": "#ff7f0e", "从站2": "#2ca02c"}
    intervals_by_vehicle = load_persistent_intervals()
    for ax, rover in zip(axes, ["从站1", "从站2"]):
        validation = pd.read_csv(BASELINE_REPORT_DIR / f"主站_{rover}_正式运动段基线地图误差.csv")
        validation["time"] = pd.to_datetime(validation["time"])
        validation = validation.set_index("time").sort_index()
        ax.plot(validation.index, validation["solved_horizontal_length_m"], color="#222222", lw=1.1, label="RTK水平基线长度")
        ax.plot(validation.index, validation["ref_horizontal_length_m"], color="#d62728", lw=1.0, ls="--", label="地图参考水平长度")
        report.add_persistent_highlights(ax, intervals_by_vehicle, ["主站", rover])
        ax.set_title(f"主站-{rover} 正式运动段基线长度与Doppler速度随时间变化")
        ax.set_ylabel("Length (m)")
        ax.grid(True, alpha=0.25)

        ax_speed = ax.twinx()
        for vehicle in ["主站", rover]:
            speed = doppler_by_vehicle[vehicle].loc[validation.index.min() : validation.index.max()]
            smooth = speed["doppler_speed_kmh"].rolling(5, center=True, min_periods=1).median()
            ax_speed.plot(speed.index, smooth, color=colors[vehicle], lw=0.95, alpha=0.68, label=f"{vehicle} Doppler速度")
        ax_speed.set_ylabel("Doppler Speed (km/h)")
        ax_speed.grid(False)

        handles, labels = ax.get_legend_handles_labels()
        speed_handles, speed_labels = ax_speed.get_legend_handles_labels()
        combined = {}
        for handle, label in zip(handles + speed_handles, labels + speed_labels):
            if label and label not in combined:
                combined[label] = handle
        ax.legend(combined.values(), combined.keys(), loc="upper right", ncol=2, fontsize=8)
    axes[-1].set_xlabel("Time (GPST)")
    fig.tight_layout()
    out = REVISION_OUTPUT_DIR / "环形道_正式运动段基线长度与Doppler速度随时间变化.png"
    fig.savefig(out, dpi=180)
    plt.close(fig)
    return out


def main() -> int:
    """生成两张修订图并打印输出路径。"""
    configure_matplotlib()
    REVISION_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    electronic_map_pieces = load_electronic_map(report.MAP_DIR)
    main_loop = build_main_loop(electronic_map_pieces)
    trajectories = build_full_trajectories()
    doppler_by_vehicle = compute_full_doppler(trajectories)
    scope_figure = plot_scope_with_doppler(main_loop, trajectories, doppler_by_vehicle)
    baseline_figure = plot_baseline_length_with_doppler(doppler_by_vehicle)
    print(scope_figure)
    print(baseline_figure)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
