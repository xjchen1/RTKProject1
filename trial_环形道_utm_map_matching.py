"""环形道 UTM 固定中心线匹配的隔离试算入口。

维护提示：本脚本用于比较旧局部平面算法和 UTM/电子地图第 5 列正式里程，
输出在独立 trial 目录；不要把它当作最终报告生成器。正式口径由
``generate_环形道_formal_motion_report.py`` 统一应用。
"""

from pathlib import Path

import pandas as pd

from generate_环形道_formal_motion_report import (
    BASELINE_1,
    BASELINE_2,
    BASE_SINGLE_POS,
    END,
    MAP_DIR,
    REPORT_ROOT,
    START,
    build_fixed_centerline_pieces,
)
from generate_环形道_single_base_report import build_main_loop, project_to_loop
from rtk_project.anomaly_analysis import detect_anomaly_segments
from rtk_project.map_validation import (
    filter_time_range,
    fuse_baseline_with_base,
    load_baseline_solution,
    load_electronic_map,
    load_llh_solution,
    match_trajectory_to_map,
)
from rtk_project.utm_map_matching import (
    build_fixed_utm_track,
    match_trajectory_to_utm_track,
    unwrap_closed_station,
)
from rtk_project.utm_trial import build_method_comparison, write_trial_outputs


OUTPUT_DIR = REPORT_ROOT / "utm_trial"
ORDERED_PIECES = (
    "1zT3合并总(无属性版)_pos_Pieces.txt",
    "new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt",
)


def load_formal_inputs():
    """读取正式三车轨迹、旧闭环和固定中心线输入。"""
    pieces = load_electronic_map(MAP_DIR)
    legacy_loop = build_main_loop(pieces)
    fixed_centerline = build_fixed_centerline_pieces(legacy_loop)
    base = filter_time_range(load_llh_solution(BASE_SINGLE_POS, status_filter="single"), START, END)
    baselines = {
        "从站1": filter_time_range(load_baseline_solution(BASELINE_1, status_filter="rtk"), START, END),
        "从站2": filter_time_range(load_baseline_solution(BASELINE_2, status_filter="rtk"), START, END),
    }
    trajectories = {
        "主站": base,
        "从站1": filter_time_range(fuse_baseline_with_base(baselines["从站1"], base), START, END),
        "从站2": filter_time_range(fuse_baseline_with_base(baselines["从站2"], base), START, END),
    }
    return pieces, legacy_loop, fixed_centerline, trajectories


def build_mileage_outputs(trajectories, legacy_loop, utm_matched):
    """生成旧重算里程与 UTM 正式里程的逐历元对照。"""
    outputs = {}
    for vehicle, trajectory in trajectories.items():
        legacy_station, _, _, _ = project_to_loop(
            legacy_loop,
            trajectory["lon"].to_numpy(),
            trajectory["lat"].to_numpy(),
        )
        outputs[vehicle] = pd.DataFrame(
            {
                "current_recomputed_station_m": legacy_station,
                "official_station_m": utm_matched[vehicle]["official_station_m"].to_numpy(),
            },
            index=trajectory.index,
        )
        outputs[vehicle]["official_minus_current_m"] = (
            outputs[vehicle]["official_station_m"] - outputs[vehicle]["current_recomputed_station_m"]
        )
    return outputs


def build_relative_outputs(mileage_outputs, legacy_loop_length_m, official_loop_length_m):
    """分别展开两种闭环里程，计算从站相对主站的有符号沿线差。"""
    outputs = {}
    for rover in ("从站1", "从站2"):
        common = mileage_outputs["主站"].join(
            mileage_outputs[rover],
            how="inner",
            lsuffix="_base",
            rsuffix="_rover",
        )
        legacy_origin = float(common["current_recomputed_station_m_base"].iloc[0])
        official_origin = float(common["official_station_m_base"].iloc[0])
        legacy_base = unwrap_closed_station(
            common["current_recomputed_station_m_base"], legacy_origin, legacy_loop_length_m
        )
        legacy_rover = unwrap_closed_station(
            common["current_recomputed_station_m_rover"], legacy_origin, legacy_loop_length_m
        )
        official_base = unwrap_closed_station(
            common["official_station_m_base"], official_origin, official_loop_length_m
        )
        official_rover = unwrap_closed_station(
            common["official_station_m_rover"], official_origin, official_loop_length_m
        )
        detail = pd.DataFrame(index=common.index)
        detail["current_signed_relative_position_m"] = legacy_rover - legacy_base
        detail["utm_official_signed_relative_position_m"] = official_rover - official_base
        detail["utm_official_minus_current_m"] = (
            detail["utm_official_signed_relative_position_m"]
            - detail["current_signed_relative_position_m"]
        )
        outputs[rover] = detail
    return outputs


