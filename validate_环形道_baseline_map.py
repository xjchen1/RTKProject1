"""用地图投影点验证 moving-base RTK 水平基线向量。

主站和从站轨迹先各自投影到地图，再用同一历元的两投影点构造 base→rover
参考 E/N 向量，与 RTK baseline 的 E/N 比较。输出包括向量、长度、沿向、
横向和航向误差。累计沿线里程差不是本脚本的 baseline 长度指标。

常用调整优先通过命令行完成；本通用验证器不等同于最终固定中心线正式报告。
"""

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

import matplotlib.pyplot as plt
import pandas as pd


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import (  # noqa: E402
    filter_time_range,
    fuse_baseline_with_base,
    iter_default_full_baselines,
    load_baseline_solution,
    load_electronic_map,
    load_llh_solution,
    load_novatel_bestgnsspos,
    match_trajectory_to_map,
    plot_horizontal_baseline_validation,
    summarize_horizontal_baseline_errors,
    validate_horizontal_baseline_against_map,
)


DEFAULT_MAP_DIR = ROOT / "data" / "环形道" / "环形道电子地图"
DEFAULT_BASE_LOG = ROOT / "data" / "环形道" / "环形道主站原始数据NMNE17310001U_2026-04-16_07-48-56.LOG"
DEFAULT_RESULTS_DIR = ROOT / "outputs" / "环形道" / "results"
DEFAULT_REPORT_DIR = ROOT / "outputs" / "环形道" / "reports" / "baseline_map_validation"
DEFAULT_FIGURE_DIR = ROOT / "outputs" / "环形道" / "figures" / "baseline_map_validation"
DEFAULT_RTK_ABSOLUTE_DIR = DEFAULT_RESULTS_DIR / "rtk_absolute"
DEFAULT_BASE_RTK_TRAJECTORY = DEFAULT_RTK_ABSOLUTE_DIR / "主站_RTK绝对轨迹.pos"
DEFAULT_ROVER_RTK_TRAJECTORIES = {
    "从站1": DEFAULT_RTK_ABSOLUTE_DIR / "从站1_RTK绝对轨迹.pos",
    "从站2": DEFAULT_RTK_ABSOLUTE_DIR / "从站2_RTK绝对轨迹.pos",
}

STAGES = [
    ("pre_0700_0707", "预备段 07:00-07:07", "2026-04-16 07:00:00", "2026-04-16 07:07:00"),
    ("seg1_30kmh", "30 km/h 07:07-07:25", "2026-04-16 07:07:00", "2026-04-16 07:25:00"),
    ("seg2_50kmh", "50 km/h 07:25-07:37", "2026-04-16 07:25:00", "2026-04-16 07:37:00"),
    ("seg3_80kmh", "80 km/h 07:37-07:45", "2026-04-16 07:37:00", "2026-04-16 07:45:00"),
]


