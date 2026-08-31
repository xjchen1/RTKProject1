#!/usr/bin/env python3
"""制作面向导师的上半环连续线路分析简化材料。

本脚本只读取上一轮已验证的独立分析输出和正式中心线几何，所有新图表与
Markdown 材料写入新的目录。导师版不展示内部候选区间名称、候选文件名，
也不把空间分箱作为主分析；第三圈保留为浅色的部分覆盖辅助证据。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import load_electronic_map
from rtk_project.utm_map_matching import build_fixed_utm_track


SOURCE_DIR = ROOT / "outputs/环形道/revised_analysis/continuous_upper_half_line_validation_20260827"
OUT_DIR = ROOT / "outputs/环形道/revised_analysis/mentor_simplified_upper_half_material_20260827"
MAP_DIR = ROOT / "data/环形道/环形道电子地图"
MAIN_MAP_FILES = (
    "1zT3合并总(无属性版)_pos_Pieces.txt",
    "new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt",
)
CSV_ENCODING = "utf-8-sig"
VEHICLES = ("主站", "从站1", "从站2")
VEHICLE_COLORS = {"主站": "#1F77B4", "从站1": "#D17A22", "从站2": "#2A9D8F"}
PASS_MARKERS = {1: "o", 2: "s", 3: "^"}
PASS_LINESTYLES = {1: "-", 2: "--", 3: ":"}
PASS_LABELS = {1: "第1圈（近完整）", 2: "第2圈（近完整）", 3: "第3圈（部分覆盖）"}
INK = "#263238"
MUTED = "#5C6872"
GRID = "#D9DEE5"


def choose_font() -> str:
    """选择可用中文字体并关闭 Unicode 减号，保证静态图可读。"""

    from matplotlib import font_manager

    available = {font.name for font in font_manager.fontManager.ttflist}
    for name in (
        "PingFang SC",
        "Hiragino Sans GB",
        "Microsoft YaHei",
        "Noto Sans CJK SC",
        "SimHei",
        "Arial Unicode MS",
    ):
        if name in available:
            plt.rcParams.update({"font.family": name, "axes.unicode_minus": False})
            return name
    plt.rcParams.update({"font.family": "DejaVu Sans", "axes.unicode_minus": False})
    return "DejaVu Sans"


def read_inputs() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """读取上一轮已验证输出，并检查简化材料所需字段。"""

    epoch = pd.read_csv(SOURCE_DIR / "epochwise_pass_region_map_enriched.csv", encoding=CSV_ENCODING)
    laps = pd.read_csv(SOURCE_DIR / "per_vehicle_per_lap_upper_summary.csv", encoding=CSV_ENCODING)
    geometry = pd.read_csv(SOURCE_DIR / "formal_map_geometry_audit.csv", encoding=CSV_ENCODING)
    required = {
        "time",
        "vehicle",
        "pass_id",
        "analysis_region",
        "official_station_m",
        "utm_e_m",
        "utm_n_m",
        "signed_cross_track_m",
    }
    missing = required - set(epoch.columns)
    if missing:
        raise ValueError(f"逐历元输出缺少字段：{sorted(missing)}")
    epoch["time"] = pd.to_datetime(epoch["time"], errors="raise")
    epoch["pass_id"] = pd.to_numeric(epoch["pass_id"], errors="raise").astype(int)
    epoch["official_station_m"] = pd.to_numeric(epoch["official_station_m"], errors="raise")
    epoch["signed_cross_track_m"] = pd.to_numeric(epoch["signed_cross_track_m"], errors="raise")
    if epoch[["utm_e_m", "utm_n_m", "signed_cross_track_m"]].isna().any().any():
        raise ValueError("导师版图表所需 UTM 或横向偏置存在缺失值")
    if set(epoch["vehicle"]) != set(VEHICLES):
        raise ValueError(f"逐历元输出车辆集合异常：{sorted(set(epoch['vehicle']))}")
    state_map = laps.set_index(["vehicle", "pass_id"])["pass_type"].to_dict()
    epoch["pass_type"] = [state_map[(v, p)] for v, p in zip(epoch["vehicle"], epoch["pass_id"])]
    if len(laps) != 9:
        raise ValueError(f"逐圈结果不是三车三圈：{len(laps)} 行")
    if geometry.empty:
        raise ValueError("正式地图几何审计为空")
    return epoch.sort_values(["vehicle", "time"], kind="stable").reset_index(drop=True), laps, geometry.iloc[0]


def stats(values: pd.Series) -> dict[str, float | int]:
    """计算导师表所需的稳健分布摘要。"""

    x = pd.to_numeric(values, errors="coerce").dropna().to_numpy(dtype=float)
    if len(x) == 0:
        return {"n": 0, "median": np.nan, "p25": np.nan, "p75": np.nan, "positive_ratio": np.nan}
    return {
        "n": int(len(x)),
        "median": float(np.median(x)),
        "p25": float(np.quantile(x, 0.25)),
        "p75": float(np.quantile(x, 0.75)),
        "positive_ratio": float(np.mean(x > 0.0)),
    }


def build_main_table(epoch: pd.DataFrame, laps: pd.DataFrame) -> pd.DataFrame:
    """按车辆、圈次输出上半环/下半环主统计表，不包含分箱字段。"""

    rows: list[dict[str, object]] = []
    for vehicle in VEHICLES:
        for pass_id in (1, 2, 3):
            lap = laps.loc[(laps["vehicle"] == vehicle) & (laps["pass_id"] == pass_id)].iloc[0]
            row: dict[str, object] = {
                "车辆": vehicle,
                "圈次": f"第{pass_id}圈",
                "圈次状态": "近完整圈" if lap["pass_type"] == "近完整圈" else "部分圈",
            }
            group = epoch.loc[(epoch["vehicle"] == vehicle) & (epoch["pass_id"] == pass_id)]
            for region, label in (("上半环", "上半环"), ("下半环", "下半环")):
                summary = stats(group.loc[group["analysis_region"] == region, "signed_cross_track_m"])
                row[f"{label}有效历元数"] = summary["n"]
                row[f"{label}中位数(m)"] = summary["median"]
                row[f"{label}P25(m)"] = summary["p25"]
                row[f"{label}P75(m)"] = summary["p75"]
                row[f"{label}P25–P75(m)"] = f"{summary['p25']:.2f}–{summary['p75']:.2f}"
                row[f"{label}正偏置比例"] = summary["positive_ratio"]
            rows.append(row)
    columns = [
        "车辆",
        "圈次",
        "圈次状态",
        "上半环有效历元数",
        "上半环中位数(m)",
        "上半环P25–P75(m)",
        "上半环正偏置比例",
        "下半环有效历元数",
        "下半环中位数(m)",
        "下半环P25–P75(m)",
        "下半环正偏置比例",
        "上半环P25(m)",
        "上半环P75(m)",
        "下半环P25(m)",
        "下半环P75(m)",
    ]
    return pd.DataFrame(rows)[columns]


def format_cell(value: object) -> str:
    """面向 Markdown 的紧凑数值格式。"""

    if value is None or pd.isna(value):
        return "—"
    if isinstance(value, (float, np.floating)):
        return f"{float(value):.2f}"
    return str(value).replace("|", "\\|").replace("\n", "<br>")


def markdown_table(frame: pd.DataFrame, columns: list[str] | None = None) -> str:
    """生成不依赖 tabulate 的 Markdown 表。"""

    data = frame[columns] if columns else frame
    headers = [str(column) for column in data.columns]
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in data.itertuples(index=False, name=None):
        lines.append("| " + " | ".join(format_cell(value) for value in row) + " |")
    return "\n".join(lines)


def interpolate_track(track, station_m: float) -> tuple[float, float]:
    """在线性正式累计里程上插值中心线 UTM 坐标。"""

    station = float(np.clip(station_m, 0.0, float(track.loop_length_m)))
    return (
        float(np.interp(station, track.station_m, track.easting_m)),
        float(np.interp(station, track.station_m, track.northing_m)),
    )


def track_tangent(track, station_m: float) -> tuple[float, float]:
    """返回正式中心线在给定里程处的单位切向量。"""

    station = float(np.clip(station_m, 0.0, float(track.loop_length_m)))
    index = int(np.searchsorted(track.station_m, station, side="right") - 1)
    index = max(0, min(index, len(track.station_m) - 2))
    dx = float(track.easting_m[index + 1] - track.easting_m[index])
    dy = float(track.northing_m[index + 1] - track.northing_m[index])
    length = float(np.hypot(dx, dy))
    return dx / length, dy / length


def upper_arc_xy(track, start_m: float, end_m: float) -> tuple[np.ndarray, np.ndarray]:
    """返回不跨 0/L 的北侧上半环中心线弧段。"""

    mask = (track.station_m >= start_m) & (track.station_m <= end_m)
    start = interpolate_track(track, start_m)
    end = interpolate_track(track, end_m)
    return (
        np.r_[start[0], track.easting_m[mask], end[0]],
        np.r_[start[1], track.northing_m[mask], end[1]],
    )


def load_track():
    """读取正式中心线用于导师版背景图，不展示文件名。"""

    pieces = load_electronic_map(MAP_DIR)
    return build_fixed_utm_track(pieces, MAIN_MAP_FILES, epsg=32650)


def plot_figure1(epoch: pd.DataFrame, geometry: pd.Series, track, path: Path) -> None:
    """图1：整体空间背景图。"""

    start = float(geometry["upper_start_m"])
    end = float(geometry["upper_end_m"])
    upper_e, upper_n = upper_arc_xy(track, start, end)
    fig, ax = plt.subplots(figsize=(11.5, 10.0), dpi=180)
    # 上半环用浅色宽带表示，不让它覆盖正式中心线或车辆轨迹。
    ax.plot(upper_e, upper_n, color="#DCE7EE", lw=18.0, alpha=0.78, solid_capstyle="round", zorder=1)
    ax.plot(track.easting_m, track.northing_m, color="#4F5960", lw=2.8, label="正式电子地图中心线", zorder=2)

    for vehicle in VEHICLES:
        color = VEHICLE_COLORS[vehicle]
        for pass_id in (1, 2, 3):
            group = epoch.loc[(epoch["vehicle"] == vehicle) & (epoch["pass_id"] == pass_id)].sort_values("time", kind="stable")
            alpha = 0.38 if pass_id == 3 else 0.78
            lw = 1.0 if pass_id == 3 else 1.35
            ax.plot(
                group["utm_e_m"],
                group["utm_n_m"],
                color=color,
                lw=lw,
                alpha=alpha,
                ls=PASS_LINESTYLES[pass_id],
                zorder=4,
            )

    # 只保留小型里程方向箭头，避免用大箭头抢占轨迹背景。
    for station in np.arange(600.0, float(track.loop_length_m) - 220.0, 900.0):
        p0 = interpolate_track(track, station)
        p1 = interpolate_track(track, station + 120.0)
        ax.annotate(
            "",
            xy=p1,
            xytext=p0,
            arrowprops={"arrowstyle": "-|>", "color": "#66727A", "lw": 0.9, "alpha": 0.78},
            zorder=6,
        )

    p_start = interpolate_track(track, start)
    p_end = interpolate_track(track, end)
    ax.scatter([p_start[0], p_end[0]], [p_start[1], p_end[1]], marker="^", s=60, color=INK, zorder=8)
    ax.text(p_start[0], p_start[1], f"上半环起点\n正式累计里程 S={start:.1f} m", ha="right", va="bottom", fontsize=8.8, bbox={"boxstyle": "round,pad=0.2", "fc": "white", "ec": "#6C757D", "alpha": 0.9}, zorder=8)
    ax.text(p_end[0], p_end[1], f"上半环终点\n正式累计里程 S={end:.1f} m", ha="left", va="top", fontsize=8.8, bbox={"boxstyle": "round,pad=0.2", "fc": "white", "ec": "#6C757D", "alpha": 0.9}, zorder=8)
    origin = interpolate_track(track, 0.0)
    ax.scatter([origin[0]], [origin[1]], marker="*", s=100, color="#9E2A2B", zorder=8)
    ax.text(origin[0], origin[1], "正式累计里程 0/L", color="#9E2A2B", fontsize=8.8, ha="left", va="bottom", zorder=8)

    vehicle_handles = [Line2D([], [], color=VEHICLE_COLORS[v], lw=2.2, label=v) for v in VEHICLES]
    pass_handles = [
        Line2D([], [], color=INK, lw=2.0, ls=PASS_LINESTYLES[p], marker=PASS_MARKERS[p], markersize=4.5, label=PASS_LABELS[p])
        for p in (1, 2, 3)
    ]
    extra_handles = [
        Patch(facecolor="#DCE7EE", edgecolor="#A9C5D2", alpha=0.86, label="北侧上半环"),
        Line2D([], [], color="#4F5960", lw=2.8, label="正式电子地图中心线"),
    ]
    ax.legend(handles=vehicle_handles + pass_handles + extra_handles, loc="upper left", frameon=True, framealpha=0.94, fontsize=8.7, ncol=2)
    ax.set_title("三车各圈GNSS轨迹与正式电子地图中心线", fontsize=15, color=INK, pad=12)
    ax.set_xlabel("UTM Easting / m")
    ax.set_ylabel("UTM Northing / m（北向朝上）")
    ax.set_aspect("equal", adjustable="datalim")
    ax.grid(True, color=GRID, linewidth=0.6)
    ax.ticklabel_format(style="plain", axis="both", useOffset=False)
    ax.text(
        0.99,
        0.02,
        f"正式累计里程递增方向：{geometry['orientation']}\n箭头：正式累计里程递增\n正值=中心线外侧；负值=中心线内侧",
        transform=ax.transAxes,
        ha="right",
        va="bottom",
        fontsize=9,
        color=MUTED,
        bbox={"boxstyle": "round,pad=0.25", "fc": "white", "ec": "#AAB2B8", "alpha": 0.92},
    )
    fig.text(
        0.5,
        0.012,
        "本图用于说明三车各圈均沿同一闭环空间走廊运行。由于环形尺度较大，图中不能直接分辨2–3 m级横向偏置，定量结果见图2和图3。",
        ha="center",
        fontsize=9.2,
        color=MUTED,
    )
    fig.tight_layout(rect=(0.02, 0.035, 0.995, 0.98))
    fig.savefig(path, dpi=240, facecolor="white", bbox_inches="tight")
    plt.close(fig)


def plot_figure2(epoch: pd.DataFrame, geometry: pd.Series, path: Path) -> None:
    """图2：上半环每一个有效历元的横向偏置散点。"""

    start = float(geometry["upper_start_m"])
    end = float(geometry["upper_end_m"])
    upper = epoch.loc[epoch["analysis_region"] == "上半环"].copy()
    values = upper["signed_cross_track_m"].to_numpy(dtype=float)
    data_min = float(np.nanmin(values))
    data_max = float(np.nanmax(values))
    full_pad = max(0.5, 0.06 * (data_max - data_min))
    full_limits = (float(np.floor(data_min - full_pad)), float(np.ceil(data_max + full_pad)))
    zoom_limits = (-1.0, 6.0)

    fig, axes = plt.subplots(
        3,
        2,
        figsize=(15.2, 11.0),
        sharex="col",
        sharey="col",
        dpi=180,
        gridspec_kw={"wspace": 0.12, "hspace": 0.25},
    )
    for row, vehicle in enumerate(VEHICLES):
        color = VEHICLE_COLORS[vehicle]
        counts = [int(len(upper.loc[(upper["vehicle"] == vehicle) & (upper["pass_id"] == p)])) for p in (1, 2, 3)]
        count_text = "；".join(
            f"第{p}圈 N={n}" + ("（部分覆盖）" if p == 3 else "")
            for p, n in zip((1, 2, 3), counts)
        )
        for col in range(2):
            ax = axes[row, col]
            for pass_id in (1, 2, 3):
                group = upper.loc[(upper["vehicle"] == vehicle) & (upper["pass_id"] == pass_id)]
                alpha = 0.42 if pass_id == 1 else 0.36 if pass_id == 2 else 0.19
                size = 12 if pass_id < 3 else 15
                ax.scatter(
                    group["official_station_m"],
                    group["signed_cross_track_m"],
                    s=size,
                    marker=PASS_MARKERS[pass_id],
                    color=color,
                    alpha=alpha,
                    edgecolors="none",
                    rasterized=True,
                    zorder=2,
                )
            ax.axhline(0.0, color=INK, lw=1.15, zorder=4)
            ax.axvline(start, color="#71808A", lw=0.85, ls=(0, (3, 2)), zorder=1)
            ax.axvline(end, color="#71808A", lw=0.85, ls=(0, (3, 2)), zorder=1)
            ax.set_xlim(start, end)
            ax.set_ylim(full_limits if col == 0 else zoom_limits)
            ax.text(0.995, 0.94, count_text, transform=ax.transAxes, ha="right", va="top", fontsize=8.1, color=MUTED)
            if col == 0:
                ax.set_title(f"{vehicle}｜完整范围（保留全部异常值）", loc="left", fontsize=11.5, color=INK, pad=5)
                ax.set_ylabel("相对正式中心线的横向偏置 / m")
            else:
                ax.set_title(f"{vehicle}｜主体范围放大（-1至6 m）", loc="left", fontsize=11.5, color=INK, pad=5)
                ax.text(
                    0.02,
                    0.94,
                    "主体范围放大\n完整异常值见左侧完整范围图",
                    transform=ax.transAxes,
                    ha="left",
                    va="top",
                    fontsize=8.1,
                    color=MUTED,
                    bbox={"boxstyle": "round,pad=0.22", "fc": "white", "ec": "#C1CBD1", "alpha": 0.82},
                )
            ax.grid(True, color=GRID, linewidth=0.6)
            ax.spines["top"].set_visible(False)
            ax.spines["right"].set_visible(False)
    pass_handles = [
        Line2D([], [], color=INK, marker=PASS_MARKERS[p], lw=0, markersize=6.5, alpha=0.95 if p < 3 else 0.38, label=PASS_LABELS[p])
        for p in (1, 2, 3)
    ]
    fig.legend(handles=pass_handles, loc="upper center", bbox_to_anchor=(0.5, 0.958), frameon=False, ncol=3, fontsize=8.8)
    axes[-1, 0].set_xlabel("正式累计里程（S_match）/ m")
    axes[-1, 1].set_xlabel("正式累计里程（S_match）/ m")
    fig.suptitle("三车各圈北侧上半环逐历元横向偏置随正式累计里程变化", fontsize=15, color=INK, y=0.995)
    fig.text(
        0.5,
        0.918,
        "正值=中心线外侧；负值=中心线内侧。读图重点：在上半环较长的有效观测里程范围内，三车多圈反复出现正向横向偏置。",
        ha="center",
        fontsize=9.1,
        color=MUTED,
    )
    fig.text(
        0.5,
        0.012,
        "每个点代表一个有效历元；右侧为主体范围放大，完整异常值见左侧完整范围图。",
        ha="center",
        fontsize=9.2,
        color=MUTED,
    )
    fig.subplots_adjust(left=0.065, right=0.985, bottom=0.08, top=0.855, wspace=0.12, hspace=0.28)
    fig.savefig(path, dpi=240, facecolor="white", bbox_inches="tight")
    plt.close(fig)


def plot_figure3(epoch: pd.DataFrame, path: Path) -> None:
    """图3：三车三圈上、下半环逐历元分布的完整范围与主体细节。"""

    rng = np.random.default_rng(20260827)
    fig, axes = plt.subplots(
        3,
        2,
        figsize=(15.0, 11.8),
        dpi=180,
        gridspec_kw={"width_ratios": [1.35, 1.0], "wspace": 0.20, "hspace": 0.27},
    )
    all_values = epoch["signed_cross_track_m"].to_numpy(dtype=float)
    max_value = float(np.nanmax(all_values))
    min_value = float(np.nanmin(all_values))
    raw_pad = max(0.5, 0.04 * (max_value - min_value))
    raw_limits = (float(np.floor(min_value - raw_pad)), float(np.ceil(max_value + raw_pad)))
    zoom_limits = (0.0, 5.0)
    offsets = {1: -0.13, 2: 0.0, 3: 0.13}
    for row, vehicle in enumerate(VEHICLES):
        raw_ax, zoom_ax = axes[row]
        color = VEHICLE_COLORS[vehicle]
        vehicle_frame = epoch.loc[epoch["vehicle"] == vehicle]
        group_counts = []
        for base_x, region in enumerate(("上半环", "下半环")):
            region_frame = vehicle_frame.loc[vehicle_frame["analysis_region"] == region]
            group_counts.append(len(region_frame))
            for ax in (raw_ax, zoom_ax):
                for pass_id in (1, 2, 3):
                    values = region_frame.loc[region_frame["pass_id"] == pass_id, "signed_cross_track_m"].to_numpy(dtype=float)
                    if len(values) == 0:
                        continue
                    x = np.full(len(values), base_x + offsets[pass_id], dtype=float) + rng.normal(0.0, 0.035, len(values))
                    alpha = 0.44 if pass_id == 1 else 0.38 if pass_id == 2 else 0.20
                    ax.scatter(x, values, s=11 if pass_id < 3 else 13, marker=PASS_MARKERS[pass_id], color=color, alpha=alpha, edgecolors="none", rasterized=True, zorder=2)
                n_y = raw_limits[1] - 0.045 * (raw_limits[1] - raw_limits[0]) if ax is raw_ax else zoom_limits[1] - 0.08 * (zoom_limits[1] - zoom_limits[0])
                ax.text(base_x, n_y, f"N={len(region_frame)}", ha="center", va="top", fontsize=8.2, color=MUTED)

        for ax, view_label, limits in (
            (raw_ax, "完整范围（保留全部异常值）", raw_limits),
            (zoom_ax, "0–5 m主体细节", zoom_limits),
        ):
            ax.axhline(0.0, color=INK, lw=1.1, zorder=4)
            ax.set_title(f"{vehicle}｜逐历元分布（{view_label}）", loc="left", fontsize=11.5, color=INK, pad=5)
            ax.set_ylabel("横向偏置 / m")
            ax.set_ylim(*limits)
            ax.set_xlim(-0.42, 1.42)
            ax.set_xticks([0.0, 1.0])
            ax.set_xticklabels(["上半环", "下半环"], fontsize=9.5)
            ax.grid(axis="y", color=GRID, linewidth=0.6)
            ax.spines["top"].set_visible(False)
            ax.spines["right"].set_visible(False)
        zoom_ax.text(
            0.98,
            0.06,
            "主体细节；完整异常值见左侧",
            transform=zoom_ax.transAxes,
            ha="right",
            va="bottom",
            fontsize=7.8,
            color=MUTED,
            bbox={"boxstyle": "round,pad=0.18", "fc": "white", "ec": "#C1CBD1", "alpha": 0.82},
        )

    pass_handles = [
        Line2D([], [], color=VEHICLE_COLORS["主站"], marker=PASS_MARKERS[p], lw=0, markersize=6.5, alpha=0.95 if p < 3 else 0.38, label=PASS_LABELS[p])
        for p in (1, 2, 3)
    ]
    fig.legend(
        handles=pass_handles,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.966),
        frameon=False,
        ncol=3,
        fontsize=8.5,
    )
    axes[-1, 0].set_xlabel("空间区域")
    axes[-1, 1].set_xlabel("空间区域")
    fig.suptitle("三车各圈上、下半环逐历元横向偏置分布（完整范围与0–5 m主体细节）", fontsize=15, color=INK, y=0.995)
    fig.text(
        0.73,
        0.918,
        "前两次近完整运行的6组车辆—圈次比较中，上半环中位数均高于下半环，差值约1.5–2.2 m。",
        ha="center",
        va="top",
        fontsize=9.0,
        color=INK,
        bbox={"boxstyle": "round,pad=0.3", "fc": "#EEF4F7", "ec": "#B7C9D1", "alpha": 0.94},
    )
    fig.text(
        0.5,
        0.012,
        "左侧为完整范围并保留全部异常值；右侧为0–5 m主体细节，完整异常值见左侧。每个点代表一个有效历元；相邻历元存在时间相关性，N表示有效历元数量，不等于独立样本数。",
        ha="center",
        fontsize=8.9,
        color=MUTED,
    )
    fig.subplots_adjust(left=0.05, right=0.985, bottom=0.09, top=0.84, wspace=0.20, hspace=0.28)
    fig.savefig(path, dpi=240, facecolor="white", bbox_inches="tight")
    plt.close(fig)


def complete_region_summary(epoch: pd.DataFrame) -> pd.DataFrame:
    """计算前两圈合并后的上、下半环摘要，供导师版正文使用。"""

    complete = epoch.loc[epoch["pass_id"].isin((1, 2))]
    rows = []
    for vehicle in VEHICLES:
        for region in ("上半环", "下半环"):
            summary = stats(complete.loc[(complete["vehicle"] == vehicle) & (complete["analysis_region"] == region), "signed_cross_track_m"])
            rows.append({"车辆": vehicle, "区域": region, **summary})
    return pd.DataFrame(rows)


def build_material(epoch: pd.DataFrame, laps: pd.DataFrame, geometry: pd.Series, main_table: pd.DataFrame, cross: pd.DataFrame) -> str:
    """生成简化版导师阅读材料。"""

    summary = complete_region_summary(epoch)
    upper = summary.loc[summary["区域"] == "上半环"].set_index("车辆")
    lower = summary.loc[summary["区域"] == "下半环"].set_index("车辆")
    pair = cross.loc[(cross["pass_a"] == 1) & (cross["pass_b"] == 2)].copy()
    same_min, same_max = float(pair["signed_median_same_sign_ratio"].min()), float(pair["signed_median_same_sign_ratio"].max())
    diff_min, diff_max = float(pair["signed_abs_difference_median_m"].min()), float(pair["signed_abs_difference_median_m"].max())
    complete_cover = laps.loc[laps["pass_type"] == "近完整圈", "progress_coverage_ratio"]
    partial = laps.loc[laps["pass_type"] == "部分圈", ["vehicle", "progress_coverage_ratio"]]
    partial_text = "；".join(f"{row.vehicle}{row.progress_coverage_ratio:.1%}" for row in partial.itertuples(index=False))
    table_columns = [
        "车辆", "圈次", "圈次状态", "上半环有效历元数", "上半环中位数(m)", "上半环P25–P75(m)", "上半环正偏置比例",
        "下半环有效历元数", "下半环中位数(m)", "下半环P25–P75(m)", "下半环正偏置比例",
    ]
    table_text = markdown_table(main_table, table_columns)
    comparison_lines = []
    for vehicle in VEHICLES:
        comparison_lines.append(
            f"| {vehicle} | {upper.loc[vehicle, 'median']:.2f} | {lower.loc[vehicle, 'median']:.2f} | {upper.loc[vehicle, 'positive_ratio']:.1%} | {lower.loc[vehicle, 'positive_ratio']:.1%} |"
        )
    comparison_table = "\n".join([
        "| 车辆 | 前两圈上半环中位数(m) | 前两圈下半环中位数(m) | 上半环正偏置比例 | 下半环正偏置比例 |",
        "| --- | ---: | ---: | ---: | ---: |",
        *comparison_lines,
    ])
    return f"""# 导师简化版分析材料：三车北侧上半环空间偏置

