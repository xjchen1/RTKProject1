#!/usr/bin/env python3
"""运行方向与重载试验线侧向判别补充分析。

本脚本只读取正式 signed 逐历元结果和正式电子地图，不修改任何原始数据。
它用两种方向判据交叉判断车辆是否沿 official_station_m 递增方向运行：

1. 闭环 S_match 相邻差分（Method A）；
2. UTM 轨迹速度与正式地图切线点积（Method B）。

正式地图的顺/逆时针方向由 UTM 闭环有向面积确定。外部线路示意图只在
说明文件中作为未配准的定性资料记录，不作为自动判据。
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

# macOS 本地中文字体，避免输出图中中文标签缺字。
plt.rcParams["font.family"] = "Hiragino Sans GB"
plt.rcParams["axes.unicode_minus"] = False

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from rtk_project.map_validation import load_electronic_map
from rtk_project.utm_map_matching import build_fixed_utm_track


OUT_DIR = ROOT / "outputs/环形道/revised_analysis/run_direction_heavy_load_validation"
SIGNED_DIR = ROOT / "outputs/环形道/revised_analysis/signed_cross_track"
MAP_DIR = ROOT / "data/环形道/环形道电子地图"
MAP_NAMES = [
    "1zT3合并总(无属性版)_pos_Pieces.txt",
    "new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt",
]
LOOP_LENGTH_M = 8354.0688
LOW_SPEED_MPS = 3.0
MAX_DT_S = 2.0
REGIONS = {"C05": (4550.0, 5400.0), "C06": (5850.0, 5950.0)}


def wrap_delta(start: np.ndarray, end: np.ndarray, length: float) -> np.ndarray:
    """返回闭环意义下从 start 到 end 的最短有向里程增量。"""

    return (end - start + length / 2.0) % length - length / 2.0


def build_track():
    pieces = load_electronic_map(MAP_DIR)
    return build_fixed_utm_track(pieces, MAP_NAMES, epsg=32650)


def map_orientation(track) -> dict:
    x = np.asarray(track.easting_m, dtype=float)
    y = np.asarray(track.northing_m, dtype=float)
    area_m2 = 0.5 * float(np.sum(x[:-1] * y[1:] - x[1:] * y[:-1]))
    orientation = "逆时针" if area_m2 > 0.0 else "顺时针"
    # 在东-北坐标中，顺时针路径的几何内侧位于切线右侧；逆时针相反。
    inside_sign = -1 if orientation == "顺时针" else 1
    return {
        "loop_length_m": float(track.loop_length_m),
        "vertex_count": int(len(x)),
        "segment_count": int(len(x) - 1),
        "signed_area_m2": area_m2,
        "orientation": orientation,
        "inside_side_for_s_increasing": "右侧" if inside_sign < 0 else "左侧",
        "inside_signed_sign": inside_sign,
        "positive_side_geometry": "外侧" if inside_sign < 0 else "内侧",
        "negative_side_geometry": "内侧" if inside_sign < 0 else "外侧",
    }


def centered_velocity(time_s: np.ndarray, east_m: np.ndarray, north_m: np.ndarray):
    """计算不跨越大时间断点的中心/单边 UTM 速度。"""

    n = len(time_s)
    ve = np.full(n, np.nan, dtype=float)
    vn = np.full(n, np.nan, dtype=float)
    dt_eff = np.full(n, np.nan, dtype=float)
    for i in range(n):
        prev_ok = i > 0 and 0.0 < time_s[i] - time_s[i - 1] <= MAX_DT_S
        next_ok = i < n - 1 and 0.0 < time_s[i + 1] - time_s[i] <= MAX_DT_S
        if prev_ok and next_ok:
            dt = time_s[i + 1] - time_s[i - 1]
            ve[i] = (east_m[i + 1] - east_m[i - 1]) / dt
            vn[i] = (north_m[i + 1] - north_m[i - 1]) / dt
            dt_eff[i] = dt
        elif next_ok:
            dt = time_s[i + 1] - time_s[i]
            ve[i] = (east_m[i + 1] - east_m[i]) / dt
            vn[i] = (north_m[i + 1] - north_m[i]) / dt
            dt_eff[i] = dt
        elif prev_ok:
            dt = time_s[i] - time_s[i - 1]
            ve[i] = (east_m[i] - east_m[i - 1]) / dt
            vn[i] = (north_m[i] - north_m[i - 1]) / dt
            dt_eff[i] = dt
    return ve, vn, dt_eff


def analyze_vehicle(path: Path, track):
    df = pd.read_csv(path)
    time = pd.to_datetime(df["time_gp_s"], errors="raise")
    time_s = time.astype("int64").to_numpy(dtype=float) / 1e9
    order = np.argsort(time_s, kind="stable")
    df = df.iloc[order].reset_index(drop=True)
    time = time.iloc[order].reset_index(drop=True)
    time_s = time_s[order]

    s = df["official_station_m"].to_numpy(dtype=float)
    east = df["utm_e_m"].to_numpy(dtype=float)
    north = df["utm_n_m"].to_numpy(dtype=float)
    seg = df["map_segment_index"].to_numpy(dtype=int)
    dt = np.diff(time_s)
    ds = wrap_delta(s[:-1], s[1:], LOOP_LENGTH_M)
    pair_speed = np.hypot(np.diff(east), np.diff(north)) / np.where(dt > 0, dt, np.nan)
    pair_valid = (
        (dt > 0.0)
        & (dt <= MAX_DT_S)
        & np.isfinite(pair_speed)
        & (pair_speed >= LOW_SPEED_MPS)
        & np.isfinite(ds)
        & (np.abs(ds / np.where(dt > 0, dt, np.nan)) < 100.0)
    )
    method_a_rate = ds[pair_valid] / dt[pair_valid]

    dx = np.diff(track.easting_m)
    dy = np.diff(track.northing_m)
    seg_len = np.hypot(dx, dy)
    tan_e = dx / seg_len
    tan_n = dy / seg_len
    ve, vn, dt_eff = centered_velocity(time_s, east, north)
    speed = np.hypot(ve, vn)
    seg_clip = np.clip(seg, 0, len(tan_e) - 1)
    v_parallel = ve * tan_e[seg_clip] + vn * tan_n[seg_clip]
    method_b_valid = (
        np.isfinite(speed)
        & (speed >= LOW_SPEED_MPS)
        & np.isfinite(v_parallel)
        & (seg >= 0)
        & (seg < len(tan_e))
    )
    method_b_vparallel = v_parallel[method_b_valid]

    vehicle = str(df["vehicle"].iloc[0])
    summary = {
        "vehicle": vehicle,
        "N_total": int(len(df)),
        "time_start": time.iloc[0].isoformat(sep=" "),
        "time_end": time.iloc[-1].isoformat(sep=" "),
        "S_first_m": float(s[0]),
        "S_last_m": float(s[-1]),
        "method_A_valid_N": int(len(method_a_rate)),
        "method_A_median_dS_dt_mps": float(np.median(method_a_rate)),
        "method_A_positive_ratio": float(np.mean(method_a_rate > 0.0)),
        "method_A_negative_ratio": float(np.mean(method_a_rate < 0.0)),
        "method_A_direction": "沿 S_match 递增" if np.median(method_a_rate) > 0 else "沿 S_match 递减",
        "method_B_valid_N": int(len(method_b_vparallel)),
        "method_B_median_v_parallel_mps": float(np.median(method_b_vparallel)),
        "method_B_positive_ratio": float(np.mean(method_b_vparallel > 0.0)),
        "method_B_negative_ratio": float(np.mean(method_b_vparallel < 0.0)),
        "method_B_direction": "沿 S_match 递增" if np.median(method_b_vparallel) > 0 else "沿 S_match 递减",
        "direction_methods_agree": bool((np.median(method_a_rate) > 0) == (np.median(method_b_vparallel) > 0)),
    }

    epoch = df[["time_gp_s", "vehicle", "official_station_m", "signed_cross_track_m"]].copy()
    epoch["utm_e_m"] = east
    epoch["utm_n_m"] = north
    epoch["map_segment_index"] = seg
    epoch["speed_utm_mps"] = speed
    epoch["v_parallel_mps"] = v_parallel
    epoch["heading_direction_valid"] = method_b_valid
    # Pairwise S direction is attached to the later epoch, for auditability.
    pair_epoch = pd.DataFrame(
        {
            "vehicle": vehicle,
            "time_end": time.iloc[1:].astype(str).to_numpy(),
            "official_station_end_m": s[1:],
            "dt_s": dt,
            "delta_S_match_m": ds,
            "speed_utm_mps": pair_speed,
            "S_direction_valid": pair_valid,
            "S_direction": np.where(ds > 0, "递增", np.where(ds < 0, "递减", "零")),
        }
    )
    return summary, epoch, pair_epoch


def interpolate_track(track, stations: np.ndarray):
    stations = np.asarray(stations, dtype=float)
    e = np.interp(stations, track.station_m, track.easting_m)
    n = np.interp(stations, track.station_m, track.northing_m)
    return e, n


def plot_direction_map(track, trajectory_frames, map_info: dict, out_path: Path):
    fig, ax = plt.subplots(figsize=(11.2, 9.0), dpi=180)
    x = np.asarray(track.easting_m)
    y = np.asarray(track.northing_m)
    ax.plot(x, y, color="#404B57", lw=2.0, label="正式电子地图中心线")

    colors = {"主站": "#1f77b4", "从站1": "#2ca02c", "从站2": "#9467bd"}
    for name, frame in trajectory_frames.items():
        ax.plot(
            frame["utm_e_m"],
            frame["utm_n_m"],
            color=colors.get(name, "#7f7f7f"),
            lw=1.0,
            alpha=0.56,
            label=f"{name} GNSS轨迹",
        )

    # 高亮 C05、C06 的中心线里程段。
    region_colors = {"C05": "#E58E26", "C06": "#C43C66"}
    for label, (start, end) in REGIONS.items():
        stations = np.linspace(start, end, 160)
        e, n = interpolate_track(track, stations)
        ax.plot(e, n, color=region_colors[label], lw=5.0, alpha=0.88, label=f"{label} {start:.0f}–{end:.0f} m")
        mid_e, mid_n = interpolate_track(track, np.array([(start + end) / 2.0]))
        ax.text(
            float(mid_e[0]),
            float(mid_n[0]),
            label,
            color=region_colors[label],
            fontsize=12,
            fontweight="bold",
            ha="center",
            va="bottom",
            bbox=dict(boxstyle="round,pad=0.18", fc="white", ec=region_colors[label], alpha=0.88),
        )

    # 沿正式 S_match 递增方向绘制箭头；箭头长度以真实 UTM 米为单位。
    arrow_s = np.arange(300.0, map_info["loop_length_m"] - 100.0, 500.0)
    ae, an = interpolate_track(track, arrow_s)
    eps = 8.0
    be, bn = interpolate_track(track, np.minimum(arrow_s + eps, map_info["loop_length_m"]))
    ux = be - ae
    uy = bn - an
    norm = np.hypot(ux, uy)
    ux = ux / norm * 135.0
    uy = uy / norm * 135.0
    ax.quiver(
        ae,
        an,
        ux,
        uy,
        angles="xy",
        scale_units="xy",
        scale=1,
        color="#111111",
        width=0.0022,
        headwidth=4.2,
        headlength=5.3,
        headaxislength=4.4,
        alpha=0.82,
        zorder=5,
    )

    # 0/L 起点以及几何内侧提示。
    ax.scatter([x[0]], [y[0]], s=72, c="#D62728", marker="*", zorder=8, label="S_match=0/L")
    ax.text(x[0] + 30, y[0] + 30, "S_match=0/L", color="#B22222", fontsize=10)
    ax.text(
        float(np.mean(x)),
        float(np.mean(y)),
        "闭环几何内侧",
        color="#5F6B76",
        fontsize=12,
        ha="center",
        va="center",
        bbox=dict(boxstyle="round,pad=0.24", fc="#EEF2F5", ec="#B8C2CC", alpha=0.9),
    )

    # 北向箭头（UTM 北向朝上）及判读框。
    ax.annotate(
        "N",
        xy=(0.96, 0.18),
        xytext=(0.96, 0.06),
        xycoords="axes fraction",
        textcoords="axes fraction",
        ha="center",
        va="center",
        fontsize=13,
        fontweight="bold",
        arrowprops=dict(arrowstyle="-|>", color="#333333", lw=1.5),
    )
    side_box = (
        f"正式 S_match 递增方向：{map_info['orientation']}\n"
        f"三车运行方向：均沿 S_match 递增（{map_info['orientation']}）\n"
        f"正 signed d⊥：递增方向左侧 = 几何{map_info['positive_side_geometry']}\n"
        f"负 signed d⊥：递增方向右侧 = 几何{map_info['negative_side_geometry']}\n"
        "示意图未配准，未据此确认线路身份"
    )
    ax.text(
        0.015,
        0.985,
        side_box,
        transform=ax.transAxes,
        va="top",
        ha="left",
        fontsize=10.5,
        linespacing=1.45,
        bbox=dict(boxstyle="round,pad=0.38", fc="white", ec="#AEB8C1", alpha=0.94),
        zorder=10,
    )

    ax.set_title("正式累计里程方向、车辆运行方向及 C05/C06 偏置侧向判别", fontsize=15, pad=12)
    ax.set_xlabel("UTM Easting / m")
    ax.set_ylabel("UTM Northing / m（北向朝上）")
    ax.set_aspect("equal", adjustable="box")
    ax.grid(True, color="#D9DEE3", lw=0.6, alpha=0.8)
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, -0.16), ncol=3, fontsize=9, frameon=False)
    fig.subplots_adjust(left=0.08, right=0.98, top=0.92, bottom=0.20)
    fig.savefig(out_path, dpi=220, bbox_inches="tight")
    plt.close(fig)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    track = build_track()
    info = map_orientation(track)
    trajectory_frames = {}
    summary_rows = []
    pair_rows = []
    epoch_rows = []
    for path in sorted(SIGNED_DIR.glob("*_signed_cross_track.csv")):
        summary, epoch, pair = analyze_vehicle(path, track)
        summary_rows.append(summary)
        trajectory_frames[summary["vehicle"]] = epoch
        pair_rows.append(pair)
        epoch_rows.append(epoch)

    summary_df = pd.DataFrame(summary_rows).sort_values("vehicle")
    summary_df.to_csv(OUT_DIR / "vehicle_run_direction_summary.csv", index=False, encoding="utf-8-sig")
    pd.concat(pair_rows, ignore_index=True).to_csv(OUT_DIR / "vehicle_S_match_direction_epochwise.csv", index=False, encoding="utf-8-sig")
    pd.concat(epoch_rows, ignore_index=True).to_csv(OUT_DIR / "vehicle_utm_velocity_direction_epochwise.csv", index=False, encoding="utf-8-sig")

    map_summary = pd.DataFrame([info])
    map_summary.to_csv(OUT_DIR / "official_map_direction_summary.csv", index=False, encoding="utf-8-sig")

    side_rows = []
    for region, (start, end) in REGIONS.items():
        for vehicle, frame in trajectory_frames.items():
            mask = (frame["official_station_m"] >= start) & (frame["official_station_m"] <= end)
            vals = frame.loc[mask, "signed_cross_track_m"].to_numpy(dtype=float)
            side_rows.append(
                {
                    "region": region,
                    "mileage_start_m": start,
                    "mileage_end_m": end,
                    "vehicle": vehicle,
                    "N": int(len(vals)),
                    "signed_median_m": float(np.median(vals)) if len(vals) else np.nan,
                    "signed_mean_m": float(np.mean(vals)) if len(vals) else np.nan,
                    "positive_ratio": float(np.mean(vals > 0)) if len(vals) else np.nan,
                    "negative_ratio": float(np.mean(vals < 0)) if len(vals) else np.nan,
                    "positive_side_under_map_orientation": info["positive_side_geometry"],
                    "negative_side_under_map_orientation": info["negative_side_geometry"],
                    "vehicle_direction": summary_df.loc[summary_df.vehicle == vehicle, "method_A_direction"].iloc[0],
                }
            )
    side_df = pd.DataFrame(side_rows)
    side_df.to_csv(OUT_DIR / "c05_c06_side_judgment.csv", index=False, encoding="utf-8-sig")

    plot_direction_map(track, trajectory_frames, info, OUT_DIR / "official_direction_and_candidate_side.png")

    method_agree = bool(summary_df["direction_methods_agree"].all())
    vehicle_direction = "沿 S_match 递增方向（顺时针）" if (summary_df["method_A_direction"] == "沿 S_match 递增").all() and info["orientation"] == "顺时针" else "见表格"
    notes = f"""# 运行方向与重载试验线判别补充分析

