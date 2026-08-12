"""试验性比较逐点最近匹配与带连续性约束的图匹配。

维护提示：此脚本用于研究候选线段、地图拓扑、航向和速度惩罚能否减少跳线，
不是正式固定中心线报告入口。修改下列路径、时间窗和算法权重只影响
``outputs/环形道/reports/enhanced_map_matching`` 下的诊断结果。
"""

import heapq
import math
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import (  # noqa: E402
    build_map_segments,
    build_projection,
    filter_time_range,
    fuse_baseline_with_base,
    llh_to_enu_delta,
    load_baseline_solution,
    load_electronic_map,
    load_llh_solution,
    lonlat_to_xy,
    match_trajectory_to_map,
    summarize_map_errors,
)


MAP_DIR = ROOT / "data" / "环形道" / "环形道电子地图"
RESULT_DIR = ROOT / "outputs" / "环形道" / "results"
BASE_SINGLE_POS = RESULT_DIR / "rtk_absolute" / "主站_RTK绝对轨迹.pos"
BASELINE_1 = RESULT_DIR / "主站_从站1_全程_0700_0745_ON.dat"
BASELINE_2 = RESULT_DIR / "主站_从站2_全程_0700_0745_ON.dat"
OUT_DIR = ROOT / "outputs" / "环形道" / "reports" / "enhanced_map_matching"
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


@dataclass(frozen=True)
class Candidate:
    """一个轨迹点在线段上的候选投影及其图拓扑信息，距离单位为米。"""

    segment_id: int
    distance_m: float
    signed_distance_m: float
    t: float
    proj_x: float
    proj_y: float
    proj_lon: float
    proj_lat: float
    offset_m: float
    heading_rad: float
    node_a: int
    node_b: int
    edge_len_m: float


def lane_group(map_piece: str) -> str:
    """将地图文件归为主环线、连接片或其他轨道，供跳线统计。"""
    if map_piece in MAIN_LOOP_PIECES:
        return "闭合主行车线"
    if map_piece in CONNECTOR_PIECES:
        return "道岔/短连接片"
    return "相邻行车线/其他轨道片"


def build_graph(segments, snap_tolerance_m: float = 3.0):
    """把距离不超过容差的线段端点吸附为节点，建立无向加权图。"""
    nodes: list[tuple[float, float]] = []

    def node_for(x: float, y: float) -> int:
        """返回容差内已有节点，否则创建新节点。"""
        for i, (nx, ny) in enumerate(nodes):
            if math.hypot(x - nx, y - ny) <= snap_tolerance_m:
                return i
        nodes.append((x, y))
        return len(nodes) - 1

    edges: list[list[tuple[int, float]]] = []
    segment_nodes = []
    for segment in segments:
        a = node_for(segment.ax, segment.ay)
        b = node_for(segment.bx, segment.by)
        while len(edges) < len(nodes):
            edges.append([])
        length = math.sqrt(segment.length2)
        edges[a].append((b, length))
        edges[b].append((a, length))
        segment_nodes.append((a, b, length))
    return nodes, edges, segment_nodes


def all_pairs_shortest_paths(edges: list[list[tuple[int, float]]]) -> np.ndarray:
    """对每个地图节点运行 Dijkstra，得到米制最短路矩阵。"""
    n = len(edges)
    dist = np.full((n, n), np.inf, dtype=float)
    for source in range(n):
        dist[source, source] = 0.0
        queue = [(0.0, source)]
        while queue:
            d, node = heapq.heappop(queue)
            if d > dist[source, node]:
                continue
            for nxt, weight in edges[node]:
                nd = d + weight
                if nd < dist[source, nxt]:
                    dist[source, nxt] = nd
                    heapq.heappush(queue, (nd, nxt))
    return dist


def candidate_transition_distance(a: Candidate, b: Candidate, node_dist: np.ndarray) -> float:
    """计算两个段内候选点经地图拓扑连接的最短沿线距离。"""
    direct = abs(a.offset_m - b.offset_m) if a.segment_id == b.segment_id else np.inf
    a_to = [(a.node_a, a.offset_m), (a.node_b, a.edge_len_m - a.offset_m)]
    b_from = [(b.node_a, b.offset_m), (b.node_b, b.edge_len_m - b.offset_m)]
    best = direct
    for node_a, offset_a in a_to:
        for node_b, offset_b in b_from:
            d = node_dist[node_a, node_b]
            if math.isfinite(d):
                best = min(best, offset_a + d + offset_b)
    return best


