"""验证环形道单车轨迹点到电子地图的水平最近距离。

常用调整优先通过参数完成：地图、轨迹、时间窗、Q 状态和输出目录。
``fused`` 用主站 BESTGNSSPOS + ENU baseline 融合从站；``rtk`` 读取 LLH；
``auto`` 有全套 LLH 时使用，否则回退融合。

本通用验证器可读取全部地图片段，不代表最终报告的固定中心线正式口径；
正式报告请运行 ``generate_环形道_formal_motion_report.py``。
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
    piece_counts,
    plot_map_validation,
    summarize_map_errors,
)


DEFAULT_MAP_DIR = ROOT / "data" / "环形道" / "环形道电子地图"
DEFAULT_BASE_LOG = ROOT / "data" / "环形道" / "环形道主站原始数据NMNE17310001U_2026-04-16_07-48-56.LOG"
DEFAULT_RESULTS_DIR = ROOT / "outputs" / "环形道" / "results"
DEFAULT_REPORT_DIR = ROOT / "outputs" / "环形道" / "reports" / "map_validation"
DEFAULT_FIGURE_DIR = ROOT / "outputs" / "环形道" / "figures" / "map_validation"
DEFAULT_RTK_ABSOLUTE_DIR = DEFAULT_RESULTS_DIR / "rtk_absolute"
DEFAULT_RTK_TRAJECTORIES = {
    "主站_RTK绝对轨迹": DEFAULT_RTK_ABSOLUTE_DIR / "主站_RTK绝对轨迹.pos",
    "从站1_RTK绝对轨迹": DEFAULT_RTK_ABSOLUTE_DIR / "从站1_RTK绝对轨迹.pos",
    "从站2_RTK绝对轨迹": DEFAULT_RTK_ABSOLUTE_DIR / "从站2_RTK绝对轨迹.pos",
}


def build_parser() -> argparse.ArgumentParser:
    """构造地图、轨迹来源、时间窗、状态筛选和输出参数。"""
    parser = argparse.ArgumentParser(description="Validate 环形道 trajectories against electronic map pieces")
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
        help="Use fused moving-base RTK rover trajectories by default; optional RTK LLH files can be supplied explicitly.",
    )
    parser.add_argument(
        "--rtk-trajectory",
        action="append",
        help="RTK LLH trajectory as LABEL=PATH. Can be repeated. Defaults to outputs/环形道/results/rtk_absolute/*.pos when present.",
    )
    parser.add_argument(
        "--status-filter",
        choices=["all", "rtk", "fix", "float", "single"],
        default="rtk",
        help="Filter solution by Q status before map matching",
    )
    parser.add_argument("--skip-base", action="store_true", help="Do not validate the base LOG trajectory itself")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    """匹配每条轨迹，输出逐历元 CSV、图表和总览 CSV/JSON。"""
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
    summaries = []
    pieces_summary = {}
    rtk_trajectories = resolve_rtk_trajectories(args)

    if rtk_trajectories:
        for label, trajectory_path in rtk_trajectories:
            trajectory = load_llh_solution(trajectory_path, status_filter=args.status_filter)
            trajectory = filter_time_range(trajectory, args.start, args.end)
            matched = match_trajectory_to_map(trajectory, pieces)
            write_matched_csv(report_dir, label, matched)
            plot_map_validation(label, matched, pieces, figure_dir / f"{label}_map_validation.png")
            summaries.append(summarize_map_errors(label, matched, str(trajectory_path.resolve())))
            pieces_summary[label] = piece_counts(matched)
    else:
        base_llh = load_novatel_bestgnsspos(base_log)
        baseline_paths = [Path(path) for path in args.baseline] if args.baseline else list(
            iter_default_full_baselines(results_dir, args.baseline_pattern)
        )
        if not baseline_paths:
            raise FileNotFoundError(f"no baseline files matched {args.baseline_pattern} under {results_dir}")

        if not args.skip_base:
            base_traj = filter_time_range(base_llh[["lat", "lon", "h"]], args.start, args.end)
            label = "主站_RTK轨迹_BESTGNSSPOS"
            matched = match_trajectory_to_map(base_traj, pieces)
            write_matched_csv(report_dir, label, matched)
            plot_map_validation(label, matched, pieces, figure_dir / f"{label}_map_validation.png")
            summaries.append(summarize_map_errors(label, matched, str(base_log.resolve())))
            pieces_summary[label] = piece_counts(matched)

        for baseline_path in baseline_paths:
            baseline = load_baseline_solution(baseline_path, status_filter=args.status_filter)
            fused = fuse_baseline_with_base(baseline, base_llh)
            fused = filter_time_range(fused, args.start, args.end)
            label = safe_label(baseline_path.stem)
            matched = match_trajectory_to_map(fused, pieces)
            write_matched_csv(report_dir, label, matched)
            plot_map_validation(label, matched, pieces, figure_dir / f"{label}_map_validation.png")
            summaries.append(summarize_map_errors(label, matched, str(baseline_path.resolve())))
            pieces_summary[label] = piece_counts(matched)

    summary_df = pd.DataFrame(summaries)
    summary_csv = report_dir / "环形道_map_validation_summary.csv"
    summary_json = report_dir / "环形道_map_validation_summary.json"
    summary_df.to_csv(summary_csv, index=False, encoding="utf-8-sig")
    summary_json.write_text(
        json.dumps(
            {
                "map_dir": str(map_dir.resolve()),
                "base_log": str(base_log.resolve()),
                "start": args.start,
                "end": args.end,
                "status_filter": args.status_filter,
                "trajectory_source": "rtk" if rtk_trajectories else "fused",
                "map_piece_count": len(pieces),
                "summaries": summaries,
                "dominant_map_pieces": pieces_summary,
                "summary_csv": str(summary_csv.resolve()),
                "figure_dir": str(figure_dir.resolve()),
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    print(summary_df.to_string(index=False))
    print(json.dumps({"summary_csv": str(summary_csv), "summary_json": str(summary_json)}, ensure_ascii=False))
    return 0


def configure_matplotlib() -> None:
    """配置中文字体和 ggplot 样式。"""
    plt.rcParams["font.sans-serif"] = ["Arial Unicode MS", "SimHei"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.style.use("ggplot")


def safe_label(label: str) -> str:
    """把不适合文件名的字符替换为下划线。"""
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in label)


def resolve_rtk_trajectories(args) -> List[tuple[str, Path]]:
    """根据来源模式解析 ``LABEL=PATH`` 或默认三车 LLH 文件。"""
    if args.trajectory_source == "fused":
        return []

    if args.rtk_trajectory:
        trajectories = []
        for spec in args.rtk_trajectory:
            if "=" not in spec:
                raise ValueError(f"--rtk-trajectory must be LABEL=PATH, got: {spec}")
            label, path_text = spec.split("=", 1)
            trajectories.append((safe_label(label.strip()), Path(path_text)))
        return trajectories

    if all(path.exists() for path in DEFAULT_RTK_TRAJECTORIES.values()):
        return list(DEFAULT_RTK_TRAJECTORIES.items())

    if args.trajectory_source == "rtk":
        missing = [str(path) for path in DEFAULT_RTK_TRAJECTORIES.values() if not path.exists()]
        raise FileNotFoundError("missing RTK absolute trajectory files: " + ", ".join(missing))

    return []


def write_matched_csv(report_dir: Path, label: str, matched: pd.DataFrame) -> Path:
    """把时间索引格式化到毫秒并覆盖写出 UTF-8 BOM CSV。"""
    out = matched.reset_index()
    out["time"] = out["time"].dt.strftime("%Y-%m-%d %H:%M:%S.%f").str[:-3]
    path = report_dir / f"{label}_matched_points.csv"
    out.to_csv(path, index=False, encoding="utf-8-sig")
    return path


if __name__ == "__main__":
    raise SystemExit(main())
