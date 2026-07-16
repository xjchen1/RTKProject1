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
        matched,
        validations,
    )
    REPORT_MD.write_text(report, encoding="utf-8")
    markdown_to_docx(REPORT_MD, REPORT_DOCX)
    print(json.dumps({"report_md": str(REPORT_MD), "report_docx": str(REPORT_DOCX)}, ensure_ascii=False))
    return 0


def configure_matplotlib() -> None:
    plt.rcParams["font.sans-serif"] = ["Arial Unicode MS", "SimHei"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.style.use("ggplot")


def safe_label(label: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in label)


def write_csv(path: Path, df: pd.DataFrame) -> None:
    out = df.reset_index()
    if "time" not in out.columns:
        out = out.rename(columns={out.columns[0]: "time"})
    out["time"] = pd.to_datetime(out["time"]).dt.strftime("%Y-%m-%d %H:%M:%S.%f").str[:-3]
    out.to_csv(path, index=False, encoding="utf-8-sig")


def lane_group(map_piece: str) -> str:
    if map_piece in MAIN_LOOP_PIECES:
        return "闭合主行车线"
    if map_piece in CONNECTOR_PIECES:
        return "道岔/短连接片"
    return "相邻行车线/其他轨道片"


def build_lane_summary(matched: dict[str, pd.DataFrame]) -> pd.DataFrame:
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
            loop, common["lon_base"].to_numpy(), common["lat_base"].to_numpy()
        )
        rover_arc, rover_dist, rover_lon, rover_lat = project_to_loop(
            loop, common["lon_rover"].to_numpy(), common["lat_rover"].to_numpy()
        )
        zeros = np.zeros(len(common), dtype=float)
        chord_e, chord_n, _ = llh_to_enu_delta(base_lat, base_lon, zeros, rover_lat, rover_lon, zeros)
        map_chord = np.hypot(chord_e, chord_n)
        solved_length = np.hypot(common["e"].to_numpy(), common["n"].to_numpy())
        forward = np.mod(rover_arc - base_arc, loop["length"])
        backward = np.mod(base_arc - rover_arc, loop["length"])
        shortest_arc = np.minimum(forward, backward)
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
            },
            index=common.index,
        )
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
                "base_main_loop_distance_mean_m": float(detail["base_main_loop_distance_m"].mean()),
                "rover_main_loop_distance_mean_m": float(detail["rover_main_loop_distance_m"].mean()),
            }
        )
    return pd.DataFrame(rows)


def build_main_loop(pieces) -> dict:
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


def plot_rtk_principle(path: Path) -> None:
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
    nodes = [
        {"text": "开始", "xy": (1.2, 6.1), "w": 1.1, "h": 0.55, "kind": "start", "face": "#eef2f7"},
        {"text": "输入电子地图\n多轨道片折线", "xy": (1.2, 4.95), "kind": "io", "face": "#e8f4ff"},
        {"text": "输入.O/.N\n后处理轨迹点", "xy": (1.2, 3.85), "kind": "io", "face": "#e8f4ff"},
        {"text": "统一时间范围\n07:00-07:45", "xy": (3.55, 4.4), "face": "#fff7e6"},
        {"text": "建立局部投影\n经纬度转米制坐标", "xy": (5.75, 4.4), "w": 2.25, "face": "#fff7e6"},
        {"text": "逐历元遍历\n所有地图线段", "xy": (7.95, 4.4), "w": 2.15, "face": "#fff7e6"},
        {"text": "计算最近线段\n投影点与距离", "xy": (7.95, 2.95), "w": 2.15, "face": "#fff7e6"},
        {"text": "是否完成\n全部历元?", "xy": (5.75, 2.95), "w": 1.85, "h": 1.05, "kind": "decision", "face": "#fdebd0"},
        {"text": "输出匹配结果\n距离/轨道片/投影点", "xy": (3.55, 2.95), "w": 2.25, "kind": "io", "face": "#eaf6ea"},
        {"text": "统计轨迹误差\n行车线/弧长/基线", "xy": (3.55, 1.55), "w": 2.25, "face": "#eaf6ea"},
        {"text": "结束", "xy": (1.2, 1.55), "w": 1.1, "h": 0.55, "kind": "end", "face": "#eef2f7"},
    ]
    arrows = [(0, 1), (0, 2), (1, 3), (2, 3), (3, 4), (4, 5), (5, 6), (6, 7), (7, 5, "否"), (7, 8, "是"), (8, 9), (9, 10)]
    draw_flowchart(path, "电子地图匹配流程图", nodes, arrows)


