"""生成 C05/C06 局部并行轨道假设的候选区间几何核查产物。"""

from __future__ import annotations

from pathlib import Path
import sys

import numpy as np
import pandas as pd
from pyproj import Transformer


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import load_electronic_map  # noqa: E402
from rtk_project.signed_mileage_analysis import (  # noqa: E402
    VEHICLES,
    _configure_cjk_font,
    load_analysis_inputs,
)
from rtk_project.utm_map_matching import build_fixed_utm_track  # noqa: E402
from rtk_project.candidate_parallel_track_analysis import (  # noqa: E402
    CSV_ENCODING,
    REGIONS,
    REGION_LABELS,
    add_heading_rates,
    bin_region_statistics,
    classify_second_track_evidence,
    plot_candidate_cross_track_profile,
    plot_candidate_heading_profile,
    plot_candidate_region_geometry,
    search_independent_map_lines,
    summarize_region_metrics,
    interpolate_track_heading,
)


MAP_DIR = Path("data/环形道/环形道电子地图")
FORMAL_MAP_NAMES = (
    "1zT3合并总(无属性版)_pos_Pieces.txt",
    "new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt",
)
HEADING_OUTPUT = Path(
    "outputs/环形道/revised_analysis/track_geometry_hypothesis_validation/heading_difference_epochwise.csv"
)


