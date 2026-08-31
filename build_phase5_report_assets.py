"""Generate Phase 5 report-only CSV/figures from revised-analysis sources."""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import load_baseline_solution  # noqa: E402


REVISED = ROOT / "outputs/环形道/revised_analysis"
ASSETS = REVISED / "phase5_report_assets"
CSV_ENCODING = "utf-8-sig"
COLORS = {"主站": "#1F77B4", "从站1": "#2CA02C", "从站2": "#D62728"}
STAGE_BOUNDS = [
    pd.Timestamp("2026-04-16 07:11:31"),
    pd.Timestamp("2026-04-16 07:26:18"),
    pd.Timestamp("2026-04-16 07:37:50"),
    pd.Timestamp("2026-04-16 07:45:00"),
]


def setup_style() -> None:
    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.sans-serif": ["Hiragino Sans GB", "STHeiti", "Arial Unicode MS", "DejaVu Sans"],
            "axes.unicode_minus": False,
            "font.size": 9.5,
            "axes.titlesize": 11,
            "axes.labelsize": 9.5,
            "legend.fontsize": 8.5,
            "figure.dpi": 160,
            "savefig.dpi": 220,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.grid": True,
            "grid.alpha": 0.22,
        }
    )


def save_csv(frame: pd.DataFrame, name: str) -> Path:
    ASSETS.mkdir(parents=True, exist_ok=True)
    path = ASSETS / name
    frame.to_csv(path, index=False, encoding=CSV_ENCODING)
    return path


def build_archived_rtk_quality() -> pd.DataFrame:
    sources = {
        "主站-从站1": ROOT / "outputs/环形道/results/主站_从站1_全程_0700_0745_ON.dat",
        "主站-从站2": ROOT / "outputs/环形道/results/主站_从站2_全程_0700_0745_ON.dat",
    }
    summary_rows = []
    epoch_rows = []
    for baseline, source in sources.items():
        frame = load_baseline_solution(source, status_filter="all").loc[
            "2026-04-16 07:11:31":"2026-04-16 07:45:00"
        ]
        for timestamp, row in frame.iterrows():
            epoch_rows.append(
                {
                    "time_gp_s": timestamp,
                    "baseline": baseline,
                    "Q": int(row.Q),
                    "solution_status": {1: "FIX", 2: "FLOAT", 5: "SINGLE"}.get(int(row.Q), "OTHER"),
                    "ns": row.ns,
                    "ar_ratio": row.ratio,
                    "sde_m": row.sde,
                    "sdn_m": row.sdn,
                    "sdu_m": row.sdu,
                    "age_s": row.age,
                }
            )
        q12 = frame[frame.Q.isin([1, 2])]
        fix_frame = frame[frame.Q.eq(1)]
        # A FIX run must be both state-contiguous and time-contiguous.  Splitting
        # on gaps prevents a period with no archived solution from being counted
        # as uninterrupted FIX time.
        run_break = fix_frame.index.to_series().diff().dt.total_seconds().ne(1.0)
        runs = [
            float((group.index.max() - group.index.min()).total_seconds() + 1.0)
            for _, group in fix_frame.groupby(run_break.cumsum())
        ]
        for status, q_value in (("FIX", 1), ("FLOAT", 2)):
            group = frame[frame.Q.eq(q_value)]
            summary_rows.append(
                {
                    "baseline": baseline,
                    "solution_status": status,
                    "epochs": len(group),
                    "status_pct_of_fix_float": len(group) / len(q12) * 100.0,
                    "ns_median": group.ns.median(),
                    "ar_ratio_median": group.ratio.median(),
                    "ar_ratio_p95": group.ratio.quantile(0.95),
                    "sde_median_m": group.sde.median(),
                    "sdn_median_m": group.sdn.median(),
                    "sdu_median_m": group.sdu.median(),
                    "fix_run_count": len(runs) if status == "FIX" else np.nan,
                    "fix_run_median_s": np.median(runs) if status == "FIX" else np.nan,
                    "fix_run_longest_s": max(runs) if status == "FIX" else np.nan,
                    "ratio_term": "AR ratio / ambiguity validation ratio",
                    "scope": "archived official .dat direct fields; independent of rb",
                }
            )
    summary = pd.DataFrame(summary_rows)
    epochs = pd.DataFrame(epoch_rows)
    save_csv(summary, "archived_rtk_solution_quality_summary.csv")
    save_csv(epochs, "archived_rtk_solution_quality_epochs.csv")
    return summary


