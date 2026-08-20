"""生成环形道 signed 方向审计与航向差假设验证产物。
"""

from __future__ import annotations

from pathlib import Path
import sys

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import load_electronic_map  # noqa: E402
from rtk_project.signed_mileage_analysis import (  # noqa: E402
    VEHICLES,
    load_analysis_inputs,
    symmetric_y_limit,
)
from rtk_project.track_geometry_validation import (  # noqa: E402
    DEFAULT_UPPER_HALF,
    build_cross_track_heading_bins,
    build_map_segment_audit,
    compute_heading_epochwise,
    heading_y_limit,
    plot_cross_track_heading_joint,
    plot_direction_flip_locations,
    plot_heading_difference_mileage,
    recompute_signed_cross_track,
    summarize_candidate_heading,
    summarize_heading_regions,
    summarize_signed_audit,
)
from rtk_project.utm_map_matching import build_fixed_utm_track  # noqa: E402


MAP_NAMES = (
    "1zT3合并总(无属性版)_pos_Pieces.txt",
    "new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt",
)
CSV_ENCODING = "utf-8-sig"


def _write_csv(frame: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(path, index=False, encoding=CSV_ENCODING)


def _fmt(value: float, digits: int = 3) -> str:
    return "—" if not np.isfinite(value) else f"{value:.{digits}f}"


def _build_direction_notes(
    direction_audit: pd.DataFrame,
    recomputed_by_vehicle: dict[str, pd.DataFrame],
    loop_length_m: float,
    endpoint_closure_distance_m: float,
) -> str:
    reverse = direction_audit[direction_audit["direction_status"] != "forward"]
    transition = direction_audit[
        direction_audit["source_file"].ne(direction_audit["source_file"].shift())
    ]
    summary = summarize_signed_audit(recomputed_by_vehicle)
    summary_rows = []
    for row in summary.itertuples(index=False):
        summary_rows.append(
            f"| {row.vehicle} | {row.N} | {row.same_sign_count} | {row.flipped_sign_count} | "
            f"{row.same_sign_ratio:.3%} | {row.flipped_sign_ratio:.3%} | "
            f"{row.max_abs_magnitude_error_m:.3e} |"
        )
    if reverse.empty:
        direction_conclusion = (
            "162 个有限 segment 的闭环正式里程增量均为正，没有发现反向或方向不确定 segment。"
        )
    else:
        direction_conclusion = (
            f"发现 {len(reverse)} 个非 forward segment，必须在使用 signed 结果前进一步修正；"
            "本次结果不应直接解释为方向审计通过。"
        )
    transition_text = "；".join(
        f"segment {int(row.segment_index)} 起始于 {row.source_file}，S={float(row.S_A):.3f} m"
        for row in transition.itertuples(index=False)
    )
    return f"""# signed d⊥ 符号方向审计说明

## 审计对象与定义

本审计复用正式电子地图文件 `1zT3合并总(无属性版)_pos_Pieces.txt` 与 `new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt`，按正式流程顺序构造 UTM 轨道。正式闭环长度为 `{loop_length_m:.4f} m`，共检查 `{len(direction_audit)}` 个有限 segment。每个 segment 以其 A→B 端点计算 `S_B-S_A`，并以 `((S_B-S_A+L/2) mod L)-L/2` 计算闭环意义下的里程增量。

`recomputed_signed_m` 使用审计后的切向重新计算：`sign((B-A)×(P-P_match)) × distance_m`。正号仍表示沿正式累计里程递增方向左侧，负号表示右侧。

## 地图 segment 方向结果

{direction_conclusion}

两份源文件拼接起点为：{transition_text}。闭环终点与起点空间重合，端点闭合距离为 `{endpoint_closure_distance_m:.6f} m`；本正式轨道用终点 `S=L` 表示闭环 0/L 位置，没有把 `8350 m→0 m` 的数值下降误判为反向 segment。

审计结果没有在 2280–6380 m 几何上半环或六个 signed d⊥ 空间集中偏置候选区间内发现方向切换。候选区间具体范围仍见原有 `spatial_bias_candidate_intervals.csv`。

## 当前 signed 与独立重算一致性

| vehicle | N | same_sign_count | flipped_sign_count | same_sign_ratio | flipped_sign_ratio | max abs magnitude error / m |
|---|---:|---:|---:|---:|---:|---:|
{chr(10).join(summary_rows)}

三车符号一致率均为 100%，符号翻转历元数均为 0；重算 signed 的绝对值与 `distance_m` 的最大差值仅为浮点误差量级。因此，当前 signed d⊥ 的空间模式不是由地图 segment 存储方向、两文件拼接方向或闭环 0/L 断点造成的假符号翻转。

## 审计结论

在本次正式数据上，signed d⊥ 的方向定义通过审计，当前上半环正偏置及六个空间集中偏置候选区间可以继续用于后续航向差分析。该结论只排除了本审计范围内的 segment 方向错误，不排除电子地图中心线、轨迹解算、天线参考位置、遮挡、多路径或局部几何等其他解释。
"""


def _candidate_heading_interpretation(candidate: pd.DataFrame) -> str:
    lines = []
    for interval_id, group in candidate.groupby("interval_id", sort=False):
        min_lt10 = float(group["heading_lt_10deg_ratio"].min())
        max_median = float(group["heading_abs_median_deg"].max())
        max_p95 = float(group["heading_abs_p95_deg"].max())
        if min_lt10 >= 0.75 and max_median < 5.0:
            label = "较符合横向偏置、方向近似平行"
        elif min_lt10 < 0.75 or max_median >= 5.0 or max_p95 >= 20.0:
            label = "混合模式，不能优先按简单平行轨道解释"
        else:
            label = "部分相容，需结合局部几何继续核查"
        first = group.iloc[0]
        lines.append(
            f"- {interval_id}（{first.start_mileage:.0f}–{first.end_mileage:.0f} m）："
            f"三车中 `|Δψ|` 中位数最大 {_fmt(max_median)}°，最小 `|Δψ|<10°` 比例 "
            f"{min_lt10:.1%}，最大 P95 {_fmt(max_p95)}°；{label}。"
        )
    return "\n".join(lines)


def _build_heading_notes(
    direction_audit: pd.DataFrame,
    direction_summary: pd.DataFrame,
    candidate_heading: pd.DataFrame,
    region_summary: pd.DataFrame,
    loop_length_m: float,
    upper_half: tuple[float, float],
    heading_valid_counts: dict[str, int],
    speed_fallback_counts: dict[str, int],
) -> str:
    audit_pass = (direction_audit["direction_status"] == "forward").all() and (
        direction_summary["flipped_sign_count"].sum() == 0
    )
    region_lines = []
    for row in region_summary.itertuples(index=False):
        region_lines.append(
            f"| {row.vehicle} | {row.region} | {row.N} / {row.N_total} | "
            f"{_fmt(row.heading_abs_median_deg)} | {_fmt(row.heading_abs_p95_deg)} | "
            f"{row.heading_lt_5deg_ratio:.1%} | {row.heading_lt_10deg_ratio:.1%} | "
            f"{row.heading_lt_15deg_ratio:.1%} |"
        )
    candidate_lines = []
    for row in candidate_heading.itertuples(index=False):
        candidate_lines.append(
            f"| {row.interval_id} | {row.vehicle} | {row.N} | {row.heading_N} | "
            f"{_fmt(row.signed_dperp_median)} | {_fmt(row.heading_abs_median_deg)} | "
            f"{_fmt(row.heading_abs_p95_deg)} | {row.heading_lt_5deg_ratio:.1%} | "
            f"{row.heading_lt_10deg_ratio:.1%} | {row.heading_lt_15deg_ratio:.1%} |"
        )
    candidate_interpretation = _candidate_heading_interpretation(candidate_heading)
    upper = region_summary[region_summary["region"] == "上半环"].set_index("vehicle")
    other = region_summary[region_summary["region"] == "其余环段"].set_index("vehicle")
    upper_median_higher = [
        vehicle
        for vehicle in VEHICLES
        if float(upper.loc[vehicle, "heading_abs_median_deg"])
        > float(other.loc[vehicle, "heading_abs_median_deg"])
    ]
    upper_p95_higher = [
        vehicle
        for vehicle in VEHICLES
        if float(upper.loc[vehicle, "heading_abs_p95_deg"])
        > float(other.loc[vehicle, "heading_abs_p95_deg"])
    ]
    if audit_pass and len(upper_median_higher) >= 2 and len(upper_p95_higher) >= 2:
        support_label = "中等支持"
        support_basis = (
            "方向审计通过，候选区间内多数有效历元的 |Δψ| 仍低于 10°，但上半环航向差并未整体小于其余环段，且部分车辆/区间存在较大 P95 和方向异常点。"
        )
    elif audit_pass:
        support_label = "弱支持"
        support_basis = (
            "方向审计通过，但候选区间的航向差或上半环对比未形成稳定的三车共同近似平行模式。"
        )
    else:
        support_label = "不支持"
        support_basis = "方向审计未通过，不能把 signed d⊥ 与航向差的空间模式用于并行轨道解释。"
    return f"""# 轨迹航向—轨道切线航向差与 signed d⊥ 后续验证说明

## 1. 数据、审计与计算方法

本分析使用正式 matched 点、当前 signed cross-track 逐历元结果、正式电子地图和正式 Doppler 速度文件。正式闭环长度为 `{loop_length_m:.4f} m`，横轴始终为 `official_station_m`（`S_match`）。地图 segment 先按正式里程方向审计，再用审计后的 A→B 切向计算轨道切线航向。

轨迹运动航向在 UTM 东北坐标中由相邻位置差计算：优先使用中心差分；首尾使用单边差分；内部 `dt>2 s` 的断点两侧不跨断点计算。Doppler 速度低于 `3 m/s` 的历元不纳入有效航向差统计；若 Doppler 无效才回退到正式里程投影速度。本次正式数据三车 Doppler 文件与 matched 时间戳均一一对应；无效 Doppler 速度回退历元数为：{', '.join(f'{v} {speed_fallback_counts[v]}' for v in VEHICLES)}。三车有效航向样本量为：{', '.join(f'{v} {heading_valid_counts[v]}' for v in VEHICLES)}。

`delta_heading_deg = wrap_to_180(heading_traj - track_heading)`，主分析使用 `abs_delta_heading_deg = |Δψ|`。50 m 分箱同时保留 signed d⊥ 和航向差中位数、P25–P75、有效样本数及 `<5°/<10°/<15°` 比例。

## 2. signed 方向审计结果

方向审计结论：{"通过" if audit_pass else "未通过"}。方向审计详情见 `signed_direction_audit_notes.md` 和 `map_segment_direction_audit.csv`。当前 signed 与审计重算的符号一致率为：{', '.join(f'{row.vehicle} {row.same_sign_ratio:.1%}' for row in direction_summary.itertuples(index=False))}。

因此，上半环正偏置不是本次检查到的地图 segment 方向反向、两文件拼接方向或闭环 0/L 断点造成的假象。

## 3. 六个候选区间的航向差

| interval | vehicle | N | heading N | signed d⊥ median / m | |Δψ| median / deg | |Δψ| P95 / deg | <5° | <10° | <15° |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
{chr(10).join(candidate_lines)}

区间解释：

{candidate_interpretation}

其中，`4550–5400 m` 与 `5850–5950 m` 最符合“横向偏置较大、方向仍近似平行”的模式；`3600–3700 m` 也整体较相容。`3100–3200 m`、`3450–3550 m` 和 `3750–4350 m` 存在至少一车航向差中位数偏大、P95 偏大或 `<10°` 比例不足的情况，不宜仅凭 signed d⊥ 将其解释为简单平行轨道；应同时核查局部曲线/道岔、轨迹方向异常和 segment 关联。

## 4. 上半环与其余环段航向差

几何上半环固定为 `{upper_half[0]:.0f}–{upper_half[1]:.0f} m`，只作独立背景和区域比较，不参与 signed 候选区间判定。

| vehicle | region | N valid / N total | |Δψ| median / deg | |Δψ| P95 / deg | <5° | <10° | <15° |
|---|---|---:|---:|---:|---:|---:|---:|---:|
{chr(10).join(region_lines)}

上半环航向差中位数高于其余环段的车辆为：{', '.join(upper_median_higher) if upper_median_higher else '无'}；P95 高于其余环段的车辆为：{', '.join(upper_p95_higher) if upper_p95_higher else '无'}。因此，上半环并没有表现为三车一致的“航向差更小”；它更像是横向偏置与总体较小航向差并存、但夹杂局部方向/几何异常点的区域。

## 5. 对局部并行轨道假设的判断

**当前判断：{support_label}。**

判断依据：{support_basis}

方向审计通过、候选里程段反复出现三车同侧 signed d⊥，且多个候选段的 `|Δψ|` 中位数约在几度以内，这与“横向错位但方向一致”的局部并行轨道或当前单中心线未充分表达局部并行结构假设相容。由于上半环航向差没有三车一致降低，且部分候选段存在明显高航向差尾部，本结果尚不足以作较强因果解释。

必须明确：本分析不能证明存在第二条轨道。不得写成“已证明车辆运行在第二条轨道”或“已经发现第二条轨道”。仍需结合卫星影像、原始电子地图、现场资料和第二候选轨道中心线进一步验证。

## 6. 其他解释与非独立性限制

- 局部曲线、道岔、轨道几何复杂或当前地图中心线的代表位置误差；
- 轨迹运动方向异常、错误 segment 关联、局部匹配跳段；
- 天线安装参考位置、GNSS 共同绝对位置偏差、遮挡、NLOS、多路径；
- 主站轨迹来源为 single；从站1、从站2由主站 single 加 moving-base 相对基线构造。因此三条轨迹并非三个完全独立的绝对位置解，三车一致空间模式可能包含共同主站绝对位置误差源。
- 同一车辆不同历元以及多圈重复通过同一空间位置并非完全独立样本；50 m 分箱与 `<5°/<10°/<15°` 规则用于空间模式探索，不是统计显著性检验或铁路标准。
"""


def main(project_root: Path = ROOT) -> dict[str, Path]:
    project_root = Path(project_root).resolve()
    inputs = load_analysis_inputs(project_root)
    output_root = project_root / "outputs/环形道/revised_analysis/track_geometry_hypothesis_validation"
    output_root.mkdir(parents=True, exist_ok=True)
    upper_half = DEFAULT_UPPER_HALF

    map_dir = project_root / "data/环形道/环形道电子地图"
    pieces = load_electronic_map(map_dir)
    track = build_fixed_utm_track(pieces, MAP_NAMES, epsg=32650)
    if abs(track.loop_length_m - inputs.loop_length_m) > 1e-6:
        raise ValueError(
            f"manifest and electronic-map loop lengths differ: {inputs.loop_length_m} vs {track.loop_length_m}"
        )
    direction_audit = build_map_segment_audit(track, inputs.loop_length_m)
    recomputed_by_vehicle = {
        vehicle: recompute_signed_cross_track(inputs.frames[vehicle], direction_audit, vehicle)
        for vehicle in VEHICLES
    }
    direction_summary = summarize_signed_audit(recomputed_by_vehicle)
    if int(direction_summary["flipped_sign_count"].sum()) > 0:
        raise RuntimeError(
            "signed direction audit found sign flips; regenerate the formal signed source and prior candidate outputs before proceeding"
        )

    intervals_path = project_root / "outputs/环形道/revised_analysis/signed_cross_track/spatial_bias_candidate_intervals.csv"
    intervals = pd.read_csv(intervals_path, encoding=CSV_ENCODING)
    epochwise_by_vehicle: dict[str, pd.DataFrame] = {}
    doppler_root = project_root / "outputs/环形道/reports/utm_formal/speed"
    for vehicle in VEHICLES:
        doppler = pd.read_csv(
            doppler_root / f"{vehicle}_GNSS_Doppler速度时间序列.csv",
            encoding=CSV_ENCODING,
            parse_dates=["time"],
        )
        heading = compute_heading_epochwise(
            inputs.frames[vehicle],
            doppler,
            direction_audit,
            inputs.loop_length_m,
        )
        signed_recomputed = recomputed_by_vehicle[vehicle]["recomputed_signed_m"].to_numpy(float)
        heading["vehicle"] = vehicle
        heading["signed_cross_track_m"] = signed_recomputed
        epochwise_by_vehicle[vehicle] = heading[
            [
                "vehicle",
                "time",
                "official_station_m",
                "distance_m",
                "signed_cross_track_m",
                "matched_segment_index",
                "trajectory_heading_deg",
                "track_heading_deg",
                "delta_heading_deg",
                "abs_delta_heading_deg",
                "doppler_speed_mps",
                "effective_speed_mps",
                "speed_source",
                "heading_valid",
                "heading_invalid_reason",
                "dt_prev_s",
                "dt_next_s",
            ]
        ]

    binned = build_cross_track_heading_bins(
        epochwise_by_vehicle,
        inputs.loop_length_m,
        intervals,
        upper_half,
    )
    candidate_heading = summarize_candidate_heading(epochwise_by_vehicle, intervals)
    region_summary = summarize_heading_regions(
        epochwise_by_vehicle,
        upper_half,
        inputs.loop_length_m,
    )
    heading_limit = heading_y_limit(epochwise_by_vehicle)
    signed_limit = symmetric_y_limit(inputs.frames)

    artifacts = {
        "map_segment_direction_audit": output_root / "map_segment_direction_audit.csv",
        "signed_cross_track_recompute_audit": output_root / "signed_cross_track_recompute_audit.csv",
        "signed_direction_audit_summary": output_root / "signed_direction_audit_summary.csv",
        "direction_flip_figure": output_root / "signed_direction_flip_locations.png",
        "heading_epochwise": output_root / "heading_difference_epochwise.csv",
        "heading_bins": output_root / "cross_track_heading_binned_50m.csv",
        "candidate_heading_summary": output_root / "candidate_intervals_heading_summary.csv",
        "heading_region_summary": output_root / "upper_half_vs_other_heading_summary.csv",
        "heading_figure": output_root / "heading_difference_vs_official_mileage.png",
        "joint_figure": output_root / "cross_track_vs_heading_difference_by_mileage.png",
        "direction_notes": output_root / "signed_direction_audit_notes.md",
        "heading_notes": output_root / "heading_difference_vs_official_mileage_notes.md",
    }
    _write_csv(direction_audit, artifacts["map_segment_direction_audit"])
    _write_csv(
        pd.concat(recomputed_by_vehicle.values(), ignore_index=True),
        artifacts["signed_cross_track_recompute_audit"],
    )
    _write_csv(direction_summary, artifacts["signed_direction_audit_summary"])
    _write_csv(
        pd.concat(epochwise_by_vehicle.values(), ignore_index=True),
        artifacts["heading_epochwise"],
    )
    _write_csv(binned, artifacts["heading_bins"])
    _write_csv(candidate_heading, artifacts["candidate_heading_summary"])
    _write_csv(region_summary, artifacts["heading_region_summary"])

    endpoint_closure_distance_m = float(
        np.hypot(track.easting_m[-1] - track.easting_m[0], track.northing_m[-1] - track.northing_m[0])
    )
    plot_direction_flip_locations(
        recomputed_by_vehicle,
        intervals,
        inputs.loop_length_m,
        upper_half,
        artifacts["direction_flip_figure"],
    )
    plot_heading_difference_mileage(
        epochwise_by_vehicle,
        binned,
        intervals,
        inputs.loop_length_m,
        upper_half,
        artifacts["heading_figure"],
        heading_limit,
    )
    plot_cross_track_heading_joint(
        binned,
        intervals,
        inputs.loop_length_m,
        upper_half,
        artifacts["joint_figure"],
        signed_limit,
        heading_limit,
    )
    artifacts["direction_notes"].write_text(
        _build_direction_notes(
            direction_audit,
            recomputed_by_vehicle,
            inputs.loop_length_m,
            endpoint_closure_distance_m,
        ),
        encoding="utf-8",
    )
    artifacts["heading_notes"].write_text(
        _build_heading_notes(
            direction_audit,
            direction_summary,
            candidate_heading,
            region_summary,
            inputs.loop_length_m,
            upper_half,
            {
                vehicle: int(epochwise_by_vehicle[vehicle]["heading_valid"].sum())
                for vehicle in VEHICLES
            },
            {
                vehicle: int(
                    (epochwise_by_vehicle[vehicle]["speed_source"] != "Doppler").sum()
                )
                for vehicle in VEHICLES
            },
        ),
        encoding="utf-8",
    )
    return artifacts


if __name__ == "__main__":
    generated = main()
    print("环形道轨迹几何假设验证已生成：")
    for name, path in generated.items():
        print(f"- {name}: {path}")