def angle_diff_abs(a: float, b: float) -> float:
    """计算无方向线段的最小夹角，因此相反朝向视为同一条线。"""
    diff = abs((a - b + math.pi) % (2.0 * math.pi) - math.pi)
    return min(diff, abs(math.pi - diff))


def build_candidates(px, py, segments, segment_nodes, k: int = 10, candidate_margin_m: float = 18.0):
    """为每个轨迹点保留距最近候选不超过 margin 的前 k 个线段投影。"""
    all_candidates: list[list[Candidate]] = []
    for point_x, point_y in zip(px, py):
        row = []
        for segment_id, segment in enumerate(segments):
            t = ((point_x - segment.ax) * segment.dx + (point_y - segment.ay) * segment.dy) / segment.length2
            t = min(1.0, max(0.0, float(t)))
            proj_x = segment.ax + t * segment.dx
            proj_y = segment.ay + t * segment.dy
            residual_x = point_x - proj_x
            residual_y = point_y - proj_y
            distance = math.hypot(residual_x, residual_y)
            signed_distance = (segment.dx * (point_y - segment.ay) - segment.dy * (point_x - segment.ax)) / math.sqrt(
                segment.length2
            )
            node_a, node_b, edge_len = segment_nodes[segment_id]
            row.append(
                Candidate(
                    segment_id=segment_id,
                    distance_m=distance,
                    signed_distance_m=signed_distance,
                    t=t,
                    proj_x=proj_x,
                    proj_y=proj_y,
                    proj_lon=segment.start_lon + t * (segment.end_lon - segment.start_lon),
                    proj_lat=segment.start_lat + t * (segment.end_lat - segment.start_lat),
                    offset_m=t * edge_len,
                    heading_rad=math.atan2(segment.dy, segment.dx),
                    node_a=node_a,
                    node_b=node_b,
                    edge_len_m=edge_len,
                )
            )
        row.sort(key=lambda c: c.distance_m)
        nearest = row[0].distance_m
        filtered = [c for c in row if c.distance_m <= nearest + candidate_margin_m][:k]
        all_candidates.append(filtered)
    return all_candidates