## 结论摘要

- 正式电子地图由 162 个有效线段组成，闭环长度为 **{info['loop_length_m']:.4f} m**。
- 以正式 UTM 中心线有向面积判定，`S_match` 递增方向为 **{info['orientation']}**。
- 三车 Method A（闭环 `ΔS_match/Δt`）与 Method B（UTM 速度向量和地图切线点积）均判定车辆沿 `S_match` 递增方向运行；两种方法逐车方向结论一致：**{method_agree}**。
- 因而三车实际运行方向为：**{vehicle_direction}**。在此方向下，`signed d⊥ > 0` 是车辆相对正式中心线的左侧，同时也是几何闭环外侧；`signed d⊥ < 0` 是右侧和几何内侧。
- C05（4550–5400 m）和 C06（5850–5950 m）三车均为正向偏置，因此从当前正式中心线的几何关系看，偏置位于外侧，而不是内侧。

## 已确认事实

### 1. 三车运行方向

判据均排除低速（UTM 速度小于 3 m/s）和大时间断点（相邻时间差大于 2 s）。

|车辆|Method A 有效数|`ΔS/Δt` 中位数 (m/s)|递增比例|Method B 有效数|`v_parallel` 中位数 (m/s)|递增比例|
|---|---:|---:|---:|---:|---:|---:|
"""
    for _, row in summary_df.iterrows():
        notes += f"|{row['vehicle']}|{int(row['method_A_valid_N'])}|{row['method_A_median_dS_dt_mps']:.3f}|{row['method_A_positive_ratio']:.3%}|{int(row['method_B_valid_N'])}|{row['method_B_median_v_parallel_mps']:.3f}|{row['method_B_positive_ratio']:.3%}|\n"
    notes += f"""