观测时间：2026-04-16 07:11:31–07:45:00。北侧上半环按正式电子地图几何定义，对应正式累计里程 \\(S_{{\\mathrm{{match}}}}\\)= {float(geometry['upper_start_m']):.1f}–{float(geometry['upper_end_m']):.1f} m，长度约 {float(geometry['upper_length_m']):.0f} m。

## 结论先行

> 三车三次运行数据显示，在正式电子地图定义的北侧上半环范围内，车辆相对中心线总体表现出重复的外侧横向偏置。前两次近完整运行中，三辆车上半环偏置中位数约为2.3–3.0 m，正偏置比例约为97%–99%；下半环偏置中位数约为0.8–1.0 m。由此可见，该偏差并非单一车辆或单一圈次的偶发现象，而具有跨车辆、跨圈次和空间区域重复性。该现象与当前单中心线电子地图未充分表达上半环邻近线路的假设相容，但也可能包含电子地图中心线代表误差和共同定位误差，现有数据尚不能确认具体物理线路身份。

第1圈和第2圈为近完整圈，是主要判断依据；第3圈为部分覆盖，仅作为辅助验证，不与前两圈等权合并。第三圈全圈覆盖率为：{partial_text}。

## 主统计表

{table_text}

表中每个点的横向偏置单位为m。主要结论以前两次近完整运行作为依据；第三次部分圈仅作辅助参考。