def build_anomaly_comparison(current_matched, utm_matched):
    """比较两种方法的 5 米超限历元和异常段分类数量。"""
    rows = []
    methods = (("当前局部东-北", current_matched), ("UTM+正式里程", utm_matched))
    for method, matched_by_vehicle in methods:
        for vehicle, matched in matched_by_vehicle.items():
            segments = detect_anomaly_segments(vehicle, matched)
            rows.append(
                {
                    "方法": method,
                    "对象": vehicle,
                    "超5m历元数": int((matched["distance_m"] > 5.0).sum()),
                    "短时异常段数": int((segments["异常类型"] == "短时异常段").sum()),
                    "持续异常段数": int((segments["异常类型"] == "持续异常段").sum()),
                    "全部异常段数": int(len(segments)),
                }
            )
    return pd.DataFrame(rows)


def main() -> int:
    """执行方法对照并写出试验 CSV/Markdown，不改正式报告文件。"""
    pieces, legacy_loop, fixed_centerline, trajectories = load_formal_inputs()
    utm_track = build_fixed_utm_track(pieces, ORDERED_PIECES, epsg=32650)
    current_matched = {
        vehicle: match_trajectory_to_map(trajectory, fixed_centerline)
        for vehicle, trajectory in trajectories.items()
    }
    utm_matched = {
        vehicle: match_trajectory_to_utm_track(trajectory, utm_track)
        for vehicle, trajectory in trajectories.items()
    }
    summary, epoch_outputs = build_method_comparison(current_matched, utm_matched, threshold_m=5.0)
    mileage_outputs = build_mileage_outputs(trajectories, legacy_loop, utm_matched)
    relative_outputs = build_relative_outputs(
        mileage_outputs,
        legacy_loop_length_m=float(legacy_loop["length"]),
        official_loop_length_m=utm_track.loop_length_m,
    )
    anomaly_compare = build_anomaly_comparison(current_matched, utm_matched)
    written = write_trial_outputs(
        OUTPUT_DIR,
        summary,
        epoch_outputs,
        mileage_outputs,
        relative_outputs,
    )
    for vehicle, matched in utm_matched.items():
        path = OUTPUT_DIR / f"{vehicle}_UTM地图匹配逐历元.csv"
        matched.to_csv(path, encoding="utf-8-sig")
        written.append(path)
    anomaly_path = OUTPUT_DIR / "环形道_UTM与当前异常分段对比.csv"
    anomaly_compare.to_csv(anomaly_path, index=False, encoding="utf-8-sig")
    written.append(anomaly_path)
    report_path = OUTPUT_DIR / "环形道_UTM地图匹配试算说明.md"
    with report_path.open("a", encoding="utf-8") as report:
        report.write("\n## 异常分段对比\n\n```text\n")
        report.write(anomaly_compare.to_string(index=False))
        report.write("\n```\n\n")
        report.write(f"当前重算环线长度：{legacy_loop['length']:.6f} m。  \n")
        report.write(f"第5列正式环线长度：{utm_track.loop_length_m:.6f} m。\n")
        changed_epochs = int(summary["5m分类变化历元数"].sum())
        if changed_epochs == 0:
            report.write("\n5 m超限分类未发生变化，现有异常判定结论保持不变。\n")
        else:
            report.write(f"\n共有{changed_epochs}个历元的5 m超限分类发生变化，正式切换前需要逐历元复核。\n")
    for path in written:
        print(path.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
