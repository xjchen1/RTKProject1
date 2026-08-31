"""试验性联合估计三车沿轨位置、moving-base 向量和安装杆臂。

关键算法索引：
1. 轨道状态：主站和从站状态不再是自由空间 LLH，而是闭合中心线里程 `s_b`、`s_r`。
2. 天线杆臂：moving-base 约束使用 `r(s_r)+R_r*l_r-r(s_b)-R_b*l_b`。
3. 弱绝对先验：主站 Single 约束主站天线点 `r(s_b)+R_b*l_b`，不再硬拼接生成从站绝对轨迹。
4. 联合匹配：在主站候选里程窗口内搜索，使天线相位中心基线最接近 moving-base E/N。

维护提示：这是研究原型，不是正式报告入口。常用调整区为时间窗、路径以及
``BASE_PRIOR_WINDOW_M``（搜索半窗）、``SEARCH_STEP_M``（网格步长）、
``BASE_PRIOR_SIGMA_M``（弱先验尺度）和 ``CONTINUITY_WEIGHT``。窗口越大越能
摆脱 single 轨迹硬锚定，但闭环歧义和计算量也越大。
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import (  # noqa: E402
    filter_time_range,
    load_baseline_solution,
    load_electronic_map,
    load_llh_solution,
    lonlat_to_xy,
)
from generate_环形道_single_base_report import build_main_loop, project_to_loop  # noqa: E402


START = "2026-04-16 07:11:31"
END = "2026-04-16 07:45:00"

MAP_DIR = ROOT / "data" / "环形道" / "环形道电子地图"
RESULT_DIR = ROOT / "outputs" / "环形道" / "results"
BASE_SINGLE_POS = RESULT_DIR / "rtk_absolute" / "主站_RTK绝对轨迹.pos"
BASELINE_FILES = {
    "从站1": RESULT_DIR / "主站_从站1_全程_0700_0745_ON.dat",
    "从站2": RESULT_DIR / "主站_从站2_全程_0700_0745_ON.dat",
}
OUTPUT_DIR = ROOT / "outputs" / "环形道" / "reports" / "joint_track_position"
FIGURE_DIR = ROOT / "outputs" / "环形道" / "figures" / "joint_track_position"

# 主站 Single 只作为弱先验。窗口太小会重新变成硬锚点；窗口太大会增加闭合环歧义。
BASE_PRIOR_WINDOW_M = 500.0
SEARCH_STEP_M = 2.0
BASE_PRIOR_SIGMA_M = 80.0
CONTINUITY_WEIGHT = 0.0025

# 没有实测安装信息时，先跑无杆臂基准；随后用两条基线共同估计一个
# `l_b ~= l_r = l` 的二维等效杆臂，作为“同安装方式”的工程近似。
ZERO_LEVER_ARM_2D_M = np.array([0.0, 0.0], dtype=float)


def main() -> int:
    """执行无杆臂基准、共同杆臂估计、修正重算和全部诊断输出。"""
    configure_matplotlib()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    FIGURE_DIR.mkdir(parents=True, exist_ok=True)
    map_pieces = load_electronic_map(MAP_DIR)
    loop = build_main_loop(map_pieces)
    base_single = filter_time_range(load_llh_solution(BASE_SINGLE_POS, status_filter="single"), START, END)
    base_prior = base_single_prior(loop, base_single)

    zero_results = {}
    baselines = {}
    for rover, baseline_path in BASELINE_FILES.items():
        baseline = filter_time_range(load_baseline_solution(baseline_path, status_filter="rtk"), START, END)
        baselines[rover] = baseline
        result = estimate_joint_track_positions(
            loop,
            base_prior,
            baseline,
            base_lever_arm_2d_m=ZERO_LEVER_ARM_2D_M,
            rover_lever_arm_2d_m=ZERO_LEVER_ARM_2D_M,
        )
        zero_results[rover] = result
        result.to_csv(OUTPUT_DIR / f"主站_{rover}_联合线路位置估计_无杆臂基准.csv", encoding="utf-8-sig")

    common_lever = estimate_common_same_installation_lever(loop, zero_results.values())

    summary_rows = []
    for rover, result in zero_results.items():
        summary_rows.append(summary_row(f"主站-{rover}", "无杆臂基准", ZERO_LEVER_ARM_2D_M, ZERO_LEVER_ARM_2D_M, result))

    same_installation_results = {}
    for rover, baseline in baselines.items():
        result = estimate_joint_track_positions(
            loop,
            base_prior,
            baseline,
            base_lever_arm_2d_m=common_lever,
            rover_lever_arm_2d_m=common_lever,
        )
        same_installation_results[rover] = result
        result.to_csv(OUTPUT_DIR / f"主站_{rover}_联合线路位置估计_同安装杆臂估计.csv", encoding="utf-8-sig")
        summary_rows.append(summary_row(f"主站-{rover}", "同安装杆臂估计", common_lever, common_lever, result))

    summary = pd.DataFrame(summary_rows)
    summary.to_csv(
        OUTPUT_DIR / "环形道_正式运动段_joint_track_position_lever_arm_summary.csv",
        index=False,
        encoding="utf-8-sig",
    )
    detail_summary = build_lac_mb_jmm_outputs(loop, same_installation_results)
    detail_summary.to_csv(
        OUTPUT_DIR / "环形道_正式运动段_LAC-MB-JMM_图表统计摘要.csv",
        index=False,
        encoding="utf-8-sig",
    )
    print(summary.to_string(index=False))
    print(detail_summary.to_string(index=False))
    return 0


def configure_matplotlib() -> None:
    """配置中文字体、负号和 ggplot 样式。"""
    plt.rcParams["font.sans-serif"] = ["Arial Unicode MS", "SimHei"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.style.use("ggplot")


def base_single_prior(loop: dict, base_single: pd.DataFrame) -> pd.DataFrame:
    """Project base Single antenna positions and keep their local EN coordinates."""
    station, _, _, _ = project_to_loop(
        loop,
        base_single["lon"].to_numpy(),
        base_single["lat"].to_numpy(),
    )
    continuous = unwrap_station(station, station[0], loop["length"])
    x, y = lonlat_to_xy(base_single["lon"].to_numpy(), base_single["lat"].to_numpy(), loop["projection"])
    return pd.DataFrame(
        {
            "base_single_station_m": continuous,
            "base_single_ant_x_m": x,
            "base_single_ant_y_m": y,
        },
        index=base_single.index,
    )


def estimate_joint_track_positions(
    loop: dict,
    base_prior: pd.DataFrame,
    baseline: pd.DataFrame,
    *,
    base_lever_arm_2d_m: np.ndarray,
    rover_lever_arm_2d_m: np.ndarray,
) -> pd.DataFrame:
    """Estimate `(s_base, s_rover)` from moving-base E/N and a weak base station prior.

    For a candidate base station `s_b`, the moving-base vector predicts rover XY:

        target_ant = r(s_b) + R_b*l_b + [E_mb, N_mb]

    The rover station `s_r` is the closest point on the lever-arm offset loop to
    that antenna target.
    We choose the candidate with minimum vector residual plus a weak prior penalty.
    """
    aligned = baseline.join(base_prior, how="inner")
    if aligned.empty:
        raise ValueError("no aligned epochs between baseline and base Single station")

    offsets = np.arange(-BASE_PRIOR_WINDOW_M, BASE_PRIOR_WINDOW_M + SEARCH_STEP_M, SEARCH_STEP_M)
    records = []
    previous_base_station = None
    previous_rover_station = None

    for timestamp, row in aligned.iterrows():
        prior_station = float(row["base_single_station_m"])
        candidate_base_station = prior_station + offsets
        base_ref_x, base_ref_y = xy_at_station(loop, candidate_base_station)
        base_ant_x, base_ant_y = xy_at_station_with_lever(loop, candidate_base_station, base_lever_arm_2d_m)
        target_ant_x = base_ant_x + float(row["e"])
        target_ant_y = base_ant_y + float(row["n"])
        rover_station_mod, rover_ant_x, rover_ant_y, residual_m = project_xy_to_offset_loop(
            loop,
            target_ant_x,
            target_ant_y,
            rover_lever_arm_2d_m,
        )

        if previous_rover_station is None:
            rover_station = station_near(rover_station_mod, prior_station, loop["length"])
        else:
            rover_station = station_near(rover_station_mod, previous_rover_station, loop["length"])

        # Keep the base station continuous too. The candidates are centered on the
        # unwrapped Single prior, but this protects the loop boundary case.
        if previous_base_station is not None:
            candidate_base_station = station_near(candidate_base_station % loop["length"], previous_base_station, loop["length"])

        single_residual_m = np.hypot(
            base_ant_x - float(row["base_single_ant_x_m"]),
            base_ant_y - float(row["base_single_ant_y_m"]),
        )
        prior_penalty_m2 = (single_residual_m / BASE_PRIOR_SIGMA_M) ** 2
        continuity_penalty_m2 = 0.0
        if previous_base_station is not None:
            continuity_penalty_m2 = CONTINUITY_WEIGHT * (
                (candidate_base_station - previous_base_station) ** 2
                + (rover_station - previous_rover_station) ** 2
            )
        cost = residual_m**2 + prior_penalty_m2 + continuity_penalty_m2
        best_index = int(np.argmin(cost))

        chosen_base_station = float(candidate_base_station[best_index])
        chosen_rover_station = float(rover_station[best_index])
        chosen_base_ref_x = float(base_ref_x[best_index])
        chosen_base_ref_y = float(base_ref_y[best_index])
        chosen_base_ant_x = float(base_ant_x[best_index])
        chosen_base_ant_y = float(base_ant_y[best_index])
        chosen_rover_ref_x, chosen_rover_ref_y = xy_at_station(loop, np.asarray([chosen_rover_station]))
        chosen_rover_ref_x = float(chosen_rover_ref_x[0])
        chosen_rover_ref_y = float(chosen_rover_ref_y[0])
        chosen_rover_ant_x = float(rover_ant_x[best_index])
        chosen_rover_ant_y = float(rover_ant_y[best_index])
        map_ref_e = chosen_rover_ref_x - chosen_base_ref_x
        map_ref_n = chosen_rover_ref_y - chosen_base_ref_y
        map_ant_e = chosen_rover_ant_x - chosen_base_ant_x
        map_ant_n = chosen_rover_ant_y - chosen_base_ant_y
        residual_e = map_ant_e - float(row["e"])
        residual_n = map_ant_n - float(row["n"])

        previous_base_station = chosen_base_station
        previous_rover_station = chosen_rover_station
        records.append(
            {
                "time": timestamp,
                "base_single_station_m": prior_station,
                "joint_base_station_m": chosen_base_station,
                "joint_rover_station_m": chosen_rover_station,
                "base_station_offset_from_single_m": chosen_base_station - prior_station,
                "base_single_ant_residual_m": float(single_residual_m[best_index]),
                "along_track_delta_m": chosen_rover_station - chosen_base_station,
                "base_lever_long_m": float(base_lever_arm_2d_m[0]),
                "base_lever_lat_m": float(base_lever_arm_2d_m[1]),
                "rover_lever_long_m": float(rover_lever_arm_2d_m[0]),
                "rover_lever_lat_m": float(rover_lever_arm_2d_m[1]),
                "moving_base_e_m": float(row["e"]),
                "moving_base_n_m": float(row["n"]),
                "map_reference_vector_e_m": map_ref_e,
                "map_reference_vector_n_m": map_ref_n,
                "map_antenna_vector_e_m": map_ant_e,
                "map_antenna_vector_n_m": map_ant_n,
                "vector_residual_e_m": residual_e,
                "vector_residual_n_m": residual_n,
                "vector_residual_norm_m": math.hypot(residual_e, residual_n),
                "Q": int(row["Q"]) if pd.notna(row.get("Q")) else np.nan,
                "ns": int(row["ns"]) if pd.notna(row.get("ns")) else np.nan,
            }
        )

    return pd.DataFrame.from_records(records).set_index("time")


def xy_at_station(loop: dict, station_m: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Interpolate loop XY at one or more unwrapped station coordinates."""
    station_mod = np.asarray(station_m, dtype=float) % loop["length"]
    index = np.searchsorted(loop["cumulative"], station_mod, side="right") - 1
    index = np.clip(index, 0, len(loop["seg_len"]) - 1)
    seg_len = np.maximum(loop["seg_len"][index], 1e-9)
    fraction = (station_mod - loop["cumulative"][index]) / seg_len
    x = loop["x"][index] + fraction * (loop["x"][index + 1] - loop["x"][index])
    y = loop["y"][index] + fraction * (loop["y"][index + 1] - loop["y"][index])
    return x, y