## 上半环与下半环对照

{comparison_table}

前两圈合并后，上半环相对于下半环的典型偏置更大，且三辆车均呈现相同方向差异。下半环仍存在小幅正偏置，因此该对照支持空间非均匀偏置，但不能单独证明存在另一条轨道。

## 圈次重复性

三辆车第1、2圈在相同正式累计里程位置的同侧比例约为 {same_min:.1%}–{same_max:.1%}，两圈偏置差的中位数约为 {diff_min:.1f}–{diff_max:.1f} m。说明偏置方向和总体水平具有重复性，但局部波动形状并非逐点完全相同。

## 图件

### 图1：整体空间背景

![三车各圈GNSS轨迹与正式电子地图中心线](figure1_mentor_overview.png)

图1用于说明三辆车各圈均沿同一闭环空间走廊运行。由于环形尺度较大，图中不能直接分辨2–3 m级横向偏置；正值表示中心线外侧，负值表示中心线内侧，定量结果见图2和图3。

### 图2：逐历元上半环偏置

![三车各圈北侧上半环逐历元横向偏置](figure2_mentor_upper_half_epochwise_offset.png)

图2保留全部有效逐历元点，并同时给出完整异常值范围和−1至6 m主体范围放大视图。第3圈使用浅色三角形并标注部分覆盖；未使用空间分箱或平滑曲线作为主线。图中表达的是：在上半环较长的有效观测里程范围内，三车多圈反复出现正向横向偏置。