def plot_rtk_flow(path: Path) -> None:
    nodes = [
        {"text": "开始", "xy": (1.2, 6.0), "w": 1.1, "h": 0.55, "kind": "start", "face": "#eef2f7"},
        {"text": "输入主站.O/.N", "xy": (1.2, 4.95), "kind": "io", "face": "#e8f4ff"},
        {"text": "输入从站.O/.N", "xy": (1.2, 3.85), "kind": "io", "face": "#e8f4ff"},
        {"text": "同步卫星观测\n伪距与载波相位", "xy": (3.45, 4.4), "w": 2.1, "face": "#fff7e6"},
        {"text": "构造站间/星间\n双差观测方程", "xy": (5.7, 4.4), "w": 2.15, "face": "#fff7e6"},
        {"text": "估计相对位置\n与整周模糊度", "xy": (7.9, 4.4), "w": 2.05, "face": "#fff7e6"},
        {"text": "模糊度\n固定成功?", "xy": (7.9, 2.85), "w": 1.75, "h": 1.05, "kind": "decision", "face": "#fdebd0"},
        {"text": "输出fix解\n相对结果更稳定", "xy": (5.7, 2.85), "w": 2.0, "kind": "io", "face": "#eaf6ea"},
        {"text": "输出float解\n模糊度未固定", "xy": (5.7, 1.55), "w": 2.0, "kind": "io", "face": "#f8e8e8"},
        {"text": "结束", "xy": (3.45, 2.2), "w": 1.1, "h": 0.55, "kind": "end", "face": "#eef2f7"},
    ]
    arrows = [(0, 1), (1, 3), (2, 3), (3, 4), (4, 5), (5, 6), (6, 7, "是"), (6, 8, "否"), (7, 9), (8, 9)]
    draw_flowchart(path, "RTK解算流程图", nodes, arrows)


def plot_moving_base_flow(path: Path) -> None:
    nodes = [
        {"text": "开始", "xy": (1.15, 6.0), "w": 1.1, "h": 0.55, "kind": "start", "face": "#eef2f7"},
        {"text": "输入主站运动观测.O\n从站运动观测.O\n导航星历.N", "xy": (1.15, 4.45), "w": 2.15, "h": 1.25, "kind": "io", "face": "#e8f4ff"},
        {"text": "moving base模式\n主站坐标逐历元变化", "xy": (3.55, 4.45), "w": 2.25, "face": "#fff7e6"},
        {"text": "同步观测并建立\n相对定位方程", "xy": (5.85, 4.45), "w": 2.2, "face": "#fff7e6"},
        {"text": "逐历元输出\n主站到从站ENU基线", "xy": (8.05, 4.45), "w": 2.25, "kind": "io", "face": "#eaf6ea"},
        {"text": "Q状态为\nfix或float?", "xy": (8.05, 2.85), "w": 1.75, "h": 1.05, "kind": "decision", "face": "#fdebd0"},
        {"text": "保留用于\n相对基线统计", "xy": (5.85, 2.85), "w": 2.05, "face": "#eaf6ea"},
        {"text": "叠加主站.O/.N\nsingle轨迹", "xy": (3.55, 2.85), "w": 2.1, "face": "#eaf6ea"},
        {"text": "输出从站绝对轨迹\n用于地图匹配", "xy": (3.55, 1.45), "w": 2.15, "kind": "io", "face": "#eaf6ea"},
        {"text": "结束", "xy": (1.15, 1.45), "w": 1.1, "h": 0.55, "kind": "end", "face": "#eef2f7"},
    ]
    arrows = [(0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6, "是"), (6, 7), (7, 8), (8, 9)]
    draw_flowchart(path, "moving base解算流程图", nodes, arrows)