def plot_signed_cross_track() -> None:
    fig, axes = plt.subplots(3, 1, figsize=(8.6, 6.8), sharex=True, constrained_layout=True)
    for ax, vehicle in zip(axes, COLORS):
        path = REVISED / f"signed_cross_track/{vehicle}_signed_cross_track.csv"
        frame = pd.read_csv(path, encoding=CSV_ENCODING, parse_dates=["time_gp_s"])
        ax.plot(frame.time_gp_s, frame.signed_cross_track_m, color=COLORS[vehicle], lw=0.65)
        ax.axhline(0.0, color="#444444", lw=0.8)
        ax.fill_between(frame.time_gp_s, 0, frame.signed_cross_track_m, where=frame.signed_cross_track_m >= 0, color=COLORS[vehicle], alpha=0.12)
        ax.set_ylabel(f"{vehicle}\n残差 (m)")
        ax.set_ylim(-8, 21)
    axes[0].set_title("三车有符号轨道横向匹配残差（左正、右负）")
    axes[-1].set_xlabel("时间（GPST）")
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    fig.savefig(ASSETS / "signed_cross_track_timeseries.png", bbox_inches="tight")
    plt.close(fig)


def plot_cross_track_anomalies() -> None:
    """Replot the existing 5 m screening result using report-facing terminology."""
    segments = pd.read_csv(
        REVISED / "threshold_sensitivity/threshold_segment_detail.csv",
        encoding=CSV_ENCODING,
        parse_dates=["开始时间", "结束时间"],
    )
    segments = segments[segments.threshold_m.eq(5.0)]
    fig, axes = plt.subplots(3, 1, figsize=(8.6, 6.2), sharex=True, constrained_layout=True)
    for ax, vehicle in zip(axes, COLORS):
        frame = pd.read_csv(
            REVISED / f"signed_cross_track/{vehicle}_signed_cross_track.csv",
            encoding=CSV_ENCODING,
            parse_dates=["time_gp_s"],
        )
        ax.plot(frame.time_gp_s, frame.distance_m, color=COLORS[vehicle], lw=0.7)
        ax.axhline(5.0, color="#B22222", ls="--", lw=1.0)
        vehicle_segments = segments[segments["对象"].eq(vehicle)]
        for _, segment in vehicle_segments.iterrows():
            start, end = segment["开始时间"], segment["结束时间"]
            if end > start:
                ax.axvspan(start, end, color="#E76F51", alpha=0.18, lw=0)
            else:
                ax.axvline(start, color="#E76F51", alpha=0.35, lw=0.7)
        ax.set_ylabel(f"{vehicle}\n轨道横向匹配残差 d_perp (m)")
        ax.set_ylim(0, max(22, float(frame.distance_m.quantile(0.999)) + 1))
    axes[0].set_title("三车轨道横向匹配残差时序及5 m工程筛查异常段")
    axes[-1].set_xlabel("时间（GPST）")
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    axes[0].plot([], [], color="#B22222", ls="--", lw=1.0, label="5 m 工程筛查阈值")
    axes[0].fill_between([], [], [], color="#E76F51", alpha=0.18, label="筛查异常段")
    axes[0].legend(frameon=False, loc="upper right")
    fig.savefig(ASSETS / "cross_track_residual_5m_anomalies.png", bbox_inches="tight")
    plt.close(fig)