def tangent_and_left_normal_at_station(loop: dict, station_m: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return centerline tangent and left-normal unit vectors at station coordinates."""
    station_mod = np.asarray(station_m, dtype=float) % loop["length"]
    index = np.searchsorted(loop["cumulative"], station_mod, side="right") - 1
    index = np.clip(index, 0, len(loop["seg_len"]) - 1)
    seg_len = np.maximum(loop["seg_len"][index], 1e-9)
    tx = (loop["x"][index + 1] - loop["x"][index]) / seg_len
    ty = (loop["y"][index + 1] - loop["y"][index]) / seg_len
    nx = -ty
    ny = tx
    return tx, ty, nx, ny


def xy_at_station_with_lever(loop: dict, station_m: np.ndarray, lever_arm_2d_m: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Interpolate reference XY and add `R(psi) * [long, lat]` in local EN."""
    x, y = xy_at_station(loop, station_m)
    tx, ty, nx, ny = tangent_and_left_normal_at_station(loop, station_m)
    long_m = float(lever_arm_2d_m[0])
    lat_m = float(lever_arm_2d_m[1])
    return x + long_m * tx + lat_m * nx, y + long_m * ty + lat_m * ny


def project_xy_to_loop(loop: dict, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Project local XY points to the closest segment on the closed loop."""
    return project_xy_to_offset_loop(loop, x, y, ZERO_LEVER_ARM_2D_M)


def project_xy_to_offset_loop(
    loop: dict,
    x: np.ndarray,
    y: np.ndarray,
    lever_arm_2d_m: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Project local XY points to the closest segment of the lever-arm offset loop."""
    best_distance2 = np.full(len(x), np.inf)
    best_station = np.zeros(len(x), dtype=float)
    best_x = np.zeros(len(x), dtype=float)
    best_y = np.zeros(len(x), dtype=float)
    long_m = float(lever_arm_2d_m[0])
    lat_m = float(lever_arm_2d_m[1])

    for segment_index, segment_length in enumerate(loop["seg_len"]):
        if segment_length <= 1e-12:
            continue
        tx = (loop["x"][segment_index + 1] - loop["x"][segment_index]) / segment_length
        ty = (loop["y"][segment_index + 1] - loop["y"][segment_index]) / segment_length
        nx = -ty
        ny = tx
        lever_x = long_m * tx + lat_m * nx
        lever_y = long_m * ty + lat_m * ny
        ax = loop["x"][segment_index] + lever_x
        ay = loop["y"][segment_index] + lever_y
        bx = loop["x"][segment_index + 1] + lever_x
        by = loop["y"][segment_index + 1] + lever_y
        dx = bx - ax
        dy = by - ay
        length2 = max(dx * dx + dy * dy, 1e-12)
        fraction = np.clip(((x - ax) * dx + (y - ay) * dy) / length2, 0.0, 1.0)
        px = ax + fraction * dx
        py = ay + fraction * dy
        distance2 = (x - px) ** 2 + (y - py) ** 2
        update = distance2 < best_distance2
        best_distance2[update] = distance2[update]
        best_station[update] = loop["cumulative"][segment_index] + fraction[update] * segment_length
        best_x[update] = px[update]
        best_y[update] = py[update]

    return best_station, best_x, best_y, np.sqrt(best_distance2)


def estimate_common_same_installation_lever(loop: dict, results: list[pd.DataFrame]) -> np.ndarray:
    """Estimate one shared `l_b ~= l_r = l` from no-lever residuals with fixed stations."""
    design_rows = []
    target_rows = []
    for result in results:
        base_station = result["joint_base_station_m"].to_numpy(dtype=float)
        rover_station = result["joint_rover_station_m"].to_numpy(dtype=float)
        residual_e = result["vector_residual_e_m"].to_numpy(dtype=float)
        residual_n = result["vector_residual_n_m"].to_numpy(dtype=float)
        btx, bty, bnx, bny = tangent_and_left_normal_at_station(loop, base_station)
        rtx, rty, rnx, rny = tangent_and_left_normal_at_station(loop, rover_station)
        design_rows.append(np.column_stack([rtx - btx, rnx - bnx]))
        design_rows.append(np.column_stack([rty - bty, rny - bny]))
        target_rows.append(-residual_e)
        target_rows.append(-residual_n)

    design = np.vstack(design_rows)
    target = np.concatenate(target_rows)
    lever, *_ = np.linalg.lstsq(design, target, rcond=None)
    return lever.astype(float)


def unwrap_station(station: np.ndarray, origin_station: float, loop_length: float) -> np.ndarray:
    """Unwrap modulo loop stations into a continuous series around `origin_station`."""
    station = np.asarray(station, dtype=float)
    initial = ((station[0] - origin_station + loop_length / 2.0) % loop_length) - loop_length / 2.0
    if len(station) == 1:
        return np.asarray([initial])
    delta = np.diff(station)
    delta = ((delta + loop_length / 2.0) % loop_length) - loop_length / 2.0
    return origin_station + initial + np.concatenate([[0.0], np.cumsum(delta)])


def station_near(station_mod: np.ndarray, reference_station: float, loop_length: float) -> np.ndarray:
    """Return equivalent unwrapped stations closest to a reference station."""
    return reference_station + ((station_mod - reference_station + loop_length / 2.0) % loop_length) - loop_length / 2.0


def summary_row(
    label: str,
    model: str,
    base_lever_arm_2d_m: np.ndarray,
    rover_lever_arm_2d_m: np.ndarray,
    result: pd.DataFrame,
) -> dict:
    """汇总某组模型的杆臂、向量残差、single 先验偏移和 Q 状态。"""
    residual = result["vector_residual_norm_m"].dropna()
    offset = result["base_station_offset_from_single_m"].dropna().abs()
    single_residual = result["base_single_ant_residual_m"].dropna()
    return {
        "对象": label,
        "模型": model,
        "主站杆臂_long_m": float(base_lever_arm_2d_m[0]),
        "主站杆臂_lat_m": float(base_lever_arm_2d_m[1]),
        "从站杆臂_long_m": float(rover_lever_arm_2d_m[0]),
        "从站杆臂_lat_m": float(rover_lever_arm_2d_m[1]),
        "历元数": int(len(result)),
        "基线向量残差Mean_m": float(residual.mean()),
        "基线向量残差RMSE_m": float(math.sqrt(float(np.mean(residual.to_numpy() ** 2)))),
        "基线向量残差P95_m": float(np.percentile(residual, 95)),
        "基线向量残差Max_m": float(residual.max()),
        "主站里程相对Single偏移MeanAbs_m": float(offset.mean()),
        "主站里程相对Single偏移P95_m": float(np.percentile(offset, 95)),
        "主站Single天线点残差RMSE_m": float(math.sqrt(float(np.mean(single_residual.to_numpy() ** 2)))),
        "主站Single天线点残差P95_m": float(np.percentile(single_residual, 95)),
        "Fix率_%": float((result["Q"] == 1).sum() / result["Q"].notna().sum() * 100.0),
        "Float率_%": float((result["Q"] == 2).sum() / result["Q"].notna().sum() * 100.0),
    }


def build_lac_mb_jmm_outputs(loop: dict, results: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Generate figures and additional metrics for the named new map-matching method."""
    enhanced = {rover: add_joint_plot_metrics(loop, result.copy()) for rover, result in results.items()}
    for rover, result in enhanced.items():
        result.to_csv(
            OUTPUT_DIR / f"主站_{rover}_LAC-MB-JMM_逐历元图表指标.csv",
            encoding="utf-8-sig",
        )

    plot_lac_mb_jmm_spatial_map(loop, enhanced)
    plot_lac_mb_jmm_baseline_time(enhanced)
    plot_lac_mb_jmm_length_speed_time(enhanced)
    plot_lac_mb_jmm_length_error_speed(enhanced)
    plot_lac_mb_jmm_residual_components(enhanced)
    plot_lac_mb_jmm_residual_distribution(enhanced)
    plot_lac_mb_jmm_along_track_delta(enhanced)

    rows = []
    for rover, result in enhanced.items():
        rows.append(lac_mb_jmm_summary_row(f"主站-{rover}", result))
    return pd.DataFrame(rows)


def add_joint_plot_metrics(loop: dict, result: pd.DataFrame) -> pd.DataFrame:
    """补充估计位置、三类长度、沿线速度和长度变化率等绘图字段。"""
    result.index = pd.to_datetime(result.index)
    dt_s = result.index.to_series().diff().dt.total_seconds()
    base_x, base_y = xy_at_station(loop, result["joint_base_station_m"].to_numpy(dtype=float))
    rover_x, rover_y = xy_at_station(loop, result["joint_rover_station_m"].to_numpy(dtype=float))
    result["joint_base_x_m"] = base_x
    result["joint_base_y_m"] = base_y
    result["joint_rover_x_m"] = rover_x
    result["joint_rover_y_m"] = rover_y
    result["rtk_horizontal_length_m"] = np.hypot(result["moving_base_e_m"], result["moving_base_n_m"])
    result["lac_mb_jmm_antenna_length_m"] = np.hypot(
        result["map_antenna_vector_e_m"],
        result["map_antenna_vector_n_m"],
    )
    result["lac_mb_jmm_reference_length_m"] = np.hypot(
        result["map_reference_vector_e_m"],
        result["map_reference_vector_n_m"],
    )
    result["rtk_minus_lac_mb_jmm_length_m"] = result["rtk_horizontal_length_m"] - result["lac_mb_jmm_antenna_length_m"]
    result["base_joint_speed_kmh"] = speed_from_station(result["joint_base_station_m"], dt_s)
    result["rover_joint_speed_kmh"] = speed_from_station(result["joint_rover_station_m"], dt_s)
    result["relative_along_track_speed_kmh"] = speed_from_station(result["along_track_delta_m"], dt_s, signed=True)
    result["antenna_length_rate_mps"] = result["lac_mb_jmm_antenna_length_m"].diff() / dt_s
    result.loc[(dt_s <= 0.0) | (dt_s > 2.0), ["base_joint_speed_kmh", "rover_joint_speed_kmh", "relative_along_track_speed_kmh", "antenna_length_rate_mps"]] = np.nan
    return result


def speed_from_station(station: pd.Series, dt_s: pd.Series, *, signed: bool = False) -> pd.Series:
    """用里程差除时间差计算 km/h；默认取绝对速度，可保留符号。"""
    speed_mps = station.diff() / dt_s
    if not signed:
        speed_mps = speed_mps.abs()
    return speed_mps * 3.6


def lac_mb_jmm_summary_row(label: str, result: pd.DataFrame) -> dict:
    """汇总 LAC-MB-JMM 长度差、向量残差和联合速度分位数。"""
    length_error = result["rtk_minus_lac_mb_jmm_length_m"].dropna()
    residual = result["vector_residual_norm_m"].dropna()
    base_speed = result["base_joint_speed_kmh"].dropna()
    rover_speed = result["rover_joint_speed_kmh"].dropna()
    return {
        "对象": label,
        "历元数": int(len(result)),
        "RTK水平基线均值_m": float(result["rtk_horizontal_length_m"].mean()),
        "LAC-MB-JMM天线基线均值_m": float(result["lac_mb_jmm_antenna_length_m"].mean()),
        "长度差Mean_m": float(length_error.mean()),
        "长度差RMSE_m": rmse(length_error),
        "长度差P95_m": percentile(np.abs(length_error), 95),
        "长度差P99_m": percentile(np.abs(length_error), 99),
        "向量残差RMSE_m": rmse(residual),
        "向量残差P95_m": percentile(residual, 95),
        "向量残差P99_m": percentile(residual, 99),
        "向量残差Max_m": float(residual.max()),
        "主站联合速度P95_kmh": percentile(base_speed, 95),
        "从站联合速度P95_kmh": percentile(rover_speed, 95),
    }


def plot_lac_mb_jmm_spatial_map(loop: dict, results: dict[str, pd.DataFrame]) -> None:
    """绘制固定中心线、联合位置和向量残差空间图。"""
    fig, axes = plt.subplots(1, 2, figsize=(14, 6), sharex=True, sharey=True)
    for ax, rover in zip(axes, ["从站1", "从站2"]):
        result = results[rover]
        sample = result.iloc[:: max(1, len(result) // 900)]
        ax.plot(loop["x"], loop["y"], color="#555555", lw=1.2, alpha=0.85, label="固定轨道中心线")
        ax.scatter(
            sample["joint_base_x_m"],
            sample["joint_base_y_m"],
            c=np.linspace(0.0, 1.0, len(sample)),
            cmap="Blues",
            s=10,
            alpha=0.75,
            label="主站联合匹配位置",
        )
        scatter = ax.scatter(
            sample["joint_rover_x_m"],
            sample["joint_rover_y_m"],
            c=sample["vector_residual_norm_m"],
            cmap="viridis",
            s=12,
            alpha=0.8,
            label=f"{rover}联合匹配位置",
        )
        for row_index in np.linspace(0, len(sample) - 1, min(16, len(sample)), dtype=int):
            row = sample.iloc[row_index]
            ax.plot(
                [row["joint_base_x_m"], row["joint_rover_x_m"]],
                [row["joint_base_y_m"], row["joint_rover_y_m"]],
                color="#888888",
                lw=0.55,
                alpha=0.35,
            )
        ax.set_title(f"主站-{rover} LAC-MB-JMM空间联合匹配结果")
        ax.set_xlabel("East (m)")
        ax.set_ylabel("North (m)")
        ax.set_aspect("equal", adjustable="box")
        ax.grid(True, alpha=0.25)
        ax.legend(loc="best")
    cbar = fig.colorbar(scatter, ax=axes.ravel().tolist(), shrink=0.9)
    cbar.set_label("从站向量残差模长 (m)")
    fig.savefig(FIGURE_DIR / "环形道_LAC-MB-JMM_空间联合匹配结果.png", dpi=180)
    plt.close(fig)


def plot_lac_mb_jmm_baseline_time(results: dict[str, pd.DataFrame]) -> None:
    """绘制两组 RTK/模型基线长度及长度差随时间变化。"""
    fig, axes = plt.subplots(4, 1, figsize=(15, 11), sharex=True, gridspec_kw={"height_ratios": [2.0, 1.0, 2.0, 1.0]})
    for i, rover in enumerate(["从站1", "从站2"]):
        result = results[rover]
        ax_len = axes[i * 2]
        ax_err = axes[i * 2 + 1]
        ax_len.plot(result.index, result["rtk_horizontal_length_m"], color="#0057b8", lw=1.2, label="moving-base RTK水平基线长度")
        ax_len.plot(result.index, result["lac_mb_jmm_antenna_length_m"], color="#ff7f0e", lw=1.05, ls="--", label="LAC-MB-JMM天线基线长度")
        ax_len.set_title(f"主站-{rover} LAC-MB-JMM基线长度随时间变化")
        ax_len.set_ylabel("Length (m)")
        ax_len.legend(loc="upper right")
        ax_len.grid(True, alpha=0.25)
        diff = result["rtk_minus_lac_mb_jmm_length_m"]
        ax_err.plot(result.index, diff, color="#2ca02c", lw=0.9, label="长度差：RTK - LAC-MB-JMM")
        ax_err.axhline(0.0, color="black", lw=0.8)
        ax_err.axhline(diff.mean(), color="#d62728", lw=1.0, ls="--", label=f"均值 {diff.mean():.3f} m")
        ax_err.set_ylabel("Diff (m)")
        ax_err.legend(loc="upper right")
        ax_err.grid(True, alpha=0.25)
    axes[-1].set_xlabel("Time (GPST)")
    fig.tight_layout()
    fig.savefig(FIGURE_DIR / "环形道_LAC-MB-JMM_基线长度随时间变化.png", dpi=180)
    plt.close(fig)


def plot_lac_mb_jmm_length_speed_time(results: dict[str, pd.DataFrame]) -> None:
    """绘制模型基线长度与主从站联合速度。"""
    fig, axes = plt.subplots(2, 1, figsize=(15, 8), sharex=True)
    colors = {"从站1": "#0057b8", "从站2": "#ff7f0e"}
    for ax, rover in zip(axes, ["从站1", "从站2"]):
        result = results[rover]
        ax.plot(result.index, result["lac_mb_jmm_antenna_length_m"], color=colors[rover], lw=1.15, label="LAC-MB-JMM天线基线长度")
        ax.set_ylabel("Length (m)")
        ax.set_title(f"主站-{rover} LAC-MB-JMM基线长度与联合匹配速度")
        ax.grid(True, alpha=0.25)
        ax_speed = ax.twinx()
        ax_speed.plot(result.index, result["base_joint_speed_kmh"], color="#2ca02c", lw=0.8, alpha=0.65, label="主站联合速度")
        ax_speed.plot(result.index, result["rover_joint_speed_kmh"], color="#9467bd", lw=0.8, alpha=0.65, label=f"{rover}联合速度")
        ax_speed.set_ylabel("Speed (km/h)")
        lines, labels = ax.get_legend_handles_labels()
        speed_lines, speed_labels = ax_speed.get_legend_handles_labels()
        ax.legend(lines + speed_lines, labels + speed_labels, loc="upper right")
    axes[-1].set_xlabel("Time (GPST)")
    fig.tight_layout()
    fig.savefig(FIGURE_DIR / "环形道_LAC-MB-JMM_基线长度与速度随时间变化.png", dpi=180)
    plt.close(fig)


def plot_lac_mb_jmm_length_error_speed(results: dict[str, pd.DataFrame]) -> None:
    """绘制长度差与主站速度关系，以向量残差着色。"""
    fig, axes = plt.subplots(1, 2, figsize=(14, 5), sharey=True, constrained_layout=True)
    for ax, rover in zip(axes, ["从站1", "从站2"]):
        result = results[rover].dropna(subset=["base_joint_speed_kmh", "rtk_minus_lac_mb_jmm_length_m", "vector_residual_norm_m"])
        scatter = ax.scatter(
            result["base_joint_speed_kmh"],
            result["rtk_minus_lac_mb_jmm_length_m"],
            c=result["vector_residual_norm_m"],
            cmap="viridis",
            s=14,
            alpha=0.75,
            edgecolors="none",
        )
        ax.axhline(0.0, color="black", lw=0.8)
        ax.set_title(f"主站-{rover} 长度差-速度关系")
        ax.set_xlabel("主站联合匹配速度 (km/h)")
        ax.grid(True, alpha=0.25)
    axes[0].set_ylabel("长度差：RTK - LAC-MB-JMM (m)")
    cbar = fig.colorbar(scatter, ax=axes.ravel().tolist(), shrink=0.9)
    cbar.set_label("向量残差 (m)")
    fig.savefig(FIGURE_DIR / "环形道_LAC-MB-JMM_基线长度误差与速度关系.png", dpi=180)
    plt.close(fig)


def plot_lac_mb_jmm_residual_components(results: dict[str, pd.DataFrame]) -> None:
    """绘制 East/North 残差和残差模长时间序列。"""
    fig, axes = plt.subplots(3, 1, figsize=(15, 9), sharex=True)
    colors = {"从站1": "#0057b8", "从站2": "#ff7f0e"}
    for rover, result in results.items():
        axes[0].plot(result.index, result["vector_residual_e_m"], color=colors[rover], lw=0.9, label=f"主站-{rover}")
        axes[1].plot(result.index, result["vector_residual_n_m"], color=colors[rover], lw=0.9, label=f"主站-{rover}")
        axes[2].plot(result.index, result["vector_residual_norm_m"], color=colors[rover], lw=0.9, label=f"主站-{rover}")
    axes[0].set_title("LAC-MB-JMM基线残差E分量")
    axes[1].set_title("LAC-MB-JMM基线残差N分量")
    axes[2].set_title("LAC-MB-JMM基线残差模长")
    for ax in axes:
        ax.axhline(0.0, color="black", lw=0.8)
        ax.set_ylabel("Residual (m)")
        ax.grid(True, alpha=0.25)
        ax.legend(loc="upper right")
    axes[-1].set_xlabel("Time (GPST)")
    fig.tight_layout()
    fig.savefig(FIGURE_DIR / "环形道_LAC-MB-JMM_基线残差分量随时间变化.png", dpi=180)
    plt.close(fig)


def plot_lac_mb_jmm_residual_distribution(results: dict[str, pd.DataFrame]) -> None:
    """绘制向量残差模长和长度差的分布。"""
    fig, axes = plt.subplots(1, 2, figsize=(14, 5))
    colors = {"从站1": "#0057b8", "从站2": "#ff7f0e"}
    bins_residual = np.linspace(0.0, 2.5, 60)
    bins_length = np.linspace(-1.2, 1.2, 60)
    for rover, result in results.items():
        axes[0].hist(
            result["vector_residual_norm_m"].dropna(),
            bins=bins_residual,
            histtype="step",
            lw=1.6,
            color=colors[rover],
            label=f"主站-{rover}",
        )
        axes[1].hist(
            result["rtk_minus_lac_mb_jmm_length_m"].dropna(),
            bins=bins_length,
            histtype="step",
            lw=1.6,
            color=colors[rover],
            label=f"主站-{rover}",
        )
    axes[0].set_title("LAC-MB-JMM向量残差分布")
    axes[0].set_xlabel("向量残差模长 (m)")
    axes[0].set_ylabel("Epochs")
    axes[1].set_title("LAC-MB-JMM长度差分布")
    axes[1].set_xlabel("长度差：RTK - LAC-MB-JMM (m)")
    axes[1].set_ylabel("Epochs")
    for ax in axes:
        ax.grid(True, alpha=0.25)
        ax.legend(loc="upper right")
    fig.tight_layout()
    fig.savefig(FIGURE_DIR / "环形道_LAC-MB-JMM_残差分布.png", dpi=180)
    plt.close(fig)


def plot_lac_mb_jmm_along_track_delta(results: dict[str, pd.DataFrame]) -> None:
    """绘制沿线相对位置及带符号相对速度。"""
    fig, axes = plt.subplots(2, 1, figsize=(15, 8), sharex=True)
    colors = {"从站1": "#0057b8", "从站2": "#ff7f0e"}
    for rover, result in results.items():
        axes[0].plot(result.index, result["along_track_delta_m"], color=colors[rover], lw=1.0, label=f"主站-{rover}")
        axes[1].plot(result.index, result["relative_along_track_speed_kmh"], color=colors[rover], lw=0.9, label=f"主站-{rover}")
    axes[0].set_title("LAC-MB-JMM联合匹配沿线相对位置")
    axes[0].set_ylabel("Delta s (m)")
    axes[1].set_title("LAC-MB-JMM沿线相对速度")
    axes[1].set_ylabel("Relative speed (km/h)")
    axes[1].set_xlabel("Time (GPST)")
    for ax in axes:
        ax.axhline(0.0, color="black", lw=0.8)
        ax.grid(True, alpha=0.25)
        ax.legend(loc="upper right")
    fig.tight_layout()
    fig.savefig(FIGURE_DIR / "环形道_LAC-MB-JMM_沿线相对位置与速度.png", dpi=180)
    plt.close(fig)


def rmse(values) -> float:
    """忽略非有限值后计算 RMSE。"""
    arr = np.asarray(values, dtype=float)
    arr = arr[np.isfinite(arr)]
    return float(math.sqrt(float(np.mean(arr * arr)))) if len(arr) else float("nan")


def percentile(values, q) -> float:
    """忽略非有限值后计算第 q 百分位。"""
    arr = np.asarray(values, dtype=float)
    arr = arr[np.isfinite(arr)]
    return float(np.percentile(arr, q)) if len(arr) else float("nan")


if __name__ == "__main__":
    raise SystemExit(main())