def enhanced_match_trajectory_to_map(
    label: str,
    trajectory: pd.DataFrame,
    pieces,
    *,
    snap_tolerance_m: float = 3.0,
    k: int = 10,
    sigma_obs_m: float = 1.0,
    sigma_transition_m: float = 12.0,
    sigma_heading_deg: float = 45.0,
    max_speed_mps: float = 45.0,
) -> pd.DataFrame:
    """用动态规划选择整条轨迹总代价最低的候选序列。

    代价由点线距离、地图步长与实测步长差、航向差、超速和不连通惩罚组成。
    ``sigma_*`` 控制各项尺度，``max_speed_mps`` 单位为 m/s；这些是试验权重。
    """
    projection = build_projection(trajectory, pieces)
    segments = build_map_segments(pieces, projection)
    _, graph_edges, segment_nodes = build_graph(segments, snap_tolerance_m=snap_tolerance_m)
    node_dist = all_pairs_shortest_paths(graph_edges)
    px, py = lonlat_to_xy(trajectory["lon"].to_numpy(), trajectory["lat"].to_numpy(), projection)
    candidates = build_candidates(px, py, segments, segment_nodes, k=k)

    times = list(trajectory.index)
    sigma_heading = math.radians(sigma_heading_deg)
    costs = [np.full(len(candidates[0]), np.inf, dtype=float)]
    back: list[np.ndarray] = []
    for j, cand in enumerate(candidates[0]):
        costs[0][j] = (cand.distance_m / sigma_obs_m) ** 2

    raw_steps = np.hypot(np.diff(px), np.diff(py))
    raw_headings = np.arctan2(np.diff(py), np.diff(px))
    for i in range(1, len(candidates)):
        prev = candidates[i - 1]
        curr = candidates[i]
        row_cost = np.full(len(curr), np.inf, dtype=float)
        row_back = np.full(len(curr), -1, dtype=int)
        dt = max((times[i] - times[i - 1]).total_seconds(), 1e-3)
        raw_step = float(raw_steps[i - 1])
        raw_heading = float(raw_headings[i - 1])
        for j, cand in enumerate(curr):
            obs_cost = (cand.distance_m / sigma_obs_m) ** 2
            heading_cost = 0.0
            if raw_step > 0.5:
                heading_cost = (angle_diff_abs(cand.heading_rad, raw_heading) / sigma_heading) ** 2
            for pidx, pcand in enumerate(prev):
                map_step = candidate_transition_distance(pcand, cand, node_dist)
                if not math.isfinite(map_step):
                    map_step = math.hypot(cand.proj_x - pcand.proj_x, cand.proj_y - pcand.proj_y)
                    disconnected_cost = 400.0
                else:
                    disconnected_cost = 0.0
                transition_cost = ((map_step - raw_step) / sigma_transition_m) ** 2
                speed = map_step / dt
                speed_cost = ((max(0.0, speed - max_speed_mps)) / 10.0) ** 2
                total = costs[-1][pidx] + obs_cost + transition_cost + heading_cost + speed_cost + disconnected_cost
                if total < row_cost[j]:
                    row_cost[j] = total
                    row_back[j] = pidx
        costs.append(row_cost)
        back.append(row_back)

    selected = [int(np.argmin(costs[-1]))]
    for i in range(len(back) - 1, -1, -1):
        selected.append(int(back[i][selected[-1]]))
    selected.reverse()

    rows = []
    for timestamp, row, cand_idx, raw_x, raw_y in zip(times, trajectory.itertuples(), selected, px, py):
        cand = candidates[len(rows)][cand_idx]
        segment = segments[cand.segment_id]
        rows.append(
            {
                "time": timestamp,
                "lat": float(getattr(row, "lat")),
                "lon": float(getattr(row, "lon")),
                "h": float(getattr(row, "h")) if hasattr(row, "h") and pd.notna(getattr(row, "h")) else np.nan,
                "Q": int(getattr(row, "Q")) if hasattr(row, "Q") and pd.notna(getattr(row, "Q")) else np.nan,
                "ns": int(getattr(row, "ns")) if hasattr(row, "ns") and pd.notna(getattr(row, "ns")) else np.nan,
                "distance_m": float(cand.distance_m),
                "signed_distance_m": float(cand.signed_distance_m),
                "map_piece": segment.piece,
                "lane_group": lane_group(segment.piece),
                "map_segment_index": int(segment.segment_index),
                "segment_fraction": float(cand.t),
                "proj_lon": float(cand.proj_lon),
                "proj_lat": float(cand.proj_lat),
                "proj_x": float(cand.proj_x),
                "proj_y": float(cand.proj_y),
                "raw_x": float(raw_x),
                "raw_y": float(raw_y),
            }
        )
    matched = pd.DataFrame(rows).set_index("time")
    matched["label"] = label
    return matched


def continuity_metrics(matched: pd.DataFrame) -> dict:
    """统计地图片段/车道组切换以及投影步长、速度的连续性。"""
    dx = matched["proj_x"].diff()
    dy = matched["proj_y"].diff()
    dt = matched.index.to_series().diff().dt.total_seconds().replace(0, np.nan)
    step = np.hypot(dx, dy)
    speed = step / dt
    piece_switches = int((matched["map_piece"] != matched["map_piece"].shift()).sum() - 1)
    lane_switches = int((matched["lane_group"] != matched["lane_group"].shift()).sum() - 1)
    return {
        "piece_switches": max(0, piece_switches),
        "lane_group_switches": max(0, lane_switches),
        "proj_step_mean_m": float(step.dropna().mean()),
        "proj_step_p95_m": float(np.percentile(step.dropna(), 95)),
        "proj_step_max_m": float(step.dropna().max()),
        "proj_speed_p95_mps": float(np.percentile(speed.dropna(), 95)),
        "proj_speed_max_mps": float(speed.dropna().max()),
        "speed_over_45mps_epochs": int((speed > 45.0).sum()),
    }


def add_xy_to_nearest(matched: pd.DataFrame, pieces, trajectory: pd.DataFrame) -> pd.DataFrame:
    """给逐点最近匹配补充与增强算法一致的局部 XY 和车道组字段。"""
    projection = build_projection(trajectory, pieces)
    proj_x, proj_y = lonlat_to_xy(matched["proj_lon"].to_numpy(), matched["proj_lat"].to_numpy(), projection)
    raw_x, raw_y = lonlat_to_xy(matched["lon"].to_numpy(), matched["lat"].to_numpy(), projection)
    out = matched.copy()
    out["proj_x"] = proj_x
    out["proj_y"] = proj_y
    out["raw_x"] = raw_x
    out["raw_y"] = raw_y
    out["lane_group"] = out["map_piece"].map(lane_group)
    return out