### 图3：上、下半环逐历元分布

![三车各圈上、下半环逐历元横向偏置分布（完整范围与0–5 m主体细节）](figure3_mentor_upper_lower_epochwise_distribution.png)

图3左侧保留全部逐历元分布，右侧为同一批上、下半环逐历元数据的0–5 m主体细节；完整异常值仍保留在左侧。前两次近完整运行的6组车辆—圈次比较中，上半环中位数均高于下半环。每个点代表一个有效历元；相邻历元存在时间相关性，因此N表示数据覆盖规模，不等同于独立样本数。

## 为什么使用中位数

横向偏置序列中包含少量较大的GNSS误差、匹配跳变和局部异常点，均值容易受到这些极端值影响。因此采用中位数表示典型偏置水平，并同时给出P25–P75范围描述数据离散程度。均值不作为主要判据。

## 结论边界

可以确认的是：三车在上半环重复表现出相近方向和总体幅度的空间偏置。

不能直接确认的是：

- 已经存在另一条物理轨道；
- 三车每一圈都位于同一条物理线路；
- 车辆已经运行在重载试验线。

最准确的表述是：上半环存在跨车辆、跨圈次重复的空间偏置现象，该现象与当前单中心线地图未充分表达邻近线路的假设相容，但仍不能完成具体线路身份确认。