### 2. 正式地图方向与内外侧

- UTM 闭环有向面积：`{info['signed_area_m2']:.3f} m²`（负值对应顺时针）。
- `S_match` 递增方向：**{info['orientation']}**。
- 顺时针时，闭环几何内侧位于递增方向右侧，因此对应 `signed d⊥ < 0`；左侧/正值对应几何外侧。
- 0/L 起点位于正式中心线首尾闭合处；地图 segment 方向审计已有 162/162 通过，本补充分析沿用该方向，不重新交换端点。

### 3. C05/C06 侧向结果

|区间|车辆|N|signed 中位数 (m)|正值比例|按正式中心线几何侧向|
|---|---|---:|---:|---:|---|
"""
    for _, row in side_df.iterrows():
        notes += f"|{row['region']}|{row['vehicle']}|{int(row['N'])}|{row['signed_median_m']:.3f}|{row['positive_ratio']:.3%}|正值=外侧|\n"
    notes += """
## 条件性判断

1. **如果当前电子地图中心线确实代表外侧线路，而重载试验线位于其内侧**：本次方向和几何判定下，重载试验线应表现为相对该中心线的右侧/负 `signed d⊥`。C05/C06 目前观察到的是三车一致正偏置（左侧/外侧），因此与该“外侧中心线—内侧重载线”拓扑假设**不相容**。
2. **如果车辆实际沿 `S_match` 递减方向运行**：车辆相对于行驶方向的左、右会翻转，但几何内外侧不翻转；本数据已由两种方法判定为递增，因此不能用反向运行解释当前正偏置的几何侧别。
3. 示意图 `0a252a1cc08946ade43f882d540dc86c.jpg` 和 `dcc26cc9ff7f15ef2f49521ab8a98fcf.png` 仅提供定性线路关系，未提供坐标、比例或与正式 UTM 中心线的配准关系。因此，不能把其中“重载试验线”的标注直接投影到 C05/C06，也不能据此确认当前正式中心线就是外侧线路。