def build_parser() -> argparse.ArgumentParser:
    """构造地图、主从轨迹、阶段时间窗、状态和输出参数。"""
    parser = argparse.ArgumentParser(description="Validate 环形道 moving-baseline vectors against electronic map")
    parser.add_argument("--map-dir", default=str(DEFAULT_MAP_DIR), help="Directory containing electronic map txt pieces")
    parser.add_argument("--base-log", default=str(DEFAULT_BASE_LOG), help="环形道 main-station NovAtel LOG with BESTGNSSPOSA")
    parser.add_argument("--results-dir", default=str(DEFAULT_RESULTS_DIR), help="Directory containing baseline .dat results")
    parser.add_argument(
        "--baseline",
        action="append",
        help="Baseline .dat file to validate. Can be repeated. Defaults to 环形道 full-run ON rover1/rover2 files.",
    )
    parser.add_argument(
        "--baseline-pattern",
        default="主站_从站*_全程_0700_0745_ON.dat",
        help="Pattern used under --results-dir when --baseline is not provided",
    )
    parser.add_argument("--report-dir", default=str(DEFAULT_REPORT_DIR), help="Directory for CSV/JSON outputs")
    parser.add_argument("--figure-dir", default=str(DEFAULT_FIGURE_DIR), help="Directory for figure outputs")
    parser.add_argument("--start", default="2026-04-16 07:00:00", help="Start time, GPST-like naive timestamp")
    parser.add_argument("--end", default="2026-04-16 07:45:00", help="End time, GPST-like naive timestamp")
    parser.add_argument(
        "--trajectory-source",
        choices=["auto", "rtk", "fused"],
        default="fused",
        help="Use fused moving-base RTK rover trajectories for map projection by default; optional RTK LLH files can be supplied explicitly.",
    )
    parser.add_argument("--base-rtk-trajectory", help="RTK LLH absolute trajectory for main station")
    parser.add_argument(
        "--rover-rtk-trajectory",
        action="append",
        help="RTK LLH rover trajectory as ROVER_KEY=PATH, e.g. 从站1=...pos. Can be repeated.",
    )
    parser.add_argument(
        "--status-filter",
        choices=["all", "rtk", "fix", "float", "single"],
        default="rtk",
        help="Filter baseline solution by Q status before validation",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    """逐 baseline 对齐主从投影轨迹，输出明细、统计和诊断图。"""
    args = build_parser().parse_args(argv)
    configure_matplotlib()

    map_dir = Path(args.map_dir)
    base_log = Path(args.base_log)
    results_dir = Path(args.results_dir)
    report_dir = Path(args.report_dir)
    figure_dir = Path(args.figure_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    figure_dir.mkdir(parents=True, exist_ok=True)

    pieces = load_electronic_map(map_dir)
    base_llh = load_novatel_bestgnsspos(base_log)
    rtk_base_path, rtk_rover_paths = resolve_rtk_trajectories(args)

    if rtk_base_path is not None:
        base_traj = load_llh_solution(rtk_base_path, status_filter=args.status_filter)
        base_traj = filter_time_range(base_traj, args.start, args.end)
    else:
        base_traj = filter_time_range(base_llh[["lat", "lon", "h"]], args.start, args.end)
    base_matched = match_trajectory_to_map(base_traj, pieces)

    baseline_paths = [Path(path) for path in args.baseline] if args.baseline else list(
        iter_default_full_baselines(results_dir, args.baseline_pattern)
    )
    if not baseline_paths:
        raise FileNotFoundError(f"no baseline files matched {args.baseline_pattern} under {results_dir}")

    summaries = []
    stage_summaries = []

    for baseline_path in baseline_paths:
        label = safe_label(baseline_path.stem)
        baseline = load_baseline_solution(baseline_path, status_filter=args.status_filter)
        baseline = filter_time_range(baseline, args.start, args.end)
        rover_path = resolve_rover_path(label, rtk_rover_paths)
        if rover_path is not None:
            rover_traj = load_llh_solution(rover_path, status_filter=args.status_filter)
        else:
            rover_traj = fuse_baseline_with_base(baseline, base_llh)
        rover_traj = filter_time_range(rover_traj, args.start, args.end)
        rover_matched = match_trajectory_to_map(rover_traj, pieces)

        validation = validate_horizontal_baseline_against_map(
            label,
            baseline,
            base_matched,
            rover_matched,
            source_file=str(baseline_path.resolve()),
        )
        validation_csv = report_dir / f"{label}_baseline_map_errors.csv"
        write_validation_csv(validation_csv, validation)
        plot_horizontal_baseline_validation(
            label,
            validation,
            figure_dir / f"{label}_baseline_map_validation.png",
        )
        summaries.append(summarize_horizontal_baseline_errors(label, validation, str(baseline_path.resolve())))

        for stage_id, stage_label, stage_start, stage_end in STAGES:
            stage_df = filter_stage(validation, stage_start, stage_end)
            if stage_df.empty:
                continue
            stage_summary = summarize_horizontal_baseline_errors(label, stage_df, str(baseline_path.resolve()))
            stage_summary["stage_id"] = stage_id
            stage_summary["stage_label"] = stage_label
            stage_summary["stage_start"] = stage_start
            stage_summary["stage_end"] = stage_end
            stage_summaries.append(stage_summary)

    summary_df = pd.DataFrame(summaries)
    stage_df = pd.DataFrame(stage_summaries)
    summary_csv = report_dir / "环形道_baseline_map_validation_summary.csv"
    stage_csv = report_dir / "环形道_baseline_map_validation_by_stage.csv"
    summary_json = report_dir / "环形道_baseline_map_validation_summary.json"
    summary_df.to_csv(summary_csv, index=False, encoding="utf-8-sig")
    stage_df.to_csv(stage_csv, index=False, encoding="utf-8-sig")
    summary_json.write_text(
        json.dumps(
            {
                "method": "map-constrained horizontal moving-baseline validation",
                "map_dir": str(map_dir.resolve()),
                "base_log": str(base_log.resolve()),
                "start": args.start,
                "end": args.end,
                "status_filter": args.status_filter,
                "trajectory_source": "rtk" if rtk_base_path is not None else "fused",
                "map_piece_count": len(pieces),
                "summaries": summaries,
                "stage_summaries": stage_summaries,
                "summary_csv": str(summary_csv.resolve()),
                "stage_csv": str(stage_csv.resolve()),
                "figure_dir": str(figure_dir.resolve()),
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    print(summary_df.to_string(index=False))
    print(json.dumps({"summary_csv": str(summary_csv), "stage_csv": str(stage_csv), "summary_json": str(summary_json)}, ensure_ascii=False))
    return 0


def configure_matplotlib() -> None:
    """配置中文字体和 ggplot 样式。"""
    plt.rcParams["font.sans-serif"] = ["Arial Unicode MS", "SimHei"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.style.use("ggplot")


def safe_label(label: str) -> str:
    """生成可安全用于输出文件名的标签。"""
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in label)


def resolve_rtk_trajectories(args) -> tuple[Optional[Path], dict[str, Path]]:
    """解析可选主站/从站绝对 LLH 路径，缺失时允许融合回退。"""
    if args.trajectory_source == "fused":
        return None, {}

    base_path = Path(args.base_rtk_trajectory) if args.base_rtk_trajectory else DEFAULT_BASE_RTK_TRAJECTORY
    rover_paths = dict(DEFAULT_ROVER_RTK_TRAJECTORIES)
    if args.rover_rtk_trajectory:
        rover_paths = {}
        for spec in args.rover_rtk_trajectory:
            if "=" not in spec:
                raise ValueError(f"--rover-rtk-trajectory must be ROVER_KEY=PATH, got: {spec}")
            key, path_text = spec.split("=", 1)
            rover_paths[key.strip()] = Path(path_text)

    all_paths = [base_path, *rover_paths.values()]
    if all(path.exists() for path in all_paths):
        return base_path, rover_paths

    if args.trajectory_source == "rtk":
        missing = [str(path) for path in all_paths if not path.exists()]
        raise FileNotFoundError("missing RTK absolute trajectory files: " + ", ".join(missing))

    return None, {}


def resolve_rover_path(label: str, rover_paths: dict[str, Path]) -> Optional[Path]:
    """按 baseline 标签中的从站关键字找到 LLH 路径。"""
    for key, path in rover_paths.items():
        if key in label:
            return path
    return None


def filter_stage(df: pd.DataFrame, start: str, end: str) -> pd.DataFrame:
    """按阶段闭区间筛选，保持原列和时间索引。"""
    return df[(df.index >= pd.Timestamp(start)) & (df.index <= pd.Timestamp(end))]


def write_validation_csv(path: Path, validation: pd.DataFrame) -> Path:
    """将时间索引转为毫秒文本并覆盖写出 UTF-8 BOM CSV。"""
    out = validation.reset_index().rename(columns={"index": "time"})
    out["time"] = pd.to_datetime(out["time"]).dt.strftime("%Y-%m-%d %H:%M:%S.%f").str[:-3]
    out.to_csv(path, index=False, encoding="utf-8-sig")
    return path


if __name__ == "__main__":
    raise SystemExit(main())