## 必须保留的限制

1. “主环线匹配率”表示算法在当前可用地图候选中的匹配结果，不等于真实物理轨道身份。
2. 当前电子地图未完整包含重载试验线等所有可能物理线路，具体线路身份现有资料无法确认。
3. 三车共享主站single绝对定位基准，三车一致不能视为三个完全独立的绝对验证。
4. 第3圈覆盖不完整，不能与前两圈等权。
5. 上半环与下半环的差异支持空间非均匀偏置，但不能单独证明存在另一条轨道。
6. 外部线路图是否已经与正式UTM坐标完成配准，现有资料无法确认。
7. 需要带坐标的多轨道电子地图、线路设计资料或现场测量数据，才能完成物理线路身份确认。

## 下一步最小验证

取得带坐标、带属性的重载试验线或邻近线路中心线，与正式中心线完成配准；再比较车辆到两条线路的几何距离是否在整个北侧上半环持续降低，并结合道岔/并线位置和独立绝对定位控制点排除共同定位误差。
"""


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    font_name = choose_font()
    epoch, laps, geometry = read_inputs()
    track = load_track()
    main_table = build_main_table(epoch, laps)
    cross = pd.read_csv(SOURCE_DIR / "cross_lap_upper_profile_consistency.csv", encoding=CSV_ENCODING)
    main_table.to_csv(OUT_DIR / "mentor_main_statistics.csv", index=False, encoding=CSV_ENCODING)
    table_columns = [
        "车辆", "圈次", "圈次状态", "上半环有效历元数", "上半环中位数(m)", "上半环P25–P75(m)", "上半环正偏置比例",
        "下半环有效历元数", "下半环中位数(m)", "下半环P25–P75(m)", "下半环正偏置比例",
    ]
    table_note = """# 导师版主统计表