def plot_overall_relationship(path: Path) -> None:
    nodes = [
        {"text": "输入数据", "xy": (1.1, 6.15), "w": 1.45, "h": 0.5, "kind": "start", "face": "#eef2f7"},
        {"text": "主站.O/.N\nsingle轨迹", "xy": (1.1, 5.05), "w": 1.9, "kind": "io", "face": "#e8f4ff"},
        {"text": "主站-从站1/2\nmoving base基线", "xy": (1.1, 3.75), "w": 2.05, "kind": "io", "face": "#e8f4ff"},
        {"text": "电子地图\n多轨道片折线", "xy": (1.1, 2.45), "w": 1.95, "kind": "io", "face": "#e8f4ff"},
        {"text": "构建三车轨迹\n主站/从站1/从站2", "xy": (3.55, 4.4), "w": 2.25, "face": "#fff7e6"},
        {"text": "电子地图匹配\n最近线段投影", "xy": (5.85, 4.4), "w": 2.2, "face": "#fff7e6"},
        {"text": "轨迹贴合误差\nRMSE/P95/Max", "xy": (8.15, 5.65), "w": 2.2, "kind": "io", "face": "#eaf6ea"},
        {"text": "moving base误差\n地图参考基线 vs ENU", "xy": (8.15, 4.25), "w": 2.35, "kind": "io", "face": "#eaf6ea"},
        {"text": "行车线判断\n道岔/换线区间", "xy": (8.15, 2.85), "w": 2.2, "kind": "io", "face": "#eaf6ea"},
        {"text": "环形道弧长\n沿线车距分析", "xy": (8.15, 1.45), "w": 2.2, "kind": "io", "face": "#eaf6ea"},
    ]
    arrows = [(0, 1), (1, 4), (2, 4), (3, 5), (4, 5), (5, 6), (5, 7), (5, 8), (5, 9)]
    draw_flowchart(path, "电子地图、RTK与moving base总体联系图", nodes, arrows)


def rmse(values) -> float:
    arr = np.asarray(values, dtype=float)
    arr = arr[np.isfinite(arr)]
    return float(math.sqrt(float(np.mean(arr * arr)))) if len(arr) else float("nan")


def pct(values, limit: float) -> float:
    s = pd.to_numeric(values, errors="coerce").dropna()
    return float((s <= limit).sum() / len(s) * 100.0) if len(s) else float("nan")


def f3(value) -> str:
    return f"{float(value):.3f}"


def f2(value) -> str:
    return f"{float(value):.2f}%"


def map_row(summary: pd.Series) -> list[str]:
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
    label = summary["label"]
    if label.startswith("主站 O_N"):
        return "Single 100.00%"
    return f"Fix {summary['fix_rate_percent']:.2f}%，Float {summary['float_rate_percent']:.2f}%"