def plot_threshold_sensitivity() -> None:
    frame = pd.read_csv(REVISED / "threshold_sensitivity/threshold_sensitivity_summary.csv", encoding=CSV_ENCODING)
    fig, axes = plt.subplots(1, 2, figsize=(8.6, 3.5), constrained_layout=True)
    for vehicle, group in frame.groupby("vehicle", sort=False):
        axes[0].plot(group.threshold_m, group.strict_exceedance_pct, marker="o", lw=1.5, color=COLORS[vehicle], label=vehicle)
        axes[1].plot(group.threshold_m, group.merged_segments, marker="o", lw=1.5, color=COLORS[vehicle], label=vehicle)
    axes[0].set(xlabel="工程筛查阈值 (m)", ylabel="严格超限历元比例 (%)", title="超限历元比例")
    axes[1].set(xlabel="工程筛查阈值 (m)", ylabel="合并异常段数", title="异常段数量")
    axes[0].set_xticks([4, 5, 6, 8]); axes[1].set_xticks([4, 5, 6, 8])
    axes[1].legend(frameon=False)
    fig.savefig(ASSETS / "threshold_sensitivity_4_5_6_8m.png", bbox_inches="tight")
    plt.close(fig)


def plot_matched_controls() -> None:
    frame = pd.read_csv(REVISED / "abnormal_vs_normal/abnormal_vs_normal_control_summary.csv", encoding=CSV_ENCODING)
    fig, axes = plt.subplots(1, 2, figsize=(8.6, 3.7), sharey=True, constrained_layout=True)
    x = np.arange(len(frame)); width = 0.36
    metrics = [
        ("RINEX 原始观测中断", "abnormal_rinex_interruption_pct_median", "control_rinex_interruption_pct_median"),
        ("定位解中断", "abnormal_solution_interruption_pct_median", "control_solution_interruption_pct_median"),
    ]
    for ax, (title, abnormal_col, control_col) in zip(axes, metrics):
        ax.bar(x - width / 2, frame[abnormal_col], width, label="异常窗口", color="#C44E52")
        ax.bar(x + width / 2, frame[control_col], width, label="匹配正常窗口", color="#4C72B0")
        ax.set_xticks(x, frame.vehicle)
        ax.set_title(title)
        ax.set_ylim(0, 100)
        ax.set_ylabel("窗口中断比例 (%)")
        for idx, match_rate in enumerate(frame.match_rate_pct_median):
            ax.text(idx, 96, f"匹配率 {match_rate:.1f}%", ha="center", va="top", fontsize=7.5, color="#555555")
    axes[0].legend(frameon=False, loc="upper right", bbox_to_anchor=(0.98, 0.87))
    fig.savefig(ASSETS / "abnormal_vs_matched_normal_continuity.png", bbox_inches="tight")
    plt.close(fig)


def plot_doppler_stages() -> None:
    frame = pd.read_csv(REVISED / "doppler_stage_review/doppler_common_speed.csv", encoding=CSV_ENCODING, parse_dates=["time_gp_s"])
    fig, ax = plt.subplots(figsize=(8.6, 3.8), constrained_layout=True)
    for vehicle in COLORS:
        ax.plot(frame.time_gp_s, frame[vehicle], lw=0.75, alpha=0.65, color=COLORS[vehicle], label=vehicle)
    ax.plot(frame.time_gp_s, frame.common_median_31s_kmh, lw=2.0, color="#222222", label="三车共同中值（31 s）")
    for boundary, label in zip(STAGE_BOUNDS[1:-1], ["50 km/h 阶段 07:26:18", "80 km/h 阶段 07:37:50"]):
        ax.axvline(boundary, color="#7A3E9D", ls="--", lw=1.0)
        ax.text(boundary, 88, label, rotation=90, va="top", ha="right", fontsize=7.5, color="#603080")
    ax.set(xlabel="时间（GPST）", ylabel="Doppler 水平速度 (km/h)", title="三车 Doppler 速度与正式阶段边界")
    ax.set_ylim(0, 92)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    ax.legend(frameon=False, ncol=4, loc="upper left")
    fig.savefig(ASSETS / "doppler_speed_stage_boundaries.png", bbox_inches="tight")
    plt.close(fig)