主要结论以前两次近完整运行作为依据；第三次部分圈仅作辅助参考。

""" + markdown_table(main_table, table_columns) + """

表下注：横向偏置单位为m；每个有效历元存在时间相关性，N表示覆盖规模，不等同于独立样本数。
"""
    (OUT_DIR / "mentor_main_statistics.md").write_text(table_note, encoding="utf-8")

    figure1 = OUT_DIR / "figure1_mentor_overview.png"
    figure2 = OUT_DIR / "figure2_mentor_upper_half_epochwise_offset.png"
    figure3 = OUT_DIR / "figure3_mentor_upper_lower_epochwise_distribution.png"
    plot_figure1(epoch, geometry, track, figure1)
    plot_figure2(epoch, geometry, figure2)
    plot_figure3(epoch, figure3)
    material = build_material(epoch, laps, geometry, main_table, cross)
    (OUT_DIR / "mentor_simplified_analysis.md").write_text(material, encoding="utf-8")

    manifest = {
        "material": "mentor_simplified_upper_half_material",
        "date": "2026-08-27",
        "source_analysis_dir": str(SOURCE_DIR),
        "output_dir": str(OUT_DIR),
        "formal_upper_half_m": [float(geometry["upper_start_m"]), float(geometry["upper_end_m"])],
        "formal_upper_half_length_m": float(geometry["upper_length_m"]),
        "third_pass_status": "仅作辅助参考；不与前两圈等权合并",
        "epochwise_points_plotted": True,
        "figure1_space_corridor_background": True,
        "figure2_full_range_and_body_zoom": True,
        "figure3_raw_distribution_full_and_zoom": True,
        "spatial_binning_in_main_material": False,
        "candidate_interval_labels_in_material": False,
        "candidate_file_names_in_material": False,
        "raw_rinex_read": False,
        "outputs": [str(path) for path in (figure1, figure2, figure3, OUT_DIR / "mentor_main_statistics.csv", OUT_DIR / "mentor_main_statistics.md", OUT_DIR / "mentor_simplified_analysis.md")],
        "font": font_name,
    }
    (OUT_DIR / "mentor_material_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "output_dir": str(OUT_DIR),
        "font": font_name,
        "table_rows": len(main_table),
        "figure_paths": [str(figure1), str(figure2), str(figure3)],
        "upper_half": [float(geometry["upper_start_m"]), float(geometry["upper_end_m"])],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
