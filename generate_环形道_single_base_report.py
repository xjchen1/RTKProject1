"""生成早期单基站环形道报告的历史脚本。

维护提示：不要用本文件生成当前最终正式报告。当前正式入口是
``generate_环形道_formal_motion_report.py``；正式流程只复用本文件的
``build_main_loop()`` 和 ``project_to_loop()``。直接运行会按旧的 07:00 起算、
全部地图片和车道切换口径覆盖旧 Markdown、Word、CSV 和图片。

下方 ``START/END``、``MAIN_LOOP_PIECES``、``CONNECTOR_PIECES``、``STAGES``
和输出目录均为历史复现配置，不应用于调整当前正式报告。
"""

import json
import math
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from docx import Document
from docx.shared import Inches
from matplotlib.patches import FancyBboxPatch, Polygon, Rectangle


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import (  # noqa: E402
    build_projection,
    filter_time_range,
    fuse_baseline_with_base,
    llh_to_enu_delta,
    load_baseline_solution,
    load_electronic_map,
    load_llh_solution,
    lonlat_to_xy,
    match_trajectory_to_map,
    piece_counts,
    plot_horizontal_baseline_validation,
    plot_map_validation,
    summarize_horizontal_baseline_errors,
    summarize_map_errors,
    validate_horizontal_baseline_against_map,
)


MAP_DIR = ROOT / "data" / "环形道" / "环形道电子地图"
RESULT_DIR = ROOT / "outputs" / "环形道" / "results"
BASE_SINGLE_POS = RESULT_DIR / "rtk_absolute" / "主站_RTK绝对轨迹.pos"
BASELINE_1 = RESULT_DIR / "主站_从站1_全程_0700_0745_ON.dat"
BASELINE_2 = RESULT_DIR / "主站_从站2_全程_0700_0745_ON.dat"
REPORT_DIR = ROOT / "outputs" / "环形道" / "reports"
MAP_REPORT_DIR = REPORT_DIR / "map_validation"
BASELINE_REPORT_DIR = REPORT_DIR / "baseline_map_validation"
MAP_FIGURE_DIR = ROOT / "outputs" / "环形道" / "figures" / "map_validation"
BASELINE_FIGURE_DIR = ROOT / "outputs" / "环形道" / "figures" / "baseline_map_validation"
REPORT_MD = REPORT_DIR / "环形道实验电子地图匹配报告.md"
REPORT_DOCX = REPORT_DIR / "环形道实验电子地图匹配报告.docx"

START = "2026-04-16 07:00:00"
END = "2026-04-16 07:45:00"
MAIN_LOOP_PIECES = {
    "1zT3合并总(无属性版)_pos_Pieces.txt",
    "new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt",
}
CONNECTOR_PIECES = {
    "new_1ZT15-经纬度(无属性版)_pos_Pieces.txt",
    "new_1ZT7-经纬度(无属性版)_pos_Pieces.txt",
    "new_T17-经纬度(无属性版)_pos_Pieces.txt",
    "new_T19-经纬度(无属性版)_pos_Pieces.txt",
    "new_T21-经纬度(无属性版)_pos_Pieces.txt",
}
STAGES = [
    ("预备段 07:00-07:07", "2026-04-16 07:00:00", "2026-04-16 07:07:00"),
    ("30 km/h 07:07-07:25", "2026-04-16 07:07:00", "2026-04-16 07:25:00"),
    ("50 km/h 07:25-07:37", "2026-04-16 07:25:00", "2026-04-16 07:37:00"),
    ("80 km/h 07:37-07:45", "2026-04-16 07:37:00", "2026-04-16 07:45:00"),
]