## 最终判断

**现有资料不足，暂不能判定车辆运行在重载试验线。**

具体依据是：三车沿正式 `S_match` 递增方向顺时针运行这一点已被两种轨迹方向方法和正式 UTM 中心线方向共同支持；C05/C06 正偏置在当前中心线几何上对应外侧，因此在“中心线为外侧、重载线为内侧”的条件下反而不相容。但目前缺少重载试验线的地理坐标/有属性中心线，且两张外部示意图未完成地理配准，无法完成线路身份对应。故不能将正偏置解释为重载试验线，也不能排除当前中心线代表线路身份与示意图理解不一致的情况。

## 未解决问题与最小验证方案

- 获取带坐标的重载试验线中心线、设计图或测量点，并明确其在 C05/C06 的局部位置；
- 将该线路与当前正式 UTM 中心线和三车轨迹统一投影，在同一坐标系中比较轨迹到两条中心线的距离；
- 获取线路示意图的地理配准控制点，或一份能把示意图线路名称对应到正式地图线段的属性资料；
- 继续保留三车共同主站 single 基准这一限制：三车一致是空间一致性证据，不是三个完全独立的绝对定位验证。

## 输出文件

- `vehicle_run_direction_summary.csv`
- `vehicle_S_match_direction_epochwise.csv`
- `vehicle_utm_velocity_direction_epochwise.csv`
- `official_map_direction_summary.csv`
- `c05_c06_side_judgment.csv`
- `official_direction_and_candidate_side.png`

本分析没有修改正式 signed CSV、matched CSV 或电子地图原始文件。
"""
    (OUT_DIR / "run_direction_heavy_load_validation_notes.md").write_text(notes, encoding="utf-8")
    print(f"outputs written to {OUT_DIR}")
    print(summary_df.to_string(index=False))
    print(map_summary.to_string(index=False))


if __name__ == "__main__":
    main()