def write_csv(path: Path, df: pd.DataFrame) -> None:
    """格式化时间到毫秒并覆盖写出 UTF-8 BOM CSV。"""
    out = df.reset_index()
    if "time" not in out.columns:
        out = out.rename(columns={out.columns[0]: "time"})
    out["time"] = pd.to_datetime(out["time"]).dt.strftime("%Y-%m-%d %H:%M:%S.%f").str[:-3]
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, index=False, encoding="utf-8-sig")


def build_trajectories():
    """由主站 single LLH 与两条 RTK baseline 构造三车试验轨迹。"""
    base_frame = filter_time_range(load_llh_solution(BASE_SINGLE_POS, status_filter="single"), START, END)
    baselines = {
        "从站1": filter_time_range(load_baseline_solution(BASELINE_1, status_filter="rtk"), START, END),
        "从站2": filter_time_range(load_baseline_solution(BASELINE_2, status_filter="rtk"), START, END),
    }
    return {
        "主站 O_N single轨迹": base_frame,
        "从站1 O_N框架moving_base_RTK轨迹": fuse_baseline_with_base(baselines["从站1"], base_frame),
        "从站2 O_N框架moving_base_RTK轨迹": fuse_baseline_with_base(baselines["从站2"], base_frame),
    }


def main() -> int:
    """运行最近/增强匹配对照并写出逐历元和汇总 CSV。"""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    pieces = load_electronic_map(MAP_DIR)
    trajectories = build_trajectories()
    summaries = []
    for label, trajectory in trajectories.items():
        trajectory = filter_time_range(trajectory, START, END)
        nearest = add_xy_to_nearest(match_trajectory_to_map(trajectory, pieces), pieces, trajectory)
        enhanced = enhanced_match_trajectory_to_map(label, trajectory, pieces)

        write_csv(OUT_DIR / f"{label}_nearest_matched.csv", nearest)
        write_csv(OUT_DIR / f"{label}_enhanced_matched.csv", enhanced)

        nearest_summary = summarize_map_errors(label, nearest)
        enhanced_summary = summarize_map_errors(label, enhanced)
        nearest_cont = continuity_metrics(nearest)
        enhanced_cont = continuity_metrics(enhanced)
        summaries.append(
            {
                "label": label,
                "epochs": nearest_summary["epochs"],
                "nearest_rmse_m": nearest_summary["rmse_m"],
                "enhanced_rmse_m": enhanced_summary["rmse_m"],
                "rmse_delta_m": enhanced_summary["rmse_m"] - nearest_summary["rmse_m"],
                "nearest_mean_m": nearest_summary["mean_m"],
                "enhanced_mean_m": enhanced_summary["mean_m"],
                "mean_delta_m": enhanced_summary["mean_m"] - nearest_summary["mean_m"],
                "nearest_p95_m": nearest_summary["p95_m"],
                "enhanced_p95_m": enhanced_summary["p95_m"],
                "p95_delta_m": enhanced_summary["p95_m"] - nearest_summary["p95_m"],
                "nearest_piece_switches": nearest_cont["piece_switches"],
                "enhanced_piece_switches": enhanced_cont["piece_switches"],
                "piece_switch_reduction_percent": (
                    (nearest_cont["piece_switches"] - enhanced_cont["piece_switches"])
                    / nearest_cont["piece_switches"]
                    * 100.0
                    if nearest_cont["piece_switches"]
                    else 0.0
                ),
                "nearest_lane_group_switches": nearest_cont["lane_group_switches"],
                "enhanced_lane_group_switches": enhanced_cont["lane_group_switches"],
                "lane_switch_reduction_percent": (
                    (nearest_cont["lane_group_switches"] - enhanced_cont["lane_group_switches"])
                    / nearest_cont["lane_group_switches"]
                    * 100.0
                    if nearest_cont["lane_group_switches"]
                    else 0.0
                ),
                "nearest_speed_over_45mps_epochs": nearest_cont["speed_over_45mps_epochs"],
                "enhanced_speed_over_45mps_epochs": enhanced_cont["speed_over_45mps_epochs"],
                "nearest_proj_speed_max_mps": nearest_cont["proj_speed_max_mps"],
                "enhanced_proj_speed_max_mps": enhanced_cont["proj_speed_max_mps"],
            }
        )

    summary = pd.DataFrame(summaries)
    summary.to_csv(OUT_DIR / "enhanced_map_matching_comparison_summary.csv", index=False, encoding="utf-8-sig")
    print(summary.to_string(index=False))
    print(f"summary: {OUT_DIR / 'enhanced_map_matching_comparison_summary.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