def main() -> int:
    """按旧口径重建地图、基线、车道、弧长和报告全部产物。"""
    configure_matplotlib()
    for path in [MAP_REPORT_DIR, BASELINE_REPORT_DIR, MAP_FIGURE_DIR, BASELINE_FIGURE_DIR]:
        path.mkdir(parents=True, exist_ok=True)

    pieces = load_electronic_map(MAP_DIR)
    base_frame = filter_time_range(load_llh_solution(BASE_SINGLE_POS, status_filter="single"), START, END)
    baselines = {
        "从站1": filter_time_range(load_baseline_solution(BASELINE_1, status_filter="rtk"), START, END),
        "从站2": filter_time_range(load_baseline_solution(BASELINE_2, status_filter="rtk"), START, END),
    }

    trajectories = {
        "主站 O_N single轨迹": base_frame,
        "从站1 O_N框架moving_base_RTK轨迹": fuse_baseline_with_base(baselines["从站1"], base_frame),
        "从站2 O_N框架moving_base_RTK轨迹": fuse_baseline_with_base(baselines["从站2"], base_frame),
    }
    trajectories = {name: filter_time_range(df, START, END) for name, df in trajectories.items()}

    matched = {}
    map_summaries = []
    dominant_pieces = {}
    for label, trajectory in trajectories.items():
        m = match_trajectory_to_map(trajectory, pieces)
        matched[label] = m
        write_csv(MAP_REPORT_DIR / f"{safe_label(label)}_matched_points.csv", m)
        plot_map_validation(label, m, pieces, MAP_FIGURE_DIR / f"{safe_label(label)}_map_validation.png")
        map_summaries.append(summarize_map_errors(label, m))
        dominant_pieces[label] = piece_counts(m)

    map_summary_df = pd.DataFrame(map_summaries)
    map_summary_df.to_csv(MAP_REPORT_DIR / "环形道_map_validation_summary.csv", index=False, encoding="utf-8-sig")
    (MAP_REPORT_DIR / "环形道_map_validation_summary.json").write_text(
        json.dumps(
            {
                "start": START,
                "end": END,
                "status_filter": "主站.O/.N single；从站moving base基线Q=1/Q=2",
                "trajectory_source": "base_on_single_plus_moving_base_rtk_baseline",
                "base_frame": "主站.O/.N single轨迹",
                "map_piece_count": len(pieces),
                "summaries": map_summaries,
                "dominant_map_pieces": dominant_pieces,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    lane_summary = build_lane_summary(matched)
    lane_summary.to_csv(MAP_REPORT_DIR / "环形道_lane_location_summary.csv", index=False, encoding="utf-8-sig")
    lane_transitions = build_lane_transition_summary(matched)
    lane_transitions.to_csv(
        MAP_REPORT_DIR / "环形道_lane_transition_intervals.csv",
        index=False,
        encoding="utf-8-sig",
    )
    plot_lane_group_timeline(matched, MAP_FIGURE_DIR / "行车线匹配时序图.png")

    baseline_summaries = []
    stage_summaries = []
    validations = {}
    base_matched = matched["主站 O_N single轨迹"]
    rover_labels = {
        "从站1": "从站1 O_N框架moving_base_RTK轨迹",
        "从站2": "从站2 O_N框架moving_base_RTK轨迹",
    }
    baseline_paths = {"从站1": BASELINE_1, "从站2": BASELINE_2}
    for rover, rover_label in rover_labels.items():
        validation = validate_horizontal_baseline_against_map(
            f"主站-{rover}",
            baselines[rover],
            base_matched,
            matched[rover_label],
        )
        validations[rover] = validation
        write_csv(BASELINE_REPORT_DIR / f"主站_{rover}_ON框架_moving_base_RTK基线地图误差.csv", validation)
        plot_horizontal_baseline_validation(
            f"主站-{rover}",
            validation,
            BASELINE_FIGURE_DIR / f"主站_{rover}_ON框架_moving_base_RTK基线地图验证.png",
        )
        baseline_summaries.append(summarize_horizontal_baseline_errors(f"主站-{rover}", validation))
        for stage_label, stage_start, stage_end in STAGES:
            stage_df = validation[(validation.index >= pd.Timestamp(stage_start)) & (validation.index <= pd.Timestamp(stage_end))]
            if stage_df.empty:
                continue
            row = summarize_horizontal_baseline_errors(f"主站-{rover}", stage_df)
            row["stage_label"] = stage_label
            row["stage_start"] = stage_start
            row["stage_end"] = stage_end
            stage_summaries.append(row)

    baseline_summary_df = pd.DataFrame(baseline_summaries)
    stage_summary_df = pd.DataFrame(stage_summaries)
    baseline_summary_df.to_csv(BASELINE_REPORT_DIR / "环形道_baseline_map_validation_summary.csv", index=False, encoding="utf-8-sig")
    stage_summary_df.to_csv(BASELINE_REPORT_DIR / "环形道_baseline_map_validation_by_stage.csv", index=False, encoding="utf-8-sig")
    (BASELINE_REPORT_DIR / "环形道_baseline_map_validation_summary.json").write_text(
        json.dumps(
            {
                "method": "base .O/.N single frame plus moving base RTK relative-baseline map validation",
                "start": START,
                "end": END,
                "status_filter": "RTK baseline Q=1/Q=2 only",
                "base_frame": "主站.O/.N single轨迹",
                "summaries": baseline_summaries,
                "stage_summaries": stage_summaries,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    arc_summary_df = build_arc_outputs(pieces, base_matched, matched, baselines)
    arc_summary_df.to_csv(BASELINE_REPORT_DIR / "环形道_main_loop_arc_distance_summary.csv", index=False, encoding="utf-8-sig")
    enhanced_dir = REPORT_DIR / "enhanced_map_matching"
    enhanced_map_summary_df = read_optional_csv(enhanced_dir / "enhanced_map_matching_comparison_summary.csv")
    enhanced_baseline_summary_df = read_optional_csv(enhanced_dir / "enhanced_baseline_comparison_summary.csv")
    enhanced_arc_summary_df = read_optional_csv(enhanced_dir / "enhanced_arc_comparison_summary.csv")

    plot_start_end(
        pieces,
        base_matched,
        matched["从站1 O_N框架moving_base_RTK轨迹"],
        "主站-从站1",
        MAP_FIGURE_DIR / "主站_从站1_行车线起终点示意图.png",
    )
    plot_start_end(
        pieces,
        base_matched,
        matched["从站2 O_N框架moving_base_RTK轨迹"],
        "主站-从站2",
        MAP_FIGURE_DIR / "主站_从站2_行车线起终点示意图.png",
    )
    plot_lane_switch_concept(MAP_FIGURE_DIR / "电子地图行车线道岔连接抽象示意图.png")
    plot_map_matching_principle(MAP_FIGURE_DIR / "电子地图匹配原理示意图.png")
    plot_rtk_principle(MAP_FIGURE_DIR / "RTK定位原理示意图.png")
    plot_map_matching_flow(MAP_FIGURE_DIR / "电子地图匹配流程图.png")
    plot_rtk_flow(MAP_FIGURE_DIR / "RTK解算流程图.png")
    plot_moving_base_flow(MAP_FIGURE_DIR / "moving_base解算流程图.png")
    plot_overall_relationship(MAP_FIGURE_DIR / "电子地图_RTK_moving_base总体联系图.png")

    report = build_report(
        len(pieces),
        map_summary_df,
        lane_summary,
        lane_transitions,
        baseline_summary_df,
        stage_summary_df,
        arc_summary_df,
        enhanced_map_summary_df,
        enhanced_baseline_summary_df,
        enhanced_arc_summary_df,
        matched,
        validations,
    )
    REPORT_MD.write_text(report, encoding="utf-8")
    markdown_to_docx(REPORT_MD, REPORT_DOCX)
    print(json.dumps({"report_md": str(REPORT_MD), "report_docx": str(REPORT_DOCX)}, ensure_ascii=False))
    return 0


def configure_matplotlib() -> None:
    """配置历史报告使用的中文字体和绘图样式。"""
    plt.rcParams["font.sans-serif"] = ["Arial Unicode MS", "SimHei"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.style.use("ggplot")


def safe_label(label: str) -> str:
    """把标签转换为可用于历史输出文件名的文本。"""
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in label)


def write_csv(path: Path, df: pd.DataFrame) -> None:
    """格式化时间索引并覆盖写出 UTF-8 BOM CSV。"""
    out = df.reset_index()
    if "time" not in out.columns:
        out = out.rename(columns={out.columns[0]: "time"})
    out["time"] = pd.to_datetime(out["time"]).dt.strftime("%Y-%m-%d %H:%M:%S.%f").str[:-3]
    out.to_csv(path, index=False, encoding="utf-8-sig")


def read_optional_csv(path: Path) -> pd.DataFrame:
    """读取可选 CSV；文件不存在时返回空表。"""
    if path.exists():
        return pd.read_csv(path)
    return pd.DataFrame()


def lane_group(map_piece: str) -> str:
    """按旧规则把地图片分为主环线、连接片和其他轨道。"""
    if map_piece in MAIN_LOOP_PIECES:
        return "闭合主行车线"
    if map_piece in CONNECTOR_PIECES:
        return "道岔/短连接片"
    return "相邻行车线/其他轨道片"


def build_lane_summary(matched: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """按车辆和旧车道分组统计命中历元及距离指标。"""
    rows = []
    for label, df in matched.items():
        groups = df["map_piece"].map(lane_group)
        epochs = int(len(df))
        main_count = int((groups == "闭合主行车线").sum())
        adjacent_count = int((groups == "相邻行车线/其他轨道片").sum())
        connector_count = int((groups == "道岔/短连接片").sum())
        rows.append(
            {
                "vehicle": label.replace(" O_N框架moving_base_RTK轨迹", "").replace(" O_N single轨迹", ""),
                "epochs": epochs,
                "main_lane_epochs": main_count,
                "main_lane_percent": main_count / epochs * 100.0,
                "adjacent_lane_epochs": adjacent_count,
                "adjacent_lane_percent": adjacent_count / epochs * 100.0,
                "connector_epochs": connector_count,
                "connector_percent": connector_count / epochs * 100.0,
                "dominant_area": "以闭合主行车线为主，存在相邻线/道岔片匹配",
            }
        )
    return pd.DataFrame(rows)


def build_lane_transition_summary(matched: dict[str, pd.DataFrame], min_epochs: int = 5) -> pd.DataFrame:
    """汇总至少持续 ``min_epochs`` 的旧车道分组切换区段。"""
    rows = []
    for label, df in matched.items():
        vehicle = label.replace(" O_N框架moving_base_RTK轨迹", "").replace(" O_N single轨迹", "")
        groups = df["map_piece"].map(lane_group).tolist()
        times = df.index.to_list()
        pieces = df["map_piece"].tolist()
        start = 0
        for i in range(1, len(groups) + 1):
            if i == len(groups) or groups[i] != groups[start]:
                group = groups[start]
                count = i - start
                if group != "闭合主行车线" and count >= min_epochs:
                    top_piece = pd.Series(pieces[start:i]).value_counts().idxmax()
                    rows.append(
                        {
                            "vehicle": vehicle,
                            "lane_group": group,
                            "start_time": pd.Timestamp(times[start]).strftime("%Y-%m-%d %H:%M:%S"),
                            "end_time": pd.Timestamp(times[i - 1]).strftime("%Y-%m-%d %H:%M:%S"),
                            "epochs": int(count),
                            "dominant_map_piece": top_piece,
                        }
                    )
                start = i
    return pd.DataFrame(rows)


def plot_lane_group_timeline(matched: dict[str, pd.DataFrame], path: Path) -> None:
    """绘制旧车道组随时间变化图，仅供历史结果复现。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    color_map = {
        "闭合主行车线": "#1f77b4",
        "相邻行车线/其他轨道片": "#ff7f0e",
        "道岔/短连接片": "#2ca02c",
    }
    labels = list(matched.keys())
    fig, ax = plt.subplots(figsize=(12, 4.8))
    for y, label in enumerate(labels):
        df = matched[label]
        groups = df["map_piece"].map(lane_group)
        for group, group_df in df.groupby(groups):
            ax.scatter(group_df.index, np.full(len(group_df), y), s=7, color=color_map[group], label=group if y == 0 else None)
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels([label.replace(" O_N框架moving_base_RTK轨迹", "").replace(" O_N single轨迹", "") for label in labels])
    ax.set_xlabel("Time (GPST)")
    ax.set_title("行车线匹配时序图")
    ax.grid(axis="x", alpha=0.25)
    ax.legend(loc="upper right")
    fig.tight_layout()
    fig.savefig(path, dpi=170)
    plt.close(fig)


def build_arc_outputs(
    pieces,
    base_matched: pd.DataFrame,
    matched: dict[str, pd.DataFrame],
    baselines: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    """按旧重算闭环里程生成弧长和沿线差产物，仅供历史结果复现。"""
    loop = build_main_loop(pieces)
    rows = []
    for rover, label in {
        "从站1": "从站1 O_N框架moving_base_RTK轨迹",
        "从站2": "从站2 O_N框架moving_base_RTK轨迹",
    }.items():
        baseline = baselines[rover]
        rover_matched = matched[label]
        common = base_matched.join(rover_matched, how="inner", lsuffix="_base", rsuffix="_rover").join(
            baseline[["e", "n"]], how="inner"
        )
        base_arc, base_dist, base_lon, base_lat = project_to_loop(
            loop, common["proj_lon_base"].to_numpy(), common["proj_lat_base"].to_numpy()
        )
        rover_arc, rover_dist, rover_lon, rover_lat = project_to_loop(
            loop, common["proj_lon_rover"].to_numpy(), common["proj_lat_rover"].to_numpy()
        )
        zeros = np.zeros(len(common), dtype=float)
        chord_e, chord_n, _ = llh_to_enu_delta(base_lat, base_lon, zeros, rover_lat, rover_lon, zeros)
        map_chord = np.hypot(chord_e, chord_n)
        solved_length = np.hypot(common["e"].to_numpy(), common["n"].to_numpy())
        forward = np.mod(rover_arc - base_arc, loop["length"])
        backward = np.mod(base_arc - rover_arc, loop["length"])
        shortest_arc = np.minimum(forward, backward)
        valid_chord = map_chord > 1e-6
        rtk_arc_by_ratio = np.full(len(common), np.nan, dtype=float)
        rtk_arc_by_ratio[valid_chord] = solved_length[valid_chord] * shortest_arc[valid_chord] / map_chord[valid_chord]
        arc_ratio_error = rtk_arc_by_ratio - shortest_arc
        detail = pd.DataFrame(
            {
                "base_arc_m": base_arc,
                "rover_arc_m": rover_arc,
                "base_main_loop_distance_m": base_dist,
                "rover_main_loop_distance_m": rover_dist,
                "map_chord_length_m": map_chord,
                "main_loop_shortest_arc_m": shortest_arc,
                "solved_horizontal_length_m": solved_length,
                "arc_minus_solved_m": shortest_arc - solved_length,
                "abs_arc_minus_solved_m": np.abs(shortest_arc - solved_length),
                "rtk_arc_by_ratio_m": rtk_arc_by_ratio,
                "arc_ratio_error_m": arc_ratio_error,
                "abs_arc_ratio_error_m": np.abs(arc_ratio_error),
            },
            index=common.index,
        )
        detail["main_loop_valid_epoch"] = (
            (detail["base_main_loop_distance_m"] <= 5.0) & (detail["rover_main_loop_distance_m"] <= 5.0)
        )
        valid_detail = detail[detail["main_loop_valid_epoch"]]
        write_csv(BASELINE_REPORT_DIR / f"{rover}_main_loop_arc_distance.csv", detail)
        rows.append(
            {
                "rover": f"主站-{rover}",
                "epochs": int(len(detail)),
                "loop_length_m": float(loop["length"]),
                "solved_horizontal_length_mean_m": float(detail["solved_horizontal_length_m"].mean()),
                "map_chord_length_mean_m": float(detail["map_chord_length_m"].mean()),
                "main_loop_shortest_arc_mean_m": float(detail["main_loop_shortest_arc_m"].mean()),
                "main_loop_shortest_arc_p95_m": float(np.percentile(detail["main_loop_shortest_arc_m"], 95)),
                "arc_minus_solved_mean_m": float(detail["arc_minus_solved_m"].mean()),
                "abs_arc_minus_solved_rmse_m": rmse(detail["abs_arc_minus_solved_m"]),
                "abs_arc_minus_solved_p95_m": float(np.percentile(detail["abs_arc_minus_solved_m"], 95)),
                "rtk_arc_by_ratio_mean_m": float(detail["rtk_arc_by_ratio_m"].mean()),
                "arc_ratio_error_mean_m": float(detail["arc_ratio_error_m"].mean()),
                "abs_arc_ratio_error_mean_m": float(detail["abs_arc_ratio_error_m"].mean()),
                "arc_ratio_error_rmse_m": rmse(detail["arc_ratio_error_m"]),
                "abs_arc_ratio_error_p95_m": float(np.nanpercentile(detail["abs_arc_ratio_error_m"], 95)),
                "abs_arc_ratio_error_max_m": float(detail["abs_arc_ratio_error_m"].max()),
                "base_main_loop_distance_mean_m": float(detail["base_main_loop_distance_m"].mean()),
                "rover_main_loop_distance_mean_m": float(detail["rover_main_loop_distance_m"].mean()),
                "main_loop_valid_threshold_m": 5.0,
                "main_loop_valid_epochs": int(len(valid_detail)),
                "main_loop_valid_percent": float(len(valid_detail) / len(detail) * 100.0) if len(detail) else float("nan"),
                "valid_main_loop_shortest_arc_mean_m": float(valid_detail["main_loop_shortest_arc_m"].mean()),
                "valid_rtk_arc_by_ratio_mean_m": float(valid_detail["rtk_arc_by_ratio_m"].mean()),
                "valid_arc_ratio_error_mean_m": float(valid_detail["arc_ratio_error_m"].mean()),
                "valid_abs_arc_ratio_error_mean_m": float(valid_detail["abs_arc_ratio_error_m"].mean()),
                "valid_arc_ratio_error_rmse_m": rmse(valid_detail["arc_ratio_error_m"]),
                "valid_abs_arc_ratio_error_p95_m": percentile(valid_detail["abs_arc_ratio_error_m"], 95),
                "valid_abs_arc_ratio_error_max_m": float(valid_detail["abs_arc_ratio_error_m"].max()),
            }
        )
    return pd.DataFrame(rows)


def build_main_loop(pieces) -> dict:
    """从两个指定地图片构造闭合固定轨道中心线。

    片段按连续端点方向拼接，转换到局部东/北米制坐标并计算每点累计几何
    里程；末点到首点作为闭合段。当前正式流程仍复用此几何构造函数。
    """
    p1 = next(piece for piece in pieces if piece.name == "1zT3合并总(无属性版)_pos_Pieces.txt")
    p2 = next(piece for piece in pieces if piece.name == "new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt")
    lon = np.concatenate([p1.lon, p2.lon[1:]])
    lat = np.concatenate([p1.lat, p2.lat[1:]])
    fake = pd.DataFrame({"lon": lon, "lat": lat})
    projection = build_projection(fake, pieces)
    x, y = lonlat_to_xy(lon, lat, projection)
    dx = np.diff(x)
    dy = np.diff(y)
    seg_len = np.hypot(dx, dy)
    cumulative = np.concatenate([[0.0], np.cumsum(seg_len)])
    return {
        "lon": lon,
        "lat": lat,
        "x": x,
        "y": y,
        "seg_len": seg_len,
        "cumulative": cumulative,
        "length": float(cumulative[-1]),
        "projection": projection,
    }


def project_to_loop(loop: dict, lon: np.ndarray, lat: np.ndarray):
    """把经纬度点投影到闭合中心线，返回里程、距离和投影经纬度。

    对所有有限线段计算截断最近点并选择最小距离；里程/距离单位为米。
    正式流程只复用投影几何，不沿用本历史脚本的报告统计口径。
    """
    px, py = lonlat_to_xy(lon, lat, loop["projection"])
    arc = np.zeros(len(px), dtype=float)
    distance = np.zeros(len(px), dtype=float)
    proj_lon = np.zeros(len(px), dtype=float)
    proj_lat = np.zeros(len(px), dtype=float)
    for i, (x0, y0) in enumerate(zip(px, py)):
        best = None
        for j in range(len(loop["seg_len"])):
            ax = loop["x"][j]
            ay = loop["y"][j]
            bx = loop["x"][j + 1]
            by = loop["y"][j + 1]
            dx = bx - ax
            dy = by - ay
            length2 = dx * dx + dy * dy
            if length2 <= 1e-12:
                continue
            t = ((x0 - ax) * dx + (y0 - ay) * dy) / length2
            t = min(1.0, max(0.0, float(t)))
            qx = ax + t * dx
            qy = ay + t * dy
            dist = math.hypot(x0 - qx, y0 - qy)
            if best is None or dist < best[0]:
                best = (dist, j, t)
        dist, j, t = best
        distance[i] = dist
        arc[i] = loop["cumulative"][j] + t * loop["seg_len"][j]
        proj_lon[i] = loop["lon"][j] + t * (loop["lon"][j + 1] - loop["lon"][j])
        proj_lat[i] = loop["lat"][j] + t * (loop["lat"][j + 1] - loop["lat"][j])
    return arc, distance, proj_lon, proj_lat


def plot_start_end(pieces, base_matched, rover_matched, title: str, path: Path) -> None:
    """绘制主从站匹配轨迹的起终点示意图。"""
    common = base_matched.join(rover_matched, how="inner", lsuffix="_base", rsuffix="_rover")
    start = common.iloc[0]
    end = common.iloc[-1]
    fig, ax = plt.subplots(figsize=(11, 8))
    for piece in pieces:
        color = "#2f5597" if piece.name in MAIN_LOOP_PIECES else "#9aa0a6"
        lw = 1.7 if piece.name in MAIN_LOOP_PIECES else 0.8
        ax.plot(piece.lon, piece.lat, color=color, lw=lw, alpha=0.9)
    ax.scatter([start["proj_lon_base"]], [start["proj_lat_base"]], s=90, marker="o", color="#1f77b4", label="主站起点")
    ax.scatter([start["proj_lon_rover"]], [start["proj_lat_rover"]], s=90, marker="o", color="#ff7f0e", label="从站起点")
    ax.scatter([end["proj_lon_base"]], [end["proj_lat_base"]], s=150, marker="*", color="#1f77b4", label="主站终点")
    ax.scatter([end["proj_lon_rover"]], [end["proj_lat_rover"]], s=150, marker="*", color="#ff7f0e", label="从站终点")
    ax.plot([start["proj_lon_base"], start["proj_lon_rover"]], [start["proj_lat_base"], start["proj_lat_rover"]], "--", color="#555555", lw=1.2)
    ax.plot([end["proj_lon_base"], end["proj_lon_rover"]], [end["proj_lat_base"], end["proj_lat_rover"]], "--", color="#111111", lw=1.2)
    ax.set_title(f"{title} 行车线起终点示意")
    ax.set_xlabel("Longitude (deg)")
    ax.set_ylabel("Latitude (deg)")
    ax.axis("equal")
    ax.grid(True, alpha=0.25)
    ax.legend(loc="best")
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)


def plot_lane_switch_concept(path: Path) -> None:
    """绘制旧车道切换概念图，仅供历史报告复现。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(10, 6))
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 6)
    ax.axis("off")

    theta = np.linspace(0.0, 2.0 * np.pi, 360)
    outer_x = 5.0 + 3.6 * np.cos(theta)
    outer_y = 3.0 + 1.75 * np.sin(theta)
    inner_x = 5.0 + 2.65 * np.cos(theta)
    inner_y = 3.0 + 1.15 * np.sin(theta)
    ax.plot(outer_x, outer_y, color="#1f77b4", lw=3.0, label="闭合主行车线")
    ax.plot(inner_x, inner_y, color="#ff7f0e", lw=3.0, label="相邻行车线")

    for angle in [0.25 * np.pi, 1.25 * np.pi]:
        p_outer = (5.0 + 3.6 * np.cos(angle), 3.0 + 1.75 * np.sin(angle))
        p_inner = (5.0 + 2.65 * np.cos(angle + 0.18), 3.0 + 1.15 * np.sin(angle + 0.18))
        ctrl = ((p_outer[0] + p_inner[0]) / 2 + 0.35 * np.cos(angle), (p_outer[1] + p_inner[1]) / 2)
        t = np.linspace(0.0, 1.0, 80)
        x = (1 - t) ** 2 * p_outer[0] + 2 * (1 - t) * t * ctrl[0] + t**2 * p_inner[0]
        y = (1 - t) ** 2 * p_outer[1] + 2 * (1 - t) * t * ctrl[1] + t**2 * p_inner[1]
        ax.plot(x, y, color="#2ca02c", lw=2.5, ls="--", label="道岔/短连接片" if angle < np.pi else None)

    ax.annotate("", xy=(7.7, 4.55), xytext=(6.7, 4.4), arrowprops=dict(arrowstyle="->", lw=1.8, color="#333333"))
    ax.text(7.95, 4.7, "可由道岔连接\n从一条行车线进入另一条", ha="left", va="center", fontsize=11)
    ax.text(5.0, 5.45, "电子地图行车线与道岔连接抽象示意", ha="center", va="center", fontsize=15, weight="bold")
    ax.text(5.0, 0.55, "示意图夸大了两条行车线间距；实际统计仍使用原始电子地图坐标", ha="center", va="center", fontsize=10)
    ax.legend(loc="lower right")
    fig.tight_layout()
    fig.savefig(path, dpi=170)
    plt.close(fig)


def plot_map_matching_principle(path: Path) -> None:
    """绘制点到线段最近投影原理示意图。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(10, 6))
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 6)
    ax.axis("off")

    map_x = np.array([1.0, 2.4, 3.9, 5.3, 7.0, 8.8])
    map_y = np.array([1.3, 1.75, 2.5, 3.1, 3.55, 4.0])
    ax.plot(map_x, map_y, color="#3f3f46", lw=3.0, label="电子地图线段")

    p = np.array([5.55, 4.25])
    a = np.array([5.3, 3.1])
    b = np.array([7.0, 3.55])
    ab = b - a
    t = np.dot(p - a, ab) / np.dot(ab, ab)
    t = min(1.0, max(0.0, float(t)))
    q = a + t * ab

    ax.scatter([p[0]], [p[1]], s=110, color="#1f77b4", zorder=4, label="RTK轨迹点")
    ax.scatter([q[0]], [q[1]], s=110, color="#d62728", zorder=4, label="投影点")
    ax.plot([p[0], q[0]], [p[1], q[1]], color="#d62728", lw=2.0, ls="--", label="水平贴合误差")
    ax.annotate("", xy=q, xytext=p, arrowprops=dict(arrowstyle="->", lw=1.8, color="#d62728"))

    ax.text(p[0] + 0.2, p[1] + 0.15, "RTK轨迹点 p", fontsize=11)
    ax.text(q[0] + 0.2, q[1] - 0.2, "最近线段投影点 q", fontsize=11)
    ax.text(4.1, 5.35, "电子地图匹配原理示意", ha="center", va="center", fontsize=15, weight="bold")
    formula = "t = dot(p-a, b-a) / |b-a|^2\nq = a + clamp(t,0,1)(b-a)\ndistance = |p-q|"
    ax.text(1.2, 4.6, formula, ha="left", va="top", fontsize=11, bbox=dict(boxstyle="round,pad=0.35", facecolor="#ffffff", edgecolor="#888888"))
    ax.legend(loc="lower right")
    fig.tight_layout()
    fig.savefig(path, dpi=170)
    plt.close(fig)


def plot_rtk_principle(path: Path) -> None:
    """绘制 RTK 基线向量与地图参考向量概念图。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(11, 7))
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 7)
    ax.axis("off")

    satellites = [(2.0, 6.0), (5.0, 6.5), (8.0, 5.9)]
    for i, (x, y) in enumerate(satellites, start=1):
        ax.scatter(x, y, marker="*", s=450, color="#f2c94c", edgecolor="#8a6d1d", linewidth=1.2, zorder=3)
        ax.text(x, y + 0.35, f"卫星 {i}", ha="center", va="bottom", fontsize=11)

    base = (3.0, 1.25)
    rover = (7.1, 1.65)
    ax.scatter(*base, s=190, marker="^", color="#1f77b4", zorder=4)
    ax.scatter(*rover, s=190, marker="o", color="#d62728", zorder=4)
    ax.text(base[0], base[1] - 0.45, "主站\n.O/.N single轨迹\n提供绝对框架", ha="center", va="top", fontsize=11)
    ax.text(rover[0], rover[1] - 0.45, "从站\nmoving base RTK\n相对基线", ha="center", va="top", fontsize=11)

    for sx, sy in satellites:
        ax.plot([sx, base[0]], [sy, base[1]], color="#6c8ebf", lw=1.1, alpha=0.8)
        ax.plot([sx, rover[0]], [sy, rover[1]], color="#d79b00", lw=1.1, alpha=0.8)

    ax.annotate(
        "",
        xy=rover,
        xytext=base,
        arrowprops=dict(arrowstyle="->", lw=2.2, color="#333333"),
    )
    mid_x = (base[0] + rover[0]) / 2
    mid_y = (base[1] + rover[1]) / 2
    ax.text(mid_x, mid_y + 0.35, "相对基线向量 E/N/U", ha="center", va="bottom", fontsize=12, color="#222222")

    box = dict(boxstyle="round,pad=0.35", facecolor="#ffffff", edgecolor="#666666", linewidth=1.0)
    ax.text(
        5.0,
        4.05,
        "同步观测同一组卫星\n构造站间/星间差分\n削弱钟差、轨道误差和部分传播误差",
        ha="center",
        va="center",
        fontsize=12,
        bbox=box,
    )
    ax.text(
        5.0,
        2.85,
        "估计载波相位整周模糊度\n固定成功 -> fix\n未固定成功 -> float",
        ha="center",
        va="center",
        fontsize=12,
        bbox=box,
    )

    ax.plot([1.1, 8.9], [0.82, 0.82], color="#787878", lw=2.0)
    ax.text(5.0, 0.42, "本报告：从站轨迹 = 主站 .O/.N single轨迹 + moving base RTK相对基线", ha="center", va="center", fontsize=11)
    fig.tight_layout()
    fig.savefig(path, dpi=170)
    plt.close(fig)


def draw_flowchart(path: Path, title: str, nodes: list[dict], arrows: list[tuple], figsize=(12, 7)) -> None:
    """按节点与箭头配置绘制通用流程图并保存。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=figsize)
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 7)
    ax.axis("off")
    ax.set_title(title, fontsize=16, pad=12)

    for node in nodes:
        x, y = node["xy"]
        w = node.get("w", 2.1)
        h = node.get("h", 0.72)
        face = node.get("face", "#ffffff")
        edge = node.get("edge", "#4f4f4f")
        kind = node.get("kind", "process")
        if kind in {"start", "end"}:
            patch = FancyBboxPatch(
                (x - w / 2, y - h / 2),
                w,
                h,
                boxstyle="round,pad=0.02,rounding_size=0.22",
                facecolor=face,
                edgecolor=edge,
                linewidth=1.5,
            )
        elif kind == "io":
            shift = min(0.28, w * 0.16)
            patch = Polygon(
                [
                    (x - w / 2 + shift, y - h / 2),
                    (x + w / 2, y - h / 2),
                    (x + w / 2 - shift, y + h / 2),
                    (x - w / 2, y + h / 2),
                ],
                closed=True,
                facecolor=face,
                edgecolor=edge,
                linewidth=1.5,
            )
        elif kind == "decision":
            patch = Polygon(
                [(x, y + h / 2), (x + w / 2, y), (x, y - h / 2), (x - w / 2, y)],
                closed=True,
                facecolor=face,
                edgecolor=edge,
                linewidth=1.5,
            )
        else:
            patch = Rectangle((x - w / 2, y - h / 2), w, h, facecolor=face, edgecolor=edge, linewidth=1.5)
        ax.add_patch(patch)
        ax.text(x, y, node["text"], ha="center", va="center", fontsize=node.get("fontsize", 10.5), wrap=True)

    for arrow in arrows:
        if len(arrow) == 2:
            start_idx, end_idx = arrow
            label = ""
        else:
            start_idx, end_idx, label = arrow
        sx, sy = nodes[start_idx]["xy"]
        ex, ey = nodes[end_idx]["xy"]
        ax.annotate(
            "",
            xy=(ex, ey),
            xytext=(sx, sy),
            arrowprops=dict(arrowstyle="->", lw=1.7, color="#333333", shrinkA=24, shrinkB=24),
        )
        if label:
            ax.text((sx + ex) / 2, (sy + ey) / 2 + 0.18, label, ha="center", va="center", fontsize=9.2, color="#333333")

    fig.tight_layout()
    fig.savefig(path, dpi=170)
    plt.close(fig)


def plot_map_matching_flow(path: Path) -> None:
    """生成历史地图匹配流程图。"""
    nodes = [
        {"text": "输入电子地图\n多轨道片折线", "xy": (1.2, 4.2), "kind": "io", "face": "#e8f4ff"},
        {"text": "输入.O/.N\n后处理轨迹", "xy": (1.2, 2.8), "kind": "io", "face": "#e8f4ff"},
        {"text": "统一时间范围\n与坐标投影", "xy": (3.25, 3.5), "w": 2.0, "face": "#fff7e6"},
        {"text": "逐历元计算\n点到线段投影", "xy": (5.3, 3.5), "w": 2.0, "face": "#fff7e6"},
        {"text": "选择最近线段\n得到投影点", "xy": (7.35, 3.5), "w": 2.0, "face": "#fff7e6"},
        {"text": "输出距离\n轨道片/弧长", "xy": (9.05, 3.5), "w": 1.8, "kind": "io", "face": "#eaf6ea"},
    ]
    arrows = [(0, 2), (1, 2), (2, 3), (3, 4), (4, 5)]
    draw_flowchart(path, "电子地图匹配流程图", nodes, arrows)


def plot_rtk_flow(path: Path) -> None:
    """生成历史 RTK 验证流程图。"""
    nodes = [
        {"text": "输入主站.O/.N\n从站.O/.N", "xy": (1.15, 3.5), "w": 2.0, "kind": "io", "face": "#e8f4ff"},
        {"text": "同步同历元\n同卫星观测", "xy": (3.1, 3.5), "w": 1.9, "face": "#fff7e6"},
        {"text": "建立差分\n载波相位模型", "xy": (5.05, 3.5), "w": 1.95, "face": "#fff7e6"},
        {"text": "估计基线向量\n和整周模糊度", "xy": (7.05, 3.5), "w": 2.0, "face": "#fff7e6"},
        {"text": "输出RTK结果\nfix/float/single", "xy": (9.0, 3.5), "w": 1.85, "kind": "io", "face": "#eaf6ea"},
    ]
    arrows = [(0, 1), (1, 2), (2, 3), (3, 4)]
    draw_flowchart(path, "RTK解算流程图", nodes, arrows)


def plot_moving_base_flow(path: Path) -> None:
    """生成 moving-base 处理流程图。"""
    nodes = [
        {"text": "主站运动观测\n从站运动观测", "xy": (1.1, 3.5), "w": 2.0, "kind": "io", "face": "#e8f4ff"},
        {"text": "moving base\n相对定位模型", "xy": (3.1, 3.5), "w": 1.9, "face": "#fff7e6"},
        {"text": "输出主站到从站\nENU相对基线", "xy": (5.15, 3.5), "w": 2.05, "kind": "io", "face": "#eaf6ea"},
        {"text": "保留Q=1/Q=2\nfix与float历元", "xy": (7.25, 3.5), "w": 2.05, "face": "#eaf6ea"},
        {"text": "叠加主站single\n形成从站轨迹", "xy": (9.0, 3.5), "w": 1.9, "kind": "io", "face": "#eaf6ea"},
    ]
    arrows = [(0, 1), (1, 2), (2, 3), (3, 4)]
    draw_flowchart(path, "moving base解算流程图", nodes, arrows)


def plot_overall_relationship(path: Path) -> None:
    """生成旧报告数据关系总览图。"""
    nodes = [
        {"text": "主站single轨迹", "xy": (1.1, 4.9), "w": 1.85, "kind": "io", "face": "#e8f4ff"},
        {"text": "moving base\n相对基线", "xy": (1.1, 3.5), "w": 1.85, "kind": "io", "face": "#e8f4ff"},
        {"text": "电子地图", "xy": (1.1, 2.1), "w": 1.85, "kind": "io", "face": "#e8f4ff"},
        {"text": "构建主站\n从站1/从站2轨迹", "xy": (3.25, 4.2), "w": 2.1, "face": "#fff7e6"},
        {"text": "电子地图匹配", "xy": (5.25, 3.5), "w": 1.8, "face": "#fff7e6"},
        {"text": "轨迹贴合误差", "xy": (7.25, 5.15), "w": 1.9, "kind": "io", "face": "#eaf6ea"},
        {"text": "相对基线误差", "xy": (7.25, 3.95), "w": 1.9, "kind": "io", "face": "#eaf6ea"},
        {"text": "行车线判断", "xy": (7.25, 2.75), "w": 1.9, "kind": "io", "face": "#eaf6ea"},
        {"text": "环形道弧长对比", "xy": (7.25, 1.55), "w": 1.9, "kind": "io", "face": "#eaf6ea"},
    ]
    arrows = [(0, 3), (1, 3), (2, 4), (3, 4), (4, 5), (4, 6), (4, 7), (4, 8)]
    draw_flowchart(path, "电子地图、RTK与moving base总体联系图", nodes, arrows)


def rmse(values) -> float:
    """计算 RMSE。"""
    arr = np.asarray(values, dtype=float)
    arr = arr[np.isfinite(arr)]
    return float(math.sqrt(float(np.mean(arr * arr)))) if len(arr) else float("nan")


def percentile(values, q: float) -> float:
    """计算第 q 百分位。"""
    arr = np.asarray(values, dtype=float)
    arr = arr[np.isfinite(arr)]
    return float(np.percentile(arr, q)) if len(arr) else float("nan")


def pct(values, limit: float) -> float:
    """计算绝对值不超过 ``limit`` 的百分比。"""
    s = pd.to_numeric(values, errors="coerce").dropna()
    return float((s <= limit).sum() / len(s) * 100.0) if len(s) else float("nan")


def f3(value) -> str:
    """将数值格式化为 3 位小数。"""
    return f"{float(value):.3f}"


def f2(value) -> str:
    """将数值格式化为 2 位小数。"""
    return f"{float(value):.2f}%"


def map_row(summary: pd.Series) -> list[str]:
    """把旧地图摘要行转换为 Markdown 表格文本。"""
    return [
        summary["label"],
        str(int(summary["epochs"])),
        f3(summary["mean_m"]),
        f3(summary["median_m"]),
        f3(summary["rmse_m"]),
        f3(summary["p95_m"]),
        f3(summary["p99_m"]),
        f3(summary["max_m"]),
        status_text(summary),
    ]


def status_text(summary: pd.Series) -> str:
    """根据旧阈值生成文字状态。"""
    label = summary["label"]
    if label.startswith("主站 O_N"):
        return "Single 100.00%"
    return f"Fix {summary['fix_rate_percent']:.2f}%，Float {summary['float_rate_percent']:.2f}%"


def markdown_table(headers: list[str], rows: list[list[str]]) -> str:
    """由表头和行构造 Markdown 表格。"""
    text = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    text.extend("| " + " | ".join(row) + " |" for row in rows)
    return "\n".join(text)


def build_report(
    map_piece_count: int,
    map_summary: pd.DataFrame,
    lane_summary: pd.DataFrame,
    lane_transitions: pd.DataFrame,
    baseline_summary: pd.DataFrame,
    stage_summary: pd.DataFrame,
    arc_summary: pd.DataFrame,
    enhanced_map_summary: pd.DataFrame,
    enhanced_baseline_summary: pd.DataFrame,
    enhanced_arc_summary: pd.DataFrame,
    matched: dict[str, pd.DataFrame],
    validations: dict[str, pd.DataFrame],
) -> str:
    """拼装并覆盖写出旧口径报告正文所需的 Markdown 文本。"""
    main = map_summary.set_index("label")
    base = main.loc["主站 O_N single轨迹"]
    rover1 = main.loc["从站1 O_N框架moving_base_RTK轨迹"]
    rover2 = main.loc["从站2 O_N框架moving_base_RTK轨迹"]
    bsum = baseline_summary.set_index("label")
    b1 = bsum.loc["主站-从站1"]
    b2 = bsum.loc["主站-从站2"]
    arc_index = arc_summary.set_index("rover")
    a1 = arc_index.loc["主站-从站1"]
    a2 = arc_index.loc["主站-从站2"]
    enhanced_map_rows = []
    if not enhanced_map_summary.empty:
        for _, row in enhanced_map_summary.iterrows():
            enhanced_map_rows.append(
                [
                    row["label"],
                    f3(row["nearest_rmse_m"]),
                    f3(row["enhanced_rmse_m"]),
                    f3(row["rmse_delta_m"]),
                    str(int(row["nearest_piece_switches"])),
                    str(int(row["enhanced_piece_switches"])),
                    f2(row["piece_switch_reduction_percent"]),
                    str(int(row["nearest_lane_group_switches"])),
                    str(int(row["enhanced_lane_group_switches"])),
                    f2(row["lane_switch_reduction_percent"]),
                ]
            )
    enhanced_baseline_rows = []
    if not enhanced_baseline_summary.empty:
        for _, row in enhanced_baseline_summary.iterrows():
            enhanced_baseline_rows.append(
                [
                    row["label"],
                    f3(row["nearest_vector_rmse_m"]),
                    f3(row["enhanced_vector_rmse_m"]),
                    f2(-row["vector_rmse_change_percent"]),
                ]
            )
    enhanced_arc_rows = []
    if not enhanced_arc_summary.empty:
        for _, row in enhanced_arc_summary.iterrows():
            enhanced_arc_rows.append(
                [
                    row["label"],
                    f3(row["nearest_arc_rmse_m"]),
                    f3(row["enhanced_arc_rmse_m"]),
                    f2(-row["arc_rmse_change_percent"]),
                ]
            )

    lines = [
        "# 环形道实验电子地图匹配报告",
        "",
        "## 1. 报告目的",
        "本报告针对环形道实验开展电子地图真值匹配和 moving base RTK 相对基线误差验证。电子地图直接作为水平真值，用于判断主站、从站1、从站2轨迹与环形道行车线的几何一致性；同时用电子地图投影点构造参考水平基线，检查 moving base 相对基线的长度和方向是否合理。",
        "",
        "本报告只评价水平位置。电子地图高程列无有效真值意义，因此不评价 U 方向和三维误差。",
        "",
        "## 2. 主要结论",
        f"1. 本次最终口径统一为 `.O/.N` 后处理结果：主站采用主站 `.O/.N` 解算得到的 single 轨迹提供逐历元绝对坐标框架；从站1、从站2采用 `.O/.N` 后处理 moving base RTK 相对基线叠加主站同历元 single 轨迹形成绝对轨迹。",
        f"2. 行车线判断不是“两条线二选一”。三辆车主要匹配到闭合主行车线，但也存在相邻行车线和道岔/短连接片匹配。主站、从站1、从站2匹配到闭合主行车线的比例分别为 {lane_summary.iloc[0]['main_lane_percent']:.2f}%、{lane_summary.iloc[1]['main_lane_percent']:.2f}%、{lane_summary.iloc[2]['main_lane_percent']:.2f}%。",
        f"3. 轨迹与电子地图整体为米级一致。地图匹配前，主站 `.O/.N` single 轨迹到电子地图的横向 RMSE 为 {base['rmse_m']:.3f} m；从站1为 {rover1['rmse_m']:.3f} m；从站2为 {rover2['rmse_m']:.3f} m。若将轨迹点投影到电子地图行车线，可将相对同一电子地图的横向残差约束为 0，对应的横向修正量 RMSE 分别为 {base['rmse_m']:.3f} m、{rover1['rmse_m']:.3f} m、{rover2['rmse_m']:.3f} m。",
        f"4. moving base RTK 相对基线与电子地图参考基线整体一致。从站1水平向量误差 RMSE 为 {b1['horizontal_vector_error_rmse_m']:.3f} m、P95 为 {b1['horizontal_vector_error_p95_m']:.3f} m；从站2 RMSE 为 {b2['horizontal_vector_error_rmse_m']:.3f} m、P95 为 {b2['horizontal_vector_error_p95_m']:.3f} m。",
        f"5. 环形道上的“基线长度”必须区分直线基线和沿线车距。全历元口径下，按电子地图弧弦比换算后的弧长误差 RMSE 为主站-从站1 {a1['arc_ratio_error_rmse_m']:.3f} m、主站-从站2 {a2['arc_ratio_error_rmse_m']:.3f} m；若只保留主从投影点均距离闭合主环线不超过 5 m 的有效历元，RMSE 分别为 {a1['valid_arc_ratio_error_rmse_m']:.3f} m 和 {a2['valid_arc_ratio_error_rmse_m']:.3f} m。后者更符合“沿闭合主环线计算弧长”的几何前提。",
        "6. 本报告中的真值是电子地图水平真值，不是全站仪、惯导或控制点给出的独立三维真值。因此结论应表述为“解算轨迹与电子地图水平几何的一致性”，不应直接表述为“RTK 绝对精度”。",
        "",
        "## 3. 数据与分析口径",
        markdown_table(
            ["数据项", "内容"],
            [
                ["电子地图", f"环形道电子地图，共 {map_piece_count} 个轨道片"],
                ["原始观测数据", "主站、从站1、从站2三套环形道原始采集数据"],
                ["主站轨迹", "由主站 `.O/.N` 后处理得到的 single 轨迹，作为逐历元绝对坐标框架"],
                ["从站轨迹", "由 `.O/.N` 后处理得到的 moving base RTK 相对基线，叠加主站 `.O/.N` single 轨迹形成"],
                ["电子地图改善口径", "先统计 RTK 原始轨迹到电子地图的横向偏差，再将轨迹点投影到电子地图参考线，量化相对电子地图的横向修正量"],
                ["弧长对比口径", "主从投影点在电子地图上计算沿线弧长；RTK 水平基线长度按电子地图弧弦比换算为等效弧长后再比较"],
                ["主统计状态", "主站使用 `.O/.N` single；从站相对基线只统计 Q=1 fix 与 Q=2 float 历元"],
                ["验证时间", "GPST 2026-04-16 07:00:00 至 07:45:00；北京时间 2026-04-16 15:00:00 至 15:45:00"],
                ["高程口径", "电子地图高程无效，只评价水平误差"],
            ],
        ),
        "",
        "表中“电子地图”说明真值来源；“主站轨迹”和“从站轨迹”说明轨迹生成方式；“电子地图改善口径”和“弧长对比口径”说明本报告如何回答导师提出的两个问题；“主统计状态”说明参与统计的解状态；“验证时间”和“高程口径”限定统计范围。",
        "",
        "## 4. 关键概念说明",
        "### 4.1 电子地图真值",
        "本报告中的电子地图真值，是指环形道电子地图给出的轨道线经纬度。可以把它理解成道路参考线或轨道参考线。轨迹点越靠近该参考线，说明解算轨迹与电子地图水平几何越一致。",
        "",
        "电子地图真值不是独立三维测量真值。它不能证明高程正确，也不能单独证明 RTK 相对定位达到厘米级；它回答的是轨迹在平面上是否贴合环形道电子地图。",
        "",
        "### 4.2 RTK定位原理",
        "RTK 即实时动态载波相位差分定位。单点定位主要依赖单台接收机观测，误差会受到卫星钟差、轨道误差、电离层、对流层、多路径和接收机噪声影响。RTK 利用两台接收机对同一组卫星的同步观测，通过站间、星间差分削弱共同误差，并使用载波相位观测提高相对定位精度。",
        "",
        "RTK 解算的核心是整周模糊度估计。若整周模糊度固定成功，结果为 fix；若只能作为实数估计，结果为 float；若没有形成有效差分相对解，则为 single。本报告从站相对基线主统计只使用 fix 和 float。",
        "",
        "下图给出 RTK 载波相位差分定位的基本关系。主站和从站同步观测同一组卫星，通过站间和星间差分削弱共同误差，并估计从主站到从站的相对基线向量。若载波相位整周模糊度固定成功，解状态为 fix；若未固定成功，则为 float。",
        "",
        "![RTK定位原理示意图](../figures/map_validation/RTK定位原理示意图.png)",
        "",
        "![RTK解算流程图](../figures/map_validation/RTK解算流程图.png)",
        "",
        "### 4.3 本报告的.O/.N统一口径",
        "本报告正式统计统一使用由 `.O/.N` 文件后处理得到的数据。",
        "",
        "主站轨迹由主站 `.O` 观测文件和 `.N` 导航星历文件后处理得到。由于主站本身在运动，且本次不引入外部固定基准站，因此主站绝对框架采用 `.O/.N` 后处理得到的 single 轨迹。该轨迹用于提供每个历元的主站经纬度坐标。",
        "",
        "从站1、从站2轨迹由 moving base RTK 相对基线叠加主站同历元 single 轨迹得到：",
        "",
        "公式（1）：从站轨迹 = 主站 .O/.N single 轨迹 + moving base RTK 相对基线。",
        "",
        "该口径保证主站绝对框架、从站1相对基线、从站2相对基线均来自转换后的 `.O/.N` 文件和本项目代码后处理结果。",
        "",
        "### 4.4 为什么采用moving base模式",
        "常规固定基准站 RTK 假定基准站坐标在解算期间保持不变。本次环形道实验中，主站车辆本身在运动，不能把主站当作固定坐标基准站来建立从站绝对解算模型。",
        "",
        "因此，本报告采用 moving base 模式处理主从相对关系：主站 `.O/.N` single 轨迹提供每个历元的绝对坐标框架；从站相对主站的位置由 moving base RTK 相对基线给出；最后把两者叠加得到从站绝对轨迹。该口径既符合主站运动的实验条件，也保证主站和从站数据都来自 `.O/.N` 后处理结果。",
        "",
        "### 4.5 moving base RTK相对基线",
        "moving base RTK 相对基线表示主站天线到从站天线的相对向量，通常写成 E/N/U：E 为东向分量，N 为北向分量，U 为高程方向分量。本报告因为电子地图没有有效高程，所以只验证 E/N 水平向量。",
        "",
        "主站和从站都处于运动状态，因此 moving base 输出的是同历元主站到从站的相对基线，而不是从站独立绝对坐标。",
        "",
        "![moving base解算流程图](../figures/map_validation/moving_base解算流程图.png)",
        "",
        "### 4.6 环形道基线长度",
        markdown_table(
            ["名称", "含义", "应用场景"],
            [
                ["直线基线长度", "主站天线到从站天线的欧氏直线距离", "验证 moving base RTK 相对基线 E/N/U 向量"],
                ["环形道沿线车距", "沿闭合环线累计里程计算的前后距离", "表达两车在环形道上的间隔"],
            ],
        ),
        "",
        "表中“直线基线长度”指主从天线之间的欧氏距离；“环形道沿线车距”指沿电子地图闭合环线累计里程得到的道路距离；两者不是同一个几何量。",
        "",
        "如果两车在弯道上相隔较远，沿线弧长通常大于两点直线距离。因此，不能把直线基线直接当成环形道沿线车距。",
        "",
        "## 5. 地图匹配原理",
        "本报告采用多轨道片最近线段投影的几何地图匹配方法。电子地图由多条轨道片折线组成，轨迹由按时间排列的定位点组成。对每一个轨迹点，遍历电子地图中的所有线段，找到距离最近的线段，并计算轨迹点到该线段的水平距离。",
        "",
        "设轨迹点为 p，电子地图线段起点为 a、终点为 b，则点在线段方向上的投影比例为：",
        "",
        "公式（2）：t = ((p - a) · (b - a)) / ||b - a||²。",
        "",
        "为保证投影点落在线段内部，将 t 限制到 [0, 1]，得到：",
        "",
        "公式（3）：q = a + clamp(t, 0, 1) · (b - a)。",
        "",
        "轨迹点到电子地图的水平贴合误差为：",
        "",
        "公式（4）：d = ||p - q||。",
        "",
        "蓝色点为解算轨迹点，深灰色折线为电子地图轨道线，红色点为投影到最近地图线段后的地图参考点，红色线段长度即本报告统计的水平贴合误差。",
        "",
        "![电子地图匹配原理示意图](../figures/map_validation/电子地图匹配原理示意图.png)",
        "",
        "![电子地图匹配流程图](../figures/map_validation/电子地图匹配流程图.png)",
        "",
        "本次实验在固定环形道内进行，目标是验证轨迹离电子地图参考线多远。因此最近线段匹配适合作为主口径。它计算直接、结果可复核，并能同时服务轨迹贴合验证和主从基线验证。需要注意，在两条行车线距离很近、短连接片很多、轨道片端点附近，最近线段匹配可能产生跳变。",
        "",
        "针对导师提出的“电子地图是否应改善精度”的问题，本报告将电子地图改善分为两个层次：第一，单点几何投影可以把轨迹约束到电子地图参考线上，改善的是相对电子地图的横向贴线误差；第二，加入时间连续性、道岔拓扑、行驶方向和速度约束后，可以改善匹配路径的连续性和合理性，但不一定降低逐点横向距离。原因是最近线段法已经使每个历元的点到线距离最小，路径级约束会在局部距离和全局连续性之间做权衡。",
        "",
        "本文当前实现和正式统计仍以几何最近线段投影为主。几何地图匹配可参考 White, Bernstein and Kornhauser 的 point-to-curve 地图匹配方法、Greenfeld 的 GPS 观测与数字地图匹配方法，以及 Quddus, Ochieng and Noland 对交通应用地图匹配算法的综述。HMM 概率地图匹配和滤波式地图辅助定位可作为后续升级方向，相关代表包括 Newson and Krumm 的 Hidden Markov Map Matching Through Noise and Sparseness，以及 El Najjar and Bonnifait 的 Kalman filtering road-matching 方法。",
        "",
        "## 6. 相关代码处理流程",
        "本项目代码按以下步骤完成数据输出和报告统计：",
        "",
        "1. 原始解算结果检查：重新检查主站、从站1、从站2转换得到的 `.O/.N` 文件，确认主站 single 轨迹覆盖验证时段；确认两组 moving base RTK 相对基线输出存在 fix/float 历元。",
        "2. 轨迹读取：`load_llh_solution` 读取主站 `.O/.N` 后处理 single 经纬度轨迹，`load_baseline_solution` 读取 moving base RTK 相对基线，并按 Q 状态过滤。",
        "3. 从站轨迹构建：`fuse_baseline_with_base` 将主站 `.O/.N` single 同历元坐标与从站相对基线融合，得到从站1、从站2的经纬度轨迹。",
        "4. 电子地图读取：`load_electronic_map` 读取多个电子地图轨道片，并保留每个轨道片的独立折线结构。",
        "5. 地图匹配：`match_trajectory_to_map` 将每个轨迹点投影到最近地图线段，输出距离、投影点和轨道片归属。",
        "6. 轨迹统计：`summarize_map_errors` 统计 Mean、Median、RMSE、P95、P99、Max 和解状态比例。",
        "7. 基线验证：`validate_horizontal_baseline_against_map` 使用主站和从站地图投影点构造参考水平基线，再与解算 E/N 基线比较。",
        "8. 行车线和弧长分析：按闭合主行车线、相邻行车线/其他轨道片、道岔/短连接片三类统计三车匹配结果，检查是否存在从一条行车线过渡到另一条行车线的连续区间；同时将主从投影点放到闭合环线累计里程上，区分直线基线和沿线车距。",
        "9. 电子地图改善量分析：用轨迹点到电子地图的投影距离表示地图约束前横向偏差；投影后相对同一电子地图的横向残差为 0，因此该距离同时也是地图约束横向修正量。该指标只表示电子地图坐标系下的贴线改善，不等同于独立外部真值精度。",
        "10. RTK基线换算弧长分析：由主从投影点得到电子地图弦长 C_map 和弧长 S_map，计算弧弦比 k=S_map/C_map，再把 RTK 水平基线长度 L_rtk 换算为 S_rtk_arc=L_rtk×k，最后统计 S_rtk_arc-S_map。",
        "",
        "### 6.1 总体关系",
        "RTK 和 moving base 负责产生主站轨迹、从站轨迹和主从相对基线；电子地图匹配负责把这些轨迹投影到电子地图参考线上，并进一步形成轨迹贴合误差、基线误差、行车线判断和环形道弧长分析。",
        "",
        "![电子地图、RTK与moving base总体联系图](../figures/map_validation/电子地图_RTK_moving_base总体联系图.png)",
        "",
        "## 7. 电子地图真值匹配结果",
        "### 7.1 三辆车所在行车线判断",
        "环形道电子地图中存在两条相邻行车线，并通过道岔或短连接片连接。车辆不一定全程固定在一条行车线上，因此本报告按“闭合主行车线、相邻行车线/其他轨道片、道岔/短连接片”三类统计匹配结果。",
        "",
        "统计结果如下：",
        "",
        markdown_table(
            ["车辆", "历元数", "闭合主行车线", "占比", "相邻行车线/其他轨道片", "占比", "道岔/短连接片", "占比", "判断"],
            [
                [
                    row["vehicle"],
                    str(int(row["epochs"])),
                    str(int(row["main_lane_epochs"])),
                    f2(row["main_lane_percent"]),
                    str(int(row["adjacent_lane_epochs"])),
                    f2(row["adjacent_lane_percent"]),
                    str(int(row["connector_epochs"])),
                    f2(row["connector_percent"]),
                    row["dominant_area"],
                ]
                for _, row in lane_summary.iterrows()
            ],
        ),
        "",
        "表中“历元数”表示参与统计的定位时刻数量；“闭合主行车线、相邻行车线/其他轨道片、道岔/短连接片”表示轨迹点最近匹配到的电子地图类别；“占比”表示该类别历元数占总历元数的比例；“判断”给出总体行车线归属。结果显示三辆车主要匹配到闭合主行车线，同时存在少量相邻行车线和道岔/短连接片匹配。",
        "",
        "### 7.2 轨迹贴合总体结果",
        markdown_table(
            ["对象", "历元数", "Mean(m)", "Median(m)", "RMSE(m)", "P95(m)", "P99(m)", "Max(m)", "状态"],
            [map_row(row) for _, row in map_summary.iterrows()],
        ),
        "",
        "表中“对象”为被评价轨迹；“历元数”为参与统计的定位时刻数量；Mean、Median、RMSE 分别为水平贴合误差的均值、中位数和均方根；P95、P99 表示 95% 和 99% 历元误差不超过该值；Max 为最大误差；“状态”表示解状态比例。",
        "",
        f"主站 `.O/.N` single 轨迹到电子地图的 RMSE 为 {base['rmse_m']:.3f} m，可作为本次“电子地图参考 + 主站 `.O/.N` single 坐标框架”的背景误差量级。从站误差中包含从站相对基线误差，也包含主站绝对框架与电子地图之间的偏差，因此不能把从站电子地图贴合误差直接等同于从站独立 RTK 绝对精度。",
        "",
        "### 7.3 阈值通过率与增强匹配补充",
        markdown_table(
            ["对象", "<=1m", "<=2m", "<=3m", "<=5m", "<=10m"],
            [
                [
                    label,
                    f2(pct(df["distance_m"], 1)),
                    f2(pct(df["distance_m"], 2)),
                    f2(pct(df["distance_m"], 3)),
                    f2(pct(df["distance_m"], 5)),
                    f2(pct(df["distance_m"], 10)),
                ]
                for label, df in matched.items()
            ],
        ),
        "",
        "表中各阈值列表示轨迹点到电子地图的水平贴合误差小于或等于该阈值的历元比例。例如“<=2m”表示误差不超过 2 m 的历元占比。",
        "",
        "增强匹配补充：为检查更强地图匹配约束的作用，本报告补充测试了“几何最近线段投影 + 时间连续性 + 道岔拓扑 + 行驶方向/速度约束”的路径级匹配。结果表明，加入这些约束后，逐点横向 RMSE 不一定降低；原因是最近线段法已经逐点取得最小距离，而路径级约束会牺牲少量局部距离来换取整体路径连续性。",
        "",
        markdown_table(
            ["对象", "最近线段RMSE(m)", "增强匹配RMSE(m)", "RMSE变化(m)", "轨道片跳变", "增强后", "减少", "行车线类别跳变", "增强后", "减少"],
            enhanced_map_rows,
        ),
        "",
        "表中“最近线段RMSE”为逐点最近线段匹配的水平误差 RMSE；“增强匹配RMSE”为加入时间连续性、道岔拓扑、行驶方向和速度约束后的水平误差 RMSE；“RMSE变化”为增强匹配减去最近线段匹配；“轨道片跳变”和“行车线类别跳变”分别表示相邻历元匹配结果发生切换的次数；“减少”为跳变次数降低比例。",
        "",
        "因此，增强约束的主要收益不是让点到线距离更小，而是显著减少轨道片和行车线类别的短时跳变，使匹配路径更符合环形道连续行驶和道岔拓扑关系。该结果也解释了为什么不能简单用“更复杂地图匹配算法后横向 RMSE 是否下降”作为唯一评价指标。",
        "",
        "主从站在行车线上的起终点示意：下图显示主站与从站投影到电子地图后的行车线位置。圆点表示起点，星号表示终点；虚线连接同一历元的主从站地图参考点，用于示意两车在电子地图行车线上的相对位置。",
        "",
        "#### 主站-从站1",
        "![主站-从站1行车线起终点示意图](../figures/map_validation/主站_从站1_行车线起终点示意图.png)",
        "",
        "#### 主站-从站2",
        "![主站-从站2行车线起终点示意图](../figures/map_validation/主站_从站2_行车线起终点示意图.png)",
        "",
        "## 8. moving base RTK相对基线误差验证",
        "### 8.1 验证思路",
        "严格验证 moving base 相对基线误差，需要每个历元主站与从站之间的独立真实相对位置。本次没有独立相对真值，因此用电子地图投影点构造水平参考基线：",
        "",
        "公式（5）：主站地图参考点 = 主站轨迹点在电子地图上的投影点。",
        "",
        "公式（6）：从站地图参考点 = 从站轨迹点在电子地图上的投影点。",
        "",
        "公式（7）：地图参考基线 = 从站地图参考点 - 主站地图参考点。",
        "",
        "再将地图参考基线转换到 ENU 水平坐标，与解算得到的 E/N 水平向量比较。水平向量误差同时反映方向和长度差异，是本报告判断主从相对关系的主指标。",
        "",
        "### 8.2 总体结果",
        markdown_table(
            [
                "对象",
                "历元数",
                "解算水平长度均值(m)",
                "地图参考长度均值(m)",
                "水平向量RMSE(m)",
                "水平向量P95(m)",
                "水平向量Max(m)",
                "长度误差RMSE(m)",
                "长度误差P95(m)",
                "符号长度误差均值(m)",
                "Fix率",
                "Float率",
            ],
            [
                [
                    row["label"],
                    str(int(row["epochs"])),
                    f3(row["solved_horizontal_length_mean_m"]),
                    f3(row["ref_horizontal_length_mean_m"]),
                    f3(row["horizontal_vector_error_rmse_m"]),
                    f3(row["horizontal_vector_error_p95_m"]),
                    f3(row["horizontal_vector_error_max_m"]),
                    f3(row["abs_length_error_rmse_m"]),
                    f3(row["abs_length_error_p95_m"]),
                    f3(row["signed_length_error_mean_m"]),
                    f2(row["fix_rate_percent"]),
                    f2(row["float_rate_percent"]),
                ]
                for _, row in baseline_summary.iterrows()
            ],
        ),
        "",
        "表中“解算水平长度均值”为 moving base 输出 E/N 分量计算得到的水平直线长度均值；“地图参考长度均值”为主从电子地图投影点形成的参考水平长度均值；“水平向量RMSE/P95/Max”评价解算 E/N 向量与地图参考 E/N 向量的差异；“长度误差RMSE/P95”只评价长度差异；“符号长度误差均值”为解算长度减地图参考长度的平均值；Fix率、Float率表示相对基线解状态比例。",
        "",
        "两组基线的符号长度误差均值为正，说明在电子地图参考口径下，解算水平基线长度平均略大于地图参考长度。从站2的 Fix 率低于从站1，同时水平向量误差更大，说明从站2相对基线稳定性弱于从站1。",
        "",
        "补充使用路径级增强地图匹配后，主从地图参考点的短时跳变减少，水平向量误差 RMSE 有小幅改善。结果如下：",
        "",
        markdown_table(
            ["对象", "最近线段向量RMSE(m)", "增强匹配向量RMSE(m)", "改善比例"],
            enhanced_baseline_rows,
        ),
        "",
        "表中“最近线段向量RMSE”为原始几何最近线段匹配下的主从水平向量误差；“增强匹配向量RMSE”为加入连续性和拓扑约束后的误差；“改善比例”表示 RMSE 降低比例。",
        "",
        "该结果说明，时间连续性、道岔拓扑、行驶方向和速度约束主要通过稳定主从地图参考点来改善相对关系评价；但改善幅度较小，不能替代独立相对真值。",
        "",
        "### 8.3 水平向量误差阈值通过率",
        markdown_table(
            ["对象", "<=1m", "<=2m", "<=3m", "<=5m", "<=10m"],
            [
                [
                    f"主站-{rover}",
                    f2(pct(df["horizontal_vector_error_m"], 1)),
                    f2(pct(df["horizontal_vector_error_m"], 2)),
                    f2(pct(df["horizontal_vector_error_m"], 3)),
                    f2(pct(df["horizontal_vector_error_m"], 5)),
                    f2(pct(df["horizontal_vector_error_m"], 10)),
                ]
                for rover, df in validations.items()
            ],
        ),
        "",
        "表中各阈值列表示主从水平向量误差不超过相应阈值的历元比例。",
        "",
        "### 8.4 分阶段结果",
        markdown_table(
            ["对象", "阶段", "历元数", "水平向量RMSE(m)", "水平向量P95(m)", "长度误差RMSE(m)", "长度误差P95(m)", "符号长度误差均值(m)", "Fix率"],
            [
                [
                    row["label"],
                    row["stage_label"],
                    str(int(row["epochs"])),
                    f3(row["horizontal_vector_error_rmse_m"]),
                    f3(row["horizontal_vector_error_p95_m"]),
                    f3(row["abs_length_error_rmse_m"]),
                    f3(row["abs_length_error_p95_m"]),
                    f3(row["signed_length_error_mean_m"]),
                    f2(row["fix_rate_percent"]),
                ]
                for _, row in stage_summary.iterrows()
            ],
        ),
        "",
        "表中“阶段”为实验速度时段；“历元数”为该阶段参与统计的时刻数量；“水平向量RMSE/P95”评价 E/N 向量误差；“长度误差RMSE/P95”评价基线长度误差；“符号长度误差均值”为解算长度减地图参考长度的均值；“Fix率”为该阶段固定解比例。",
        "",
        "分阶段看，预备段误差最低，行驶阶段误差整体抬升；从站1在 50 km/h 与 80 km/h 阶段误差较高，从站2在 50 km/h 阶段误差最高、80 km/h 阶段仍处于较高水平。",
        "",
        "## 9. 环形道弧长与RTK基线换算对比",
        "moving base RTK 相对基线输出的是主从天线直线基线，但环形道是曲线道路。如果需要描述车辆在环形道上的前后距离，应沿闭合环线累计里程计算，而不是直接用两点直线距离。导师提出的问题可以进一步表述为：RTK 解算出的主从点先映射到电子地图上，由两个地图点计算电子地图弧长；同时把 RTK 解算得到的水平基线长度按电子地图几何关系换算为等效弧长，再比较两个弧长的差异。",
        "",
        "设闭合环线总长为 L，主站投影里程为 s_base，从站投影里程为 s_rover：",
        "",
        "公式（8）：S_forward = (s_rover - s_base) mod L。",
        "",
        "公式（9）：S_backward = (s_base - s_rover) mod L。",
        "",
        "公式（10）：S_map = min(S_forward, S_backward)。",
        "",
        "首先给出直接几何量。下表只列出电子地图弧长、电子地图直线距离和 RTK 解算水平直线长度，用于说明三者的量纲和含义。",
        "",
        markdown_table(
            ["对象", "历元数", "闭合环线长度(m)", "解算水平直线长度均值(m)", "地图直线长度均值(m)", "最短环向弧长均值(m)", "最短环向弧长P95(m)"],
            [
                [
                    row["rover"],
                    str(int(row["epochs"])),
                    f3(row["loop_length_m"]),
                    f3(row["solved_horizontal_length_mean_m"]),
                    f3(row["map_chord_length_mean_m"]),
                    f3(row["main_loop_shortest_arc_mean_m"]),
                    f3(row["main_loop_shortest_arc_p95_m"]),
                ]
                for _, row in arc_summary.iterrows()
            ],
        ),
        "",
        "表中“闭合环线长度”为电子地图主环线总长；“解算水平直线长度均值”为 RTK moving base 的水平基线长度均值；“地图直线长度均值”为两个电子地图投影点之间的欧氏直线距离；“最短环向弧长均值/P95”为两个投影点沿闭合环线计算的最短沿线距离。",
        "",
        "为了更接近老师提出的对比口径，本报告采用电子地图局部弧弦比进行几何换算：",
        "",
        "公式（11）：C_map = 主站投影点与从站投影点的电子地图直线距离。",
        "",
        "公式（12）：k = S_map / C_map。",
        "",
        "公式（13）：S_rtk_arc = L_rtk × k。",
        "",
        "公式（14）：绝对弧长误差 = |S_rtk_arc - S_map|。",
        "",
        markdown_table(
            ["对象", "历元数", "电子地图弧长均值(m)", "RTK基线换算弧长均值(m)", "绝对弧长误差均值(m)", "绝对弧长误差RMSE(m)", "绝对弧长误差P95(m)", "绝对弧长误差Max(m)"],
            [
                [
                    row["rover"],
                    str(int(row["epochs"])),
                    f3(row["main_loop_shortest_arc_mean_m"]),
                    f3(row["rtk_arc_by_ratio_mean_m"]),
                    f3(row["abs_arc_ratio_error_mean_m"]),
                    f3(row["arc_ratio_error_rmse_m"]),
                    f3(row["abs_arc_ratio_error_p95_m"]),
                    f3(row["abs_arc_ratio_error_max_m"]),
                ]
                for _, row in arc_summary.iterrows()
            ],
        ),
        "",
        "表中“电子地图弧长均值”为 S_map 的均值；“RTK基线换算弧长均值”为 S_rtk_arc 的均值；“绝对弧长误差均值/RMSE/P95/Max”均按 |S_rtk_arc - S_map| 统计，用于评价误差大小，不再使用带符号均值。",
        "",
        "上表为全历元结果。由于三辆车存在相邻行车线、道岔/短连接片和局部投影跳变，全历元结果中会混入不满足“沿闭合主环线计算弧长”前提的历元，导致 P95 和 Max 偏大。因此，本报告进一步给出主环线有效历元结果：仅当主站投影点和从站投影点距离闭合主环线均不超过 5 m 时，才参与闭合主环线弧长统计。该处理是按几何前提筛选统计口径，不是简单删除误差大的点。",
        "",
        markdown_table(
            ["对象", "有效历元数", "保留比例", "电子地图弧长均值(m)", "RTK基线换算弧长均值(m)", "绝对弧长误差均值(m)", "绝对弧长误差RMSE(m)", "绝对弧长误差P95(m)", "绝对弧长误差Max(m)"],
            [
                [
                    row["rover"],
                    str(int(row["main_loop_valid_epochs"])),
                    f2(row["main_loop_valid_percent"]),
                    f3(row["valid_main_loop_shortest_arc_mean_m"]),
                    f3(row["valid_rtk_arc_by_ratio_mean_m"]),
                    f3(row["valid_abs_arc_ratio_error_mean_m"]),
                    f3(row["valid_arc_ratio_error_rmse_m"]),
                    f3(row["valid_abs_arc_ratio_error_p95_m"]),
                    f3(row["valid_abs_arc_ratio_error_max_m"]),
                ]
                for _, row in arc_summary.iterrows()
            ],
        ),
        "",
        "表中“有效历元数”为主从投影点均满足距离闭合主环线不超过 5 m 的历元数量；“保留比例”为有效历元数占全历元数的比例；其余弧长指标与上一张弧长误差表含义一致，但统计范围限定为满足闭合主环线弧长计算前提的历元。",
        "",
        "补充使用路径级增强地图匹配后，RTK 基线换算弧长与电子地图弧长的一致性变化如下：",
        "",
        markdown_table(
            ["对象", "最近线段弧长RMSE(m)", "增强匹配弧长RMSE(m)", "改善比例"],
            enhanced_arc_rows,
        ),
        "",
        "表中“最近线段弧长RMSE”为原始最近线段匹配口径下的弧长误差 RMSE；“增强匹配弧长RMSE”为加入连续性和拓扑约束后的弧长误差 RMSE；“改善比例”为 RMSE 降低比例。",
        "",
        f"结果说明：直接比较电子地图弧长和 RTK 直线基线长度会混入道路曲率导致的几何差异；使用弧弦比换算后，比较的是两个弧长量。全历元下，主站-从站1的换算弧长误差 RMSE 为 {a1['arc_ratio_error_rmse_m']:.3f} m，主站-从站2为 {a2['arc_ratio_error_rmse_m']:.3f} m；限定主环线有效历元后，RMSE 分别降为 {a1['valid_arc_ratio_error_rmse_m']:.3f} m 和 {a2['valid_arc_ratio_error_rmse_m']:.3f} m。增强匹配对弧长 RMSE 只有小幅改善，说明弧长一致性主要由 RTK 基线长度、电子地图几何和投影点是否确实落在闭合主环线共同决定。",
        "",
        "## 10. 概念依据说明",
        markdown_table(
            ["报告概念", "报告中的用途", "依据说明"],
            [
                ["GNSS/RTK载波相位差分", "解释 RTK 为什么能提供相对定位结果", "ESA Navipedia 的 RTK 说明将 RTK 描述为基于载波相位观测和参考站改正的实时动态定位方法"],
                ["整周模糊度、Fix、Float", "解释 Q=1、Q=2、Q=5 状态", "Teunissen 的 LAMBDA 方法和 GNSS 整周模糊度研究说明，模糊度固定是高精度载波相位定位的关键"],
                ["moving base 相对基线", "说明主站和从站都运动时如何获得相对向量", "运动基准站相对定位属于载波相位相对定位问题，本项目代码输出 moving base 模式下主站到从站的 E/N/U 相对基线"],
                ["电子地图真值", "把电子地图轨道线作为水平道路参考线", "地图匹配研究通常将数字道路网络作为定位点匹配的几何约束；本报告进一步把环形道电子地图作为水平真值"],
                ["最近线段地图匹配", "计算轨迹点到电子地图轨道线的水平距离", "White、Bernstein 和 Kornhauser 将 point-to-curve 作为基础地图匹配方法；Greenfeld 讨论 GPS 观测到数字地图位置的匹配；Quddus、Ochieng 和 Noland 的综述将几何地图匹配列为基础类型"],
                ["HMM/连续约束地图匹配", "说明最近线段方法的局限", "Newson 和 Krumm 的 HMM 地图匹配方法说明，连续约束可利用测量噪声和道路网络布局推断最可能路径"],
                ["滤波式地图辅助定位", "说明电子地图也可作为定位约束参与滤波", "El Najjar 和 Bonnifait 的 road-matching 与 Kalman filtering 研究说明，道路地图约束可与滤波框架结合进行车辆定位修正"],
                ["车道级高精地图匹配", "说明两条行车线和道岔判断的后续升级方向", "Li、Bonnifait、Ibanez-Guzman 和 Zinoune 的 lane-level map-matching with integrity 研究使用高精地图和粒子滤波处理车道级匹配"],
                ["ENU水平基线", "将解算基线与电子地图参考基线比较", "GNSS 相对定位常用局部 ENU 坐标表达站间向量；本报告仅使用 E/N 水平分量"],
                ["环形道弧长与直线基线", "区分天线直线距离和车辆沿线车距，并将 RTK 基线换算为等效弧长", "基础平面几何和道路网络分析均以曲线弧长或累计里程表达沿线距离；本文进一步使用电子地图弧弦比完成直线基线到等效弧长的几何换算"],
            ],
        ),
        "",
        "表中“报告概念”为本报告使用的关键术语；“报告中的用途”说明该概念在本实验分析中解决什么问题；“依据说明”给出对应理论或文献来源，用于支撑报告中的概念解释。",
        "",
        "## 11. 图形结果",
        "### 11.1 轨迹贴合图",
        "#### 主站 .O/.N single轨迹",
        "![主站 .O/.N single轨迹](../figures/map_validation/主站_O_N_single轨迹_map_validation.png)",
        "",
        "该图展示主站 `.O/.N` single 轨迹与电子地图的平面关系。图中的轨迹点表示主站后处理绝对坐标，电子地图线表示水平参考线，颜色或距离统计用于观察主站轨迹相对电子地图的贴合程度。",
        "",
        "#### 从站1 .O/.N框架 moving base RTK轨迹",
        "![从站1 .O/.N框架 moving base RTK轨迹](../figures/map_validation/从站1_O_N框架moving_base_RTK轨迹_map_validation.png)",
        "",
        "该图展示从站1轨迹与电子地图的贴合情况。从站1轨迹由主站 `.O/.N` single 轨迹叠加主站到从站1的 moving base RTK 相对基线得到，因此图中误差同时包含主站绝对框架误差和从站1相对基线误差。",
        "",
        "#### 从站2 .O/.N框架 moving base RTK轨迹",
        "![从站2 .O/.N框架 moving base RTK轨迹](../figures/map_validation/从站2_O_N框架moving_base_RTK轨迹_map_validation.png)",
        "",
        "该图展示从站2轨迹与电子地图的贴合情况。从站2与从站1使用相同处理口径，可用于比较两组从站相对基线在电子地图水平真值下的表现差异。",
        "",
        "### 11.2 moving base RTK相对基线误差图",
        "#### 主站-从站1",
        "![主站-从站1](../figures/baseline_map_validation/主站_从站1_ON框架_moving_base_RTK基线地图验证.png)",
        "",
        "#### 主站-从站2",
        "![主站-从站2](../figures/baseline_map_validation/主站_从站2_ON框架_moving_base_RTK基线地图验证.png)",
        "",
        "## 12. 最终判断",
        "1. 在电子地图作为水平真值的口径下，环形道三辆车轨迹与电子地图整体一致，误差主要处于米级。",
        f"2. 电子地图匹配后的“精度提升”应理解为相对电子地图参考线的横向贴线改善。主站、从站1、从站2对应的横向修正量 RMSE 分别为 {base['rmse_m']:.3f} m、{rover1['rmse_m']:.3f} m、{rover2['rmse_m']:.3f} m；该结果不能直接等同于独立外部真值下的绝对定位精度提升。",
        f"3. 按电子地图弧弦比把 RTK 水平基线长度换算为等效弧长后，全历元主站-从站1弧长误差 RMSE 为 {a1['arc_ratio_error_rmse_m']:.3f} m，主站-从站2为 {a2['arc_ratio_error_rmse_m']:.3f} m；主环线有效历元口径下分别为 {a1['valid_arc_ratio_error_rmse_m']:.3f} m 和 {a2['valid_arc_ratio_error_rmse_m']:.3f} m。有效历元口径更适合回答闭合主环线弧长误差问题。",
        "4. 加入时间连续性、道岔拓扑、行驶方向和速度约束后，轨道片和行车线类别跳变显著减少，但逐点横向 RMSE 不一定下降；这说明增强约束主要改善路径合理性，而不是逐点最近距离。",
        "5. 主站 `.O/.N` single 轨迹提供的是三辆车统一绝对坐标框架；从站轨迹精度评价中必须同时考虑主站绝对框架误差和从站相对基线误差。",
        "6. 本次电子地图约束可以用于水平一致性验证，但不能替代独立三维真值；若要提高结论等级，应补充控制点、全站仪、惯导组合导航或带有效高程的高精地图。",
        "",
    ]
    return "\n".join(lines)


def markdown_to_docx(markdown_path: Path, docx_path: Path) -> None:
    """把本脚本生成的有限 Markdown 子集转换为 DOCX。"""
    document = Document()
    base_dir = markdown_path.parent
    lines = markdown_path.read_text(encoding="utf-8").splitlines()
    i = 0
    in_code = False
    code_lines = []
    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            if in_code:
                paragraph = document.add_paragraph()
                run = paragraph.add_run("\n".join(code_lines))
                run.font.name = "Courier New"
                code_lines = []
                in_code = False
            else:
                in_code = True
            i += 1
            continue
        if in_code:
            code_lines.append(line)
            i += 1
            continue
        if not line.strip():
            i += 1
            continue
        if line.startswith("|"):
            table_lines = []
            while i < len(lines) and lines[i].startswith("|"):
                table_lines.append(lines[i])
                i += 1
            add_table(document, table_lines)
            continue
        if line.startswith("![") and "](" in line and line.endswith(")"):
            alt = line[2:].split("](", 1)[0]
            rel = line.split("](", 1)[1][:-1]
            image_path = (base_dir / rel).resolve()
            if image_path.exists():
                document.add_paragraph(alt)
                document.add_picture(str(image_path), width=Inches(6.3))
            else:
                document.add_paragraph(f"{alt}（图片未找到）")
            i += 1
            continue
        if line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            text = line[level:].strip()
            document.add_heading(text, level=min(level, 4))
            i += 1
            continue
        stripped = line.strip()
        if stripped[:2].isdigit() and ". " in stripped[:4]:
            document.add_paragraph(stripped.split(". ", 1)[1], style="List Number")
        elif stripped.startswith("- "):
            document.add_paragraph(stripped[2:], style="List Bullet")
        else:
            document.add_paragraph(stripped)
        i += 1
    document.save(docx_path)


def add_table(document: Document, table_lines: list[str]) -> None:
    """把 Markdown 表格行添加为 Word 表格。"""
    if len(table_lines) < 2:
        return
    rows = []
    for line in table_lines:
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells and all(set(cell) <= {"-", ":"} for cell in cells):
            continue
        rows.append(cells)
    if not rows:
        return
    table = document.add_table(rows=len(rows), cols=len(rows[0]))
    table.style = "Table Grid"
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            table.cell(r, c).text = cell


if __name__ == "__main__":
    raise SystemExit(main())