def markdown_table(headers: list[str], rows: list[list[str]]) -> str:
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
    matched: dict[str, pd.DataFrame],
    validations: dict[str, pd.DataFrame],
) -> str:
    main = map_summary.set_index("label")
    base = main.loc["主站 O_N single轨迹"]
    rover1 = main.loc["从站1 O_N框架moving_base_RTK轨迹"]
    rover2 = main.loc["从站2 O_N框架moving_base_RTK轨迹"]
    bsum = baseline_summary.set_index("label")
    b1 = bsum.loc["主站-从站1"]
    b2 = bsum.loc["主站-从站2"]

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
        f"3. 轨迹与电子地图整体为米级一致。主站 `.O/.N` single 轨迹 RMSE 为 {base['rmse_m']:.3f} m；从站1 `.O/.N` 框架 moving base RTK 轨迹 RMSE 为 {rover1['rmse_m']:.3f} m、P95 为 {rover1['p95_m']:.3f} m；从站2 RMSE 为 {rover2['rmse_m']:.3f} m、P95 为 {rover2['p95_m']:.3f} m。",
        f"4. moving base RTK 相对基线与电子地图参考基线整体一致。从站1水平向量误差 RMSE 为 {b1['horizontal_vector_error_rmse_m']:.3f} m、P95 为 {b1['horizontal_vector_error_p95_m']:.3f} m；从站2 RMSE 为 {b2['horizontal_vector_error_rmse_m']:.3f} m、P95 为 {b2['horizontal_vector_error_p95_m']:.3f} m。",
        "5. 环形道上的“基线长度”必须区分直线基线和沿线车距：moving base RTK 相对基线输出的是天线间空间直线向量；车辆在环形道上的前后距离应按闭合环线弧长计算。",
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
                ["主统计状态", "主站使用 `.O/.N` single；从站相对基线只统计 Q=1 fix 与 Q=2 float 历元"],
                ["验证时间", "GPST 2026-04-16 07:00:00 至 07:45:00；北京时间 2026-04-16 15:00:00 至 15:45:00"],
                ["高程口径", "电子地图高程无效，只评价水平误差"],
            ],
        ),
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
        "RTK 解算流程可概括如下图。该流程图强调本报告需要关注的三个输出：基线向量、解状态以及由整周模糊度固定情况决定的 fix/float 结果。",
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
        "```text",
        "从站轨迹 = 主站.O/.N single轨迹 + moving base RTK相对基线",
        "```",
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
        "moving base 解算流程如下图。主站和从站都处于运动状态，因此它输出的是同历元主站到从站的相对基线，而不是从站独立绝对坐标。",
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
        "如果两车在弯道上相隔较远，沿线弧长通常大于两点直线距离。因此，不能把直线基线直接当成环形道沿线车距。",
        "",
        "### 4.7 电子地图行车线示意",
        "下图用于抽象说明电子地图中的两条行车线及道岔连接关系。为便于观察，图中对两条行车线间距和道岔关系做了示意性放大；实际分析仍使用原始电子地图坐标和逐点最近线段匹配结果。",
        "",
        "![电子地图行车线道岔连接抽象示意图](../figures/map_validation/电子地图行车线道岔连接抽象示意图.png)",
        "",
        "## 5. 地图匹配原理",
        "本报告采用多轨道片最近线段投影的几何地图匹配方法。电子地图由多条轨道片折线组成，轨迹由按时间排列的定位点组成。对每一个轨迹点，遍历电子地图中的所有线段，找到距离最近的线段，并计算轨迹点到该线段的水平距离。",
        "",
        "```text",
        "t = dot(p - a, b - a) / |b - a|^2",
        "t_clamped = min(1, max(0, t))",
        "projection = a + t_clamped * (b - a)",
        "distance = |p - projection|",
        "```",
        "",
        "蓝色点为解算轨迹点，深灰色折线为电子地图轨道线，红色点为投影到最近地图线段后的地图参考点，红色线段长度即本报告统计的水平贴合误差。",
        "",
        "![电子地图匹配原理示意图](../figures/map_validation/电子地图匹配原理示意图.png)",
        "",
        "本报告中的电子地图匹配流程如下图。输入是电子地图轨道片和 `.O/.N` 后处理得到的轨迹点，输出是每个历元的最近线段、投影点和水平贴合误差。",
        "",
        "![电子地图匹配流程图](../figures/map_validation/电子地图匹配流程图.png)",
        "",
        "本次实验在固定环形道内进行，目标是验证轨迹离电子地图参考线多远。因此最近线段匹配适合作为主口径。它计算直接、结果可复核，并能同时服务轨迹贴合验证和主从基线验证。需要注意，在两条行车线距离很近、短连接片很多、轨道片端点附近，最近线段匹配可能产生跳变；后续如需更严格车道判别，应加入时间连续、航向和拓扑约束。",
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
        "8. 行车线和弧长分析：按闭合主行车线、相邻行车线/其他轨道片、道岔/短连接片三类统计三车匹配结果，检查是否存在从一条行车线过渡到另一条行车线的连续区间；同时将主从投影到闭合环线累计里程上，区分直线基线和沿线车距。",
        "",
        "### 6.1 总体联系图",
        "电子地图匹配、RTK 解算和 moving base 解算在本报告中的关系如下图。RTK/moving base 负责产生轨迹和相对基线，电子地图匹配负责把这些轨迹投影到电子地图真值上，并进一步形成轨迹误差、基线误差、行车线判断和环形道弧长分析。",
        "",
        "![电子地图、RTK与moving base总体联系图](../figures/map_validation/电子地图_RTK_moving_base总体联系图.png)",
        "",
        "## 7. 电子地图真值匹配结果",
        "### 7.1 三辆车所在行车线判断",
        "环形道电子地图中存在两条相邻行车线，并通过道岔或短连接片发生连接。因此，行车线判断不能理解为“两条行车线二选一”。车辆可能在某一阶段主要贴合闭合主行车线，也可能通过道岔区域过渡到相邻行车线，最近线段匹配结果也可能在平行线距离较近处发生短时跳变。",
        "",
        "本报告将电子地图轨道片分为三类：闭合主行车线、相邻行车线/其他轨道片、道岔/短连接片。统计结果如下：",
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
        "判断结果：三辆车以闭合主行车线匹配为主，但不能据此认为全程只在一条行车线上。相邻行车线/其他轨道片和道岔/短连接片的匹配结果说明，轨迹中存在可能的换线、连接区通过或最近线段跳变。由于本报告采用最近线段几何匹配，没有加入时间连续、航向和道岔拓扑约束，因此这些切换结果应表述为“地图匹配显示的轨道片切换”，不能直接等同于人工判定的真实换线动作。",
        "",
        "连续非主线匹配区间如下。为避免把单历元抖动当作换线，本表只列出连续不少于 5 个历元的非主线匹配区间。",
        "",
        markdown_table(
            ["车辆", "匹配类别", "开始时间", "结束时间", "历元数", "说明"],
            [
                [
                    row["vehicle"],
                    row["lane_group"],
                    row["start_time"],
                    row["end_time"],
                    str(int(row["epochs"])),
                    f"连续匹配到{row['lane_group']}",
                ]
                for _, row in lane_transitions.iterrows()
            ],
        ),
        "",
        "下图给出三辆车随时间匹配到的轨道片类别。橙色和绿色区间表示非闭合主行车线匹配，可能对应道岔连接、相邻行车线通过或最近线段匹配跳变。",
        "",
        "![行车线匹配时序图](../figures/map_validation/行车线匹配时序图.png)",
        "",
        "### 7.2 轨迹贴合总体结果",
        markdown_table(
            ["对象", "历元数", "Mean(m)", "Median(m)", "RMSE(m)", "P95(m)", "P99(m)", "Max(m)", "状态"],
            [map_row(row) for _, row in map_summary.iterrows()],
        ),
        "",
        f"主站 `.O/.N` single 轨迹到电子地图的 RMSE 为 {base['rmse_m']:.3f} m，可作为本次“电子地图参考 + 主站 `.O/.N` single 坐标框架”的背景误差量级。从站误差中包含从站相对基线误差，也包含主站绝对框架与电子地图之间的偏差，因此不能把从站电子地图贴合误差直接等同于从站独立 RTK 绝对精度。",
        "",
        "### 7.3 阈值通过率",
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
        "### 7.4 主从站在行车线上的起终点示意",
        "下图显示主站与从站投影到电子地图后的行车线位置。圆点表示起点，星号表示终点；虚线连接同一历元的主从站地图参考点，用于示意两车在电子地图行车线上的相对位置。",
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
        "```text",
        "主站轨迹点 -> 投影到电子地图 -> 主站地图参考点",
        "从站轨迹点 -> 投影到电子地图 -> 从站地图参考点",
        "地图参考基线 = 从站地图参考点 - 主站地图参考点",
        "```",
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
        "两组基线的符号长度误差均值为正，说明在电子地图参考口径下，解算水平基线长度平均略大于地图参考长度。从站2的 Fix 率低于从站1，同时水平向量误差更大，说明从站2相对基线稳定性弱于从站1。",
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
        "分阶段看，预备段误差最低，行驶阶段误差整体抬升；从站1在 50 km/h 与 80 km/h 阶段误差较高，从站2在 50 km/h 阶段误差最高、80 km/h 阶段仍处于较高水平。",
        "",
        "## 9. 环形道沿线车距补充分析",
        "moving base RTK 相对基线输出的是主从天线直线基线，但环形道是曲线道路。如果需要描述车辆在环形道上的前后距离，应沿闭合环线累计里程计算，而不是直接用两点直线距离。",
        "",
        "设闭合环线总长为 L，主站投影里程为 s_base，从站投影里程为 s_rover：",
        "",
        "```text",
        "正向弧长 = (s_rover - s_base) mod L",
        "反向弧长 = (s_base - s_rover) mod L",
        "最短环向弧长 = min(正向弧长, 反向弧长)",
        "```",
        "",
        markdown_table(
            ["对象", "历元数", "闭合环线长度(m)", "解算水平直线长度均值(m)", "地图直线长度均值(m)", "最短环向弧长均值(m)", "最短环向弧长P95(m)", "弧长-解算直线长度均值(m)", "差值绝对值RMSE(m)", "差值绝对值P95(m)"],
            [
                [
                    row["rover"],
                    str(int(row["epochs"])),
                    f3(row["loop_length_m"]),
                    f3(row["solved_horizontal_length_mean_m"]),
                    f3(row["map_chord_length_mean_m"]),
                    f3(row["main_loop_shortest_arc_mean_m"]),
                    f3(row["main_loop_shortest_arc_p95_m"]),
                    f3(row["arc_minus_solved_mean_m"]),
                    f3(row["abs_arc_minus_solved_rmse_m"]),
                    f3(row["abs_arc_minus_solved_p95_m"]),
                ]
                for _, row in arc_summary.iterrows()
            ],
        ),
        "",
        "结果说明：环向弧长大于直线基线长度是正常几何现象。从站2相隔更远，弧长与直线长度差异更明显。如果把直线基线直接解释为环形道沿线车距，口径是不准确的；正确做法是区分直线基线误差验证和环形道沿线车距表达。",
        "",
        "## 10. 概念依据说明",
        markdown_table(
            ["报告概念", "报告中的用途", "依据说明"],
            [
                ["GNSS/RTK载波相位差分", "解释 RTK 为什么能提供相对定位结果", "ESA Navipedia 的 RTK 说明将 RTK 描述为基于载波相位观测和参考站改正的实时动态定位方法"],
                ["整周模糊度、Fix、Float", "解释 Q=1、Q=2、Q=5 状态", "Teunissen 的 LAMBDA 方法和 GNSS 整周模糊度研究说明，模糊度固定是高精度载波相位定位的关键"],
                ["moving base 相对基线", "说明主站和从站都运动时如何获得相对向量", "运动基准站相对定位属于载波相位相对定位问题，本项目代码输出 moving base 模式下主站到从站的 E/N/U 相对基线"],
                ["电子地图真值", "把电子地图轨道线作为水平道路参考线", "地图匹配研究通常将数字道路网络作为定位点匹配的几何约束；本报告进一步把环形道电子地图作为水平真值"],
                ["最近线段地图匹配", "计算轨迹点到电子地图轨道线的水平距离", "Quddus、Ochieng 和 Noland 的地图匹配综述将几何地图匹配列为基础方法类型"],
                ["HMM/连续约束地图匹配", "说明最近线段方法的局限", "Newson 和 Krumm 的 HMM 地图匹配方法说明，连续约束可利用测量噪声和道路网络布局推断最可能路径"],
                ["ENU水平基线", "将解算基线与电子地图参考基线比较", "GNSS 相对定位常用局部 ENU 坐标表达站间向量；本报告仅使用 E/N 水平分量"],
                ["环形道弧长与直线基线", "区分天线直线距离和车辆沿线车距", "基础平面几何和道路网络分析均以曲线弧长或累计里程表达沿线距离，而不是用两点欧氏距离替代"],
            ],
        ),
        "",
        "## 11. 图形结果",
        "### 11.1 轨迹贴合图",
        "#### 主站 .O/.N single轨迹",
        "![主站 .O/.N single轨迹](../figures/map_validation/主站_O_N_single轨迹_map_validation.png)",
        "",
        "#### 从站1 .O/.N框架 moving base RTK轨迹",
        "![从站1 .O/.N框架 moving base RTK轨迹](../figures/map_validation/从站1_O_N框架moving_base_RTK轨迹_map_validation.png)",
        "",
        "#### 从站2 .O/.N框架 moving base RTK轨迹",
        "![从站2 .O/.N框架 moving base RTK轨迹](../figures/map_validation/从站2_O_N框架moving_base_RTK轨迹_map_validation.png)",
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
        "2. 主站 `.O/.N` single 轨迹提供的是三辆车统一绝对坐标框架；从站轨迹精度评价中必须同时考虑主站绝对框架误差和从站相对基线误差。",
        "3. 从站1的轨迹贴合和 moving base 相对基线水平均优于从站2。从站2建议作为后续排查重点，包括天线安装、遮挡、多路径、接收机状态、解算参数和数据质量。",
        "4. 本次电子地图约束可以用于水平一致性验证，但不能替代独立三维真值；若要提高结论等级，应补充控制点、全站仪、惯导组合导航或带有效高程的高精地图。",
        "",
    ]
    return "\n".join(lines)


def markdown_to_docx(markdown_path: Path, docx_path: Path) -> None:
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