def plot_rtk_quality(summary: pd.DataFrame) -> None:
    pivot = summary.pivot(index="baseline", columns="solution_status", values="epochs").loc[:, ["FIX", "FLOAT"]]
    fig, ax = plt.subplots(figsize=(7.4, 3.6), constrained_layout=True)
    x = np.arange(len(pivot)); total = pivot.sum(axis=1)
    ax.bar(x, pivot.FIX / total * 100, color="#4C956C", label="FIX")
    ax.bar(x, pivot.FLOAT / total * 100, bottom=pivot.FIX / total * 100, color="#DDA15E", label="FLOAT")
    ax.set_xticks(x, pivot.index)
    ax.set_ylabel("FIX/FLOAT 历元构成 (%)")
    ax.set_ylim(0, 100)
    ax.set_title("归档正式 moving-base 解状态构成")
    for idx, baseline in enumerate(pivot.index):
        fix_pct = pivot.loc[baseline, "FIX"] / total.loc[baseline] * 100
        ax.text(idx, fix_pct / 2, f"FIX\n{fix_pct:.2f}%", ha="center", va="center", color="white", fontsize=8)
        ax.text(idx, fix_pct + (100 - fix_pct) / 2, f"FLOAT\n{100-fix_pct:.2f}%", ha="center", va="center", color="#333333", fontsize=8)
    ax.legend(frameon=False, loc="upper right")
    fig.savefig(ASSETS / "archived_rtk_fix_float_composition.png", bbox_inches="tight")
    plt.close(fig)


def build_along_track_asset() -> None:
    sources = {
        "主站-从站1": ROOT / "outputs/环形道/reports/utm_formal/baseline_validation/从站1_正式运动段_cumulative_mileage_diff.csv",
        "主站-从站2": ROOT / "outputs/环形道/reports/utm_formal/baseline_validation/从站2_正式运动段_cumulative_mileage_diff.csv",
    }
    frames = []
    for label, source in sources.items():
        frame = pd.read_csv(source, encoding=CSV_ENCODING, parse_dates=["time"])
        frame.insert(1, "baseline", label)
        frames.append(frame)
    combined = pd.concat(frames, ignore_index=True)
    save_csv(combined, "along_track_relative_position_epochs.csv")
    stage_rows = []
    stage_names = ["30 km/h阶段", "50 km/h阶段", "80 km/h阶段"]
    for baseline, group in combined.groupby("baseline", sort=False):
        for idx, (start, end, stage_name) in enumerate(zip(STAGE_BOUNDS[:-1], STAGE_BOUNDS[1:], stage_names)):
            if idx < len(stage_names) - 1:
                stage = group[group.time.ge(start) & group.time.lt(end)]
            else:
                stage = group[group.time.ge(start) & group.time.le(end)]
            values = stage["signed_mileage_diff_m"].dropna()
            stage_rows.append(
                {
                    "baseline": baseline,
                    "stage": stage_name,
                    "start_gp_s": start,
                    "end_gp_s": end,
                    "epochs": len(values),
                    "start_delta_s_m": values.iloc[0] if len(values) else np.nan,
                    "end_delta_s_m": values.iloc[-1] if len(values) else np.nan,
                    "median_delta_s_m": values.median() if len(values) else np.nan,
                    "min_delta_s_m": values.min() if len(values) else np.nan,
                    "max_delta_s_m": values.max() if len(values) else np.nan,
                    "interpretation": "relative forward/back position; not an error metric",
                }
            )
    save_csv(pd.DataFrame(stage_rows), "along_track_relative_position_stage_summary.csv")
    value_col = "signed_mileage_diff_m"
    fig, ax = plt.subplots(figsize=(8.6, 3.8), constrained_layout=True)
    for label, group in combined.groupby("baseline", sort=False):
        ax.plot(group.time, group[value_col], lw=0.85, label=label)
    for boundary in STAGE_BOUNDS[1:-1]:
        ax.axvline(boundary, color="#666666", ls="--", lw=0.9)
    ax.axhline(0, color="#333333", lw=0.8)
    ax.set(xlabel="时间（GPST）", ylabel="沿轨相对位置差 Δs (m)", title="从站相对主站的沿轨前后位置")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    ax.legend(frameon=False)
    fig.savefig(ASSETS / "along_track_relative_position.png", bbox_inches="tight")
    plt.close(fig)