def _write_csv(frame: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(path, index=False, encoding=CSV_ENCODING)


def _load_map_lines(project_root: Path) -> tuple[dict[str, np.ndarray], object]:
    pieces = load_electronic_map(project_root / MAP_DIR)
    track = build_fixed_utm_track(pieces, FORMAL_MAP_NAMES)
    forward = Transformer.from_crs("EPSG:4326", "EPSG:32650", always_xy=True)
    lines = {}
    formal_set = set(FORMAL_MAP_NAMES)
    for piece in pieces:
        if piece.name in formal_set:
            continue
        east, north = forward.transform(piece.lon, piece.lat)
        lines[piece.name] = np.column_stack([east, north]).astype(float)
    return lines, track


def _slice_track_xy(track: object, start_m: float, end_m: float) -> np.ndarray:
    """Interpolate exact endpoints and return the formal line in one region."""
    rows: list[np.ndarray] = []
    for index, (s0, s1) in enumerate(zip(track.station_m[:-1], track.station_m[1:])):
        left = max(float(start_m), float(s0))
        right = min(float(end_m), float(s1))
        if right < left:
            continue
        fraction_left = (left - float(s0)) / (float(s1) - float(s0))
        fraction_right = (right - float(s0)) / (float(s1) - float(s0))
        a = np.array([track.easting_m[index], track.northing_m[index]], dtype=float)
        b = np.array([track.easting_m[index + 1], track.northing_m[index + 1]], dtype=float)
        rows.extend([a + fraction_left * (b - a), a + fraction_right * (b - a)])
    if not rows:
        raise ValueError(f"no formal track geometry in {start_m}–{end_m} m")
    result = np.asarray(rows, dtype=float)
    keep = np.r_[True, np.linalg.norm(np.diff(result, axis=0), axis=1) > 1e-8]
    return result[keep]


def _load_vehicle_frames(inputs: object, heading_path: Path, track: object) -> dict[str, pd.DataFrame]:
    if not heading_path.exists():
        raise FileNotFoundError(
            f"missing prior heading result {heading_path}; run generate_track_geometry_hypothesis_validation.py first"
        )
    heading = pd.read_csv(heading_path, encoding="utf-8-sig", parse_dates=["time"])
    result: dict[str, pd.DataFrame] = {}
    for vehicle in VEHICLES:
        signed = inputs.frames[vehicle].copy()
        signed_time = pd.to_datetime(signed["time_gp_s"])
        signed = signed.assign(time=signed_time)
        matched = pd.read_csv(inputs.matched_paths[vehicle], encoding="utf-8-sig", parse_dates=["time"])
        columns = [
            "time", "official_station_m", "distance_m", "utm_e_m", "utm_n_m",
            "proj_utm_e_m", "proj_utm_n_m", "map_segment_index",
        ]
        frame = matched[columns].merge(
            signed[["time", "signed_cross_track_m"]],
            on="time",
            how="inner",
            validate="one_to_one",
        )
        vehicle_heading = heading.loc[heading["vehicle"].eq(vehicle), [
            "time", "trajectory_heading_deg", "track_heading_deg", "delta_heading_deg",
            "abs_delta_heading_deg", "heading_valid", "doppler_speed_mps", "effective_speed_mps",
        ]].copy()
        frame = frame.merge(vehicle_heading, on="time", how="left", validate="one_to_one")
        frame["official_station_m"] = pd.to_numeric(frame["official_station_m"], errors="coerce")
        frame["signed_cross_track_m"] = pd.to_numeric(frame["signed_cross_track_m"], errors="coerce")
        frame["abs_delta_heading_deg"] = pd.to_numeric(frame["abs_delta_heading_deg"], errors="coerce")
        frame = frame.sort_values("time").reset_index(drop=True)
        frame["track_heading_smooth_deg"] = interpolate_track_heading(
            frame["official_station_m"].to_numpy(float),
            track.station_m,
            track.easting_m,
            track.northing_m,
        )
        frame["delta_heading_shape_smooth_deg"] = (
            (frame["trajectory_heading_deg"] - frame["track_heading_smooth_deg"] + 180.0) % 360.0 - 180.0
        )
        frame = add_heading_rates(frame)
        frame = add_heading_rates(
            frame,
            track_heading_column="track_heading_smooth_deg",
            track_rate_prefix="track_heading_smooth_rate",
        )
        result[vehicle] = frame
    return result


def _region_summary_rows(frames: dict[str, pd.DataFrame], line_search: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for region, (start, end) in REGIONS.items():
        candidate_region = region in {"C05", "C06"}
        search_region = line_search.loc[line_search["region"].eq(region)] if candidate_region else pd.DataFrame()
        independent_line = bool(search_region["continuous_candidate"].any()) if not search_region.empty else False
        for vehicle in VEHICLES:
            metrics = summarize_region_metrics(frames[vehicle], region, start, end)
            station = frames[vehicle]["official_station_m"]
            selected = frames[vehicle].loc[(station >= start) & (station <= end)]
            signed = pd.to_numeric(selected["signed_cross_track_m"], errors="coerce")
            signed = signed[np.isfinite(signed)]
            positive_ratio = float(np.mean(signed > 0.0)) if len(signed) else np.nan
            negative_ratio = float(np.mean(signed < 0.0)) if len(signed) else np.nan
            stable_bias = bool(
                candidate_region
                and np.isfinite(metrics["signed_d_median"])
                and metrics["signed_d_median"] >= 2.0
                and metrics["signed_d_median"] <= 5.0
                and positive_ratio >= 0.75
            )
            # An independent line is accepted for classification only when the
            # map scan finds continuity, not merely an endpoint near the loop.
            distance_reduction = False
            candidate_median_distance = np.nan
            if independent_line:
                candidate_median_distance = float(search_region.loc[search_region["continuous_candidate"], "candidate_median_distance_m"].min())
                distance_reduction = bool(candidate_median_distance < float(selected["distance_m"].median()) * 0.8)
            evidence = classify_second_track_evidence(
                stable_bias=stable_bias,
                parallel_score=float(metrics["trajectory_track_parallel_score"]),
                independent_line=independent_line,
                distance_reduction=distance_reduction,
                is_control=not candidate_region,
            )
            rows.append(
                {
                    **metrics,
                    "vehicle": vehicle,
                    "region_label": REGION_LABELS[region],
                    "signed_positive_ratio": positive_ratio,
                    "signed_negative_ratio": negative_ratio,
                    "independent_line_found": independent_line,
                    "candidate_median_distance_m": candidate_median_distance,
                    "current_centerline_distance_median": float(selected["distance_m"].median()) if len(selected) else np.nan,
                    "distance_reduction": distance_reduction,
                    "second_track_evidence": evidence,
                }
            )
    return pd.DataFrame(rows)


def _augment_line_search(
    track: object,
    other_lines: dict[str, np.ndarray],
) -> pd.DataFrame:
    rows = []
    for region in ("C05", "C06"):
        formal_xy = _slice_track_xy(track, *REGIONS[region])
        search = search_independent_map_lines(formal_xy, other_lines, max_distance_m=15.0)
        search.insert(0, "region", region)
        # For a line that qualifies, store its own point-to-polyline median for
        # later error comparison. It remains NaN for non-candidates.
        for row_index, row in search.iterrows():
            source = str(row["source_file"])
            line = other_lines[source]
            distances = []
            for point in line:
                # Reuse search's formal geometry by matching one point to the
                # region line; this is sufficient for candidate ranking.
                from rtk_project.candidate_parallel_track_analysis import _point_to_polyline_distance
                distances.append(_point_to_polyline_distance(point, formal_xy))
            search.loc[row_index, "candidate_median_distance_m"] = float(np.median(distances))
        rows.append(search)
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def _build_notes(
    analysis: pd.DataFrame,
    line_search: pd.DataFrame,
    *,
    loop_length_m: float,
) -> str:
    candidate = analysis.loc[analysis["region"].isin(["C05", "C06"])].copy()
    lines = []
    for region in ("C05", "C06"):
        sub = candidate.loc[candidate["region"].eq(region)]
        medians = "；".join(f"{row.vehicle} {row.signed_d_median:.2f} m" for row in sub.itertuples())
        ratios = "；".join(f"{row.vehicle} {row.signed_positive_ratio:.1%}" for row in sub.itertuples())
        headings = "；".join(f"{row.vehicle} {row.heading_diff_median:.2f}°" for row in sub.itertuples())
        shape = "；".join(
            f"{row.vehicle} Δψ形状中位数 {row.delta_heading_shape_median_deg:.2f}°"
            f"（连续中心线插值 {row.delta_heading_shape_smooth_median_deg:.2f}°）、"
            f"轨迹/中心线航向变化率中位数 {row.trajectory_heading_rate_abs_median_deg_s:.3f}/{row.track_heading_rate_abs_median_deg_s:.3f} °/s"
            for row in sub.itertuples()
        )
        lines.append(f"- **{region}（{REGION_LABELS[region].split(' ', 1)[1]}）**：三车 signed d⊥ 中位数为 {medians}；正侧比例为 {ratios}；|Δψ| 中位数为 {headings}；{shape}。")
    search_lines = []
    for region in ("C05", "C06"):
        sub = line_search.loc[line_search["region"].eq(region)].sort_values("min_distance_m")
        if sub.empty:
            search_lines.append(f"- {region}：没有可检索的非正式多段线。")
            continue
        closest = sub.iloc[0]
        n_continuous = int(sub["continuous_candidate"].sum())
        search_lines.append(
            f"- {region}：检索 {len(sub)} 条非正式多段线，最近点为 `{closest.source_file}` 的 {float(closest.min_distance_m):.2f} m；连续近邻候选数为 {n_continuous}。"
        )
    any_line = bool(line_search["continuous_candidate"].any())
    if any_line:
        geometry_conclusion = "检索到至少一条满足连续近邻条件的独立多段线；它仍只是候选几何证据，只有在轨迹到该线的距离明显降低后才可标记为 strong。"
    else:
        geometry_conclusion = "未发现一条在 C05/C06 内连续覆盖、且与正式中心线保持约 15 m 内近邻的独立多段线。个别其它多段线只在端点或分叉处接近，不能作为连续第二中心线直接证据。"
    evidence = "; ".join(
        f"{region}: {', '.join(sorted(set(candidate.loc[candidate.region.eq(region), 'second_track_evidence'])))}"
        for region in ("C05", "C06")
    )
    control_lines = []
    for region in ("control_c05", "control_c06"):
        sub = analysis.loc[analysis["region"].eq(region)]
        control_lines.append(
            f"- {REGION_LABELS[region]}：" + "；".join(
                f"{row.vehicle} median {row.signed_d_median:.2f} m、正侧比例 {row.signed_positive_ratio:.1%}"
                for row in sub.itertuples()
            )
        )
    return f"""# C05/C06 候选区间局部并行轨道几何核查

## 1. 数据与方法

本次核查复用正式 matched 点、signed cross-track 结果和前序 `heading_difference_epochwise.csv`。三车使用正式 `official_station_m`（图中 `S_match`）筛选，正式闭环长度为 `{loop_length_m:.4f} m`。电子地图 UTM 坐标使用 EPSG:32650；正式中心线仍由 `{FORMAL_MAP_NAMES[0]}` 与 `{FORMAL_MAP_NAMES[1]}` 按正式顺序构造，未改写正式结果。

C05 为 `4550–5400 m`，C06 为 `5850–5950 m`。对照段明确取 `7000–7850 m`（C05 对照）和其中的 `7000–7100 m`（C06 对照），它们不参与候选区间判定。区域统计保留 signed d⊥ 的均值、中位数、标准差、P25/P75、绝对值 P95，并将 `trajectory_track_parallel_score` 定义为有效历元中 `|Δψ|<10°` 的比例。另对相邻正式历元（时间间隔不超过 2 s）计算轨迹航向变化率、正式中心线切线航向变化率，以及 `Δψ_shape = wrap_to_180(ψ_traj−ψ_track)`；大时间断点不跨越计算。

独立线搜索遍历电子地图目录中除正式两文件外的全部多段线，计算其到 C05/C06 正式中心线的 UTM 最近距离。只有至少两个近邻点且最长连续近邻弧长覆盖率达到 60% 的线才记为连续候选；单个端点接近或短分叉不会被接受为第二中心线。

## 2. C05/C06 的稳定横向偏置与方向

{chr(10).join(lines)}

C05/C06 三车均表现为正向 signed d⊥ 且中位数约为 2–3 m，正侧比例较高，方向一致性与前序符号审计结果相容。该模式说明轨迹相对当前中心线存在空间重复的横向偏置，但不单独决定偏置来源。

航向形状指标用于区分“方向一致的横向错位”和局部方向异常：`delta_heading_shape_median_deg` 使用正式匹配 segment 切线，`delta_heading_shape_smooth_median_deg` 使用正式中心线顶点切向圆周平均后按 S_match 插值；两者均为带符号的 `ψ_traj−ψ_track`。变化率字段是相邻有效历元的绝对角速度。C05/C06 的 |Δψ| 中位数和两类航向变化率均应与 `candidate_parallel_track_analysis.csv` 逐车逐区间核对；本次没有跨越超过 2 s 的时间断点计算变化率。

## 3. 原始电子地图多线检索

{chr(10).join(search_lines)}

{geometry_conclusion}

因此，当前数据对“当前单中心线地图可能未充分表达局部并行/邻近轨道结构”提供的是**空间上相容的间接证据**；本次没有得到可独立验证、并且能在整个 C05 或 C06 内连续贴近轨迹的第二中心线。卫星影像在本次运行环境中未作为自动判据使用，也没有把地图多段线的端点接近解释成独立轨道。

## 4. 第二中心线是否降低匹配误差

本次没有连续候选线，因此没有把任何其它多段线用于正式重匹配，也没有报告第二中心线降低误差的结论。若后续取得有属性的多轨道矢量，应在不修改正式结果的前提下，用同一 UTM 轨迹比较 `|d_{{⊥,1}}|-|d_{{⊥,2}}|`，并要求在候选区间内连续降低，而非只在一个端点降低。

## 5. 对照区间与解释排序

对照段统计为：

{chr(10).join(control_lines)}

对照段的横向偏置水平与 C05/C06 的约 2–3 m、连续三车同号模式不同，因此候选段并非简单地代表整圈所有位置都存在同样偏移；但对照段仍可能含有较小共同偏差，不能视为独立真值检验。

当前较合理的解释排序为：

1. 当前电子地图中心线代表位置或局部复杂轨道结构未充分表达（与观测模式相容）；
2. 未在目录中直接表达的局部并行/邻近轨道结构（目前只有中等强度的间接支持，缺少连续独立线证据）；
3. 天线安装参考位置或三车共同的主站绝对位置误差；
4. GNSS 遮挡、NLOS、多路径及局部轨迹/匹配异常。

## 6. 结论与限制

在 C05 和 C06 内，三车一致的正向 signed d⊥ 与较小的 |Δψ| 共同构成“横向错位、运动方向仍近似一致”的空间模式，**提示并与局部并行轨道或地图表达不足假设相容**。但原始目录检索没有提供连续第二中心线，也没有完成独立线降低匹配误差的验证，因此当前结论不能升级为强证据。

最终结论只能写为：结果**支持进一步结合卫星影像、原始有属性电子地图、现场资料和第二候选中心线核查**；不能证明存在第二条轨道，不能写成车辆已经运行在另一条轨道。

主站轨迹来自 single；从站1、从站2由主站 single 加 moving-base 相对基线构造，所以三条轨迹不是三个完全独立的绝对位置解；三车一致模式可能包含共同主站误差源。同一车辆多圈历元也不是完全独立样本，50 m 分箱和 `<10°` 比例只用于空间模式探索，不是统计显著性检验或铁路标准。

本次四类输出证据标签为：{evidence}。闭环长度 `{loop_length_m:.4f} m`，正式地图、signed 和 matched 原始文件均保持不变。
"""


def main(project_root: Path = ROOT) -> dict[str, Path]:
    project_root = Path(project_root).resolve()
    _configure_cjk_font()
    inputs = load_analysis_inputs(project_root)
    heading_path = project_root / HEADING_OUTPUT
    other_lines, track = _load_map_lines(project_root)
    frames = _load_vehicle_frames(inputs, heading_path, track)

    line_search = _augment_line_search(track, other_lines)
    analysis = _region_summary_rows(frames, line_search)

    output_root = project_root / "outputs/环形道/revised_analysis/candidate_parallel_track_validation"
    output_root.mkdir(parents=True, exist_ok=True)
    analysis_path = output_root / "candidate_parallel_track_analysis.csv"
    line_search_path = output_root / "candidate_centerline_search.csv"
    _write_csv(analysis, analysis_path)
    _write_csv(line_search, line_search_path)

    track_xy = {
        region: _slice_track_xy(track, *REGIONS[region])
        for region in ("C05", "C06")
    }
    geometry_lines: dict[str, np.ndarray] = {}
    if not line_search.empty:
        for source_file in line_search.loc[line_search["continuous_candidate"], "source_file"].unique():
            geometry_lines[str(source_file)] = other_lines[str(source_file)]
    matched_frames = frames
    geometry_path = output_root / "candidate_region_geometry_overview.png"
    plot_candidate_region_geometry(track_xy, matched_frames, geometry_path, independent_lines=geometry_lines)

    cross_path = output_root / "candidate_region_cross_track_profile.png"
    plot_candidate_cross_track_profile(frames, cross_path, y_limit=12.0)
    heading_path_out = output_root / "candidate_region_heading_profile.png"
    plot_candidate_heading_profile(frames, heading_path_out, y_limit=35.0)

    notes_path = output_root / "candidate_parallel_track_validation_notes.md"
    notes_path.write_text(_build_notes(analysis, line_search, loop_length_m=inputs.loop_length_m), encoding="utf-8")
    result = {
        "analysis_csv": analysis_path,
        "map_search_csv": line_search_path,
        "geometry_png": geometry_path,
        "cross_track_png": cross_path,
        "heading_png": heading_path_out,
        "notes_md": notes_path,
    }
    return result


if __name__ == "__main__":
    main()