def plot_processing_flow() -> None:
    fig, ax = plt.subplots(figsize=(8.6, 2.2), constrained_layout=True)
    ax.axis("off")
    labels = [
        "GNSS / RTK\n归档数据",
        "时间统一与\n正式运动段截取",
        "UTM 50N\n固定地图匹配",
        "Doppler 阶段\n与异常筛查",
        "统计、对照\n与坐标框架核查",
    ]
    xs = np.linspace(0.08, 0.92, len(labels))
    for idx, (x, label) in enumerate(zip(xs, labels)):
        ax.text(
            x,
            0.5,
            label,
            ha="center",
            va="center",
            transform=ax.transAxes,
            bbox=dict(boxstyle="round,pad=0.5", fc="#EEF4FA", ec="#4C78A8", lw=1.1),
        )
        if idx < len(labels) - 1:
            ax.annotate(
                "",
                xy=(xs[idx + 1] - 0.075, 0.5),
                xytext=(x + 0.075, 0.5),
                xycoords=ax.transAxes,
                arrowprops=dict(arrowstyle="->", color="#555555", lw=1.2),
            )
    ax.text(0.5, 0.9, "实验数据处理流程", ha="center", va="center", transform=ax.transAxes, fontsize=11)
    fig.savefig(ASSETS / "data_processing_flow.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)


def plot_matching_geometry() -> None:
    fig, ax = plt.subplots(figsize=(6.8, 3.0), constrained_layout=True)
    a = np.array([0.8, 0.8]); b = np.array([5.8, 2.4]); p = np.array([3.2, 3.6])
    ab = b - a
    t = np.dot(p - a, ab) / np.dot(ab, ab)
    q = a + np.clip(t, 0, 1) * ab
    ax.plot([a[0], b[0]], [a[1], b[1]], color="#333333", lw=3.0, label="电子轨道中心线有限线段")
    ax.scatter(*p, color="#D62728", s=45, zorder=3, label="GNSS/RTK 轨迹点 P")
    ax.scatter(*q, color="#1F77B4", s=38, zorder=3, label="最近匹配点 P_match")
    ax.plot([p[0], q[0]], [p[1], q[1]], color="#D62728", ls="--", lw=1.7)
    ax.text((p[0] + q[0]) / 2 + 0.12, (p[1] + q[1]) / 2, "d_perp", color="#B22222")
    ax.annotate("正式累计里程递增方向", xy=b, xytext=a + np.array([0.5, -0.65]), arrowprops=dict(arrowstyle="->", color="#2F5D8A"), color="#2F5D8A")
    ax.set_aspect("equal", adjustable="box")
    ax.set_xlim(0.2, 6.4); ax.set_ylim(0.0, 4.2)
    ax.axis("off")
    ax.legend(frameon=False, loc="upper left", fontsize=8)
    fig.savefig(ASSETS / "map_matching_geometry.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)


def main() -> int:
    ASSETS.mkdir(parents=True, exist_ok=True)
    setup_style()
    quality = build_archived_rtk_quality()
    plot_signed_cross_track()
    plot_cross_track_anomalies()
    plot_threshold_sensitivity()
    plot_matched_controls()
    plot_doppler_stages()
    plot_rtk_quality(quality)
    build_along_track_asset()
    plot_processing_flow()
    plot_matching_geometry()
    print(ASSETS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
