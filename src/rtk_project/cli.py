"""RTKProject1 统一命令行入口。

提供 ``solve``（moving-base 解算）、``report``（已有结果绘图）、
``validate``（与参考结果比较）、``make-track``（沿线生成前后车轨迹）和
``init-config``。解算命令会尝试多个导航文件与配置候选，按有效历元和完整率
选择最佳结果；低完整率时还会试验性排除少量 BDS 卫星。
"""

import argparse
from datetime import datetime
import json
import logging
import re
import shutil
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from .config import load_config, write_default_config
from .io_utils import check_files, sanitize_rinex
from .logging_utils import setup_logging
from .report import configure_matplotlib, generate_report
from .solver import NavigationSolver
from .trajectory import (
    build_track_summary,
    generate_following_ecef_track,
    generate_following_track,
    is_closed_loop,
    is_closed_loop_xyz,
    is_ecef_track_file,
    load_ecef_track,
    load_track,
    save_ecef_track,
    save_track,
)
from .validation import run_validation


def build_parser() -> argparse.ArgumentParser:
    """构造顶层参数解析器及五个子命令；不读取文件或创建目录。"""
    parser = argparse.ArgumentParser(prog="rtk-project", description="RTK processing toolkit")
    parser.add_argument("--config", help="Path to JSON config file")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose logging")

    subparsers = parser.add_subparsers(dest="command", required=True)

    solve = subparsers.add_parser("solve", help="Run moving-baseline solution")
    solve.add_argument("--rover", required=True)
    solve.add_argument("--base", required=True)
    solve.add_argument("--nav", required=True)
    solve.add_argument("--output-name", default="nav_analysis_report.dat")
    solve.add_argument("--figure-name", default="dynamic_analytics_report.png")

    report = subparsers.add_parser("report", help="Generate report figure from a solution file")
    report.add_argument("--input", required=True)
    report.add_argument("--figure-name", default="dynamic_analytics_report.png")

    validate = subparsers.add_parser("validate", help="Compare solution against a reference")
    validate.add_argument("--result", required=True)
    validate.add_argument("--ref", required=True)
    validate.add_argument("--figure-name", default="advanced_precision_analytics.png")

    make_track = subparsers.add_parser("make-track", help="Generate a front/rear track on the same path")
    make_track.add_argument("--input", required=True)
    make_track.add_argument("--output", required=True)
    make_track.add_argument("--baseline", type=float, default=200.0)
    make_track.add_argument("--relation", choices=["behind", "ahead"], default="behind")
    make_track.add_argument("--loop-mode", choices=["auto", "closed", "open"], default="auto")

    init_cfg = subparsers.add_parser("init-config", help="Write default JSON config")
    init_cfg.add_argument("--output", default="rtk_config.json")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    """解析参数、初始化输出/日志并把任务分发到对应处理函数。

    除 ``make-track`` 外，各业务摘要还会写入 reports 目录；所有命令最终
    都把摘要 JSON 打印到标准输出，成功返回 0。
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    config = load_config(args.config)

    output_paths = _resolve_output_paths(config)
    log_path = setup_logging(output_paths["logs"], verbose=args.verbose)
    configure_matplotlib(config["plot"]["style"])
    logging.info("log file: %s", log_path)

    if args.command == "init-config":
        path = write_default_config(args.output)
        print(path)
        return 0

    if args.command == "solve":
        summary = run_solve(args, config, output_paths)
        _write_summary(output_paths["reports"] / "solve_summary.json", summary)
    elif args.command == "report":
        summary = run_report(args, config, output_paths)
        _write_summary(output_paths["reports"] / "report_summary.json", summary)
    elif args.command == "make-track":
        summary = run_make_track(args)
    else:
        summary = run_compare(args, config, output_paths)
        _write_summary(output_paths["reports"] / "validation_summary.json", summary)

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


def run_solve(args, config: dict, output_paths: Dict[str, Path]) -> dict:
    """运行 moving-base 多候选解算，保存最佳结果并生成稳定性图。

    每个候选都在临时目录中运行，原始 RINEX 不会被修改。评分优先级依次为
    有效历元数、时间完整率、Q=1/2 历元数和更少的 Q=5 历元。最后只复制
    最佳 solution、日志与配置到正式输出目录。
    """
    check_files([args.rover, args.base, args.nav])

    result_path = _resolve_output_path(output_paths["results"], args.output_name)
    solver_log = output_paths["logs"] / "solver_runtime.log"

    nav_candidates = _build_nav_candidates(args.nav, args.rover, args.base)
    solver_variants = _build_solver_variants(config["solver"])
    logging.info("solve nav candidates: %s", nav_candidates)
    logging.info("solve variants: %s", len(solver_variants))

    with tempfile.TemporaryDirectory(prefix="rtk_work_") as temp_dir:
        work_dir = Path(temp_dir)
        rover = sanitize_rinex(args.rover, "rover", work_dir)
        base = sanitize_rinex(args.base, "base", work_dir)
        nav_map = {
            nav_path: sanitize_rinex(nav_path, f"nav_{idx}", work_dir)
            for idx, nav_path in enumerate(nav_candidates, start=1)
        }

        best_attempt = None
        attempt_idx = 0

        def run_attempt(nav_path: str, variant: dict):
            """执行一个导航文件/配置组合，失败时记录警告并返回 None。"""
            nonlocal attempt_idx
            attempt_idx += 1
            solver = NavigationSolver(config["engine_bin"], variant)
            attempt_dir = work_dir / f"attempt_{attempt_idx}"
            attempt_dir.mkdir(parents=True, exist_ok=True)
            attempt_conf = attempt_dir / "solver.conf"
            attempt_out = attempt_dir / "solution.dat"
            attempt_log = attempt_dir / "solver_runtime.log"
            solver.compile_instruction_set(attempt_conf)
            try:
                solver.run(rover, base, nav_map[nav_path], attempt_out, attempt_log)
            except Exception as exc:
                logging.warning(
                    "solver attempt failed | idx=%s nav=%s variant=%s reason=%s",
                    attempt_idx,
                    nav_path,
                    _variant_name(variant),
                    exc,
                )
                return None

            metrics = _solution_metrics(attempt_out)
            score = _metrics_score(metrics)
            logging.info(
                "solver attempt ok | idx=%s nav=%s variant=%s epochs=%s completeness=%.3f q12=%s q5=%s",
                attempt_idx,
                nav_path,
                _variant_name(variant),
                metrics["epochs"],
                metrics["completeness"],
                metrics["q12_epochs"],
                metrics["q5_epochs"],
            )
            return {
                "score": score,
                "metrics": metrics,
                "nav": nav_path,
                "variant": variant,
                "out": attempt_out,
                "log": attempt_log,
                "conf": attempt_conf,
            }

        for nav_path in nav_map:
            for variant in solver_variants:
                attempt = run_attempt(nav_path, variant)
                if attempt is None:
                    continue
                if best_attempt is None or attempt["score"] > best_attempt["score"]:
                    best_attempt = attempt

        if best_attempt is not None and best_attempt["metrics"]["completeness"] < 0.6:
            pruned = _try_satellite_pruning(best_attempt, run_attempt)
            if pruned is not None and pruned["score"] > best_attempt["score"]:
                best_attempt = pruned

        if best_attempt is None:
            raise RuntimeError("all solver attempts failed")

        result_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(best_attempt["out"], result_path)
        shutil.copyfile(best_attempt["log"], solver_log)
        shutil.copyfile(best_attempt["conf"], output_paths["logs"] / "solver.conf")
        logging.info(
            "selected solver attempt | nav=%s variant=%s epochs=%s completeness=%.3f",
            best_attempt["nav"],
            _variant_name(best_attempt["variant"]),
            best_attempt["metrics"]["epochs"],
            best_attempt["metrics"]["completeness"],
        )

    report_path = _resolve_output_path(output_paths["figures"], args.figure_name)
    report_summary = generate_report(
        str(result_path),
        str(report_path),
        show=config["plot"]["show"],
    )
    report_summary["solver_log"] = str(solver_log.resolve())
    report_summary["selected_nav"] = str(Path(best_attempt["nav"]).resolve())
    report_summary["selected_variant"] = _variant_name(best_attempt["variant"])
    report_summary["solver_epochs"] = int(best_attempt["metrics"]["epochs"])
    report_summary["solver_completeness"] = float(best_attempt["metrics"]["completeness"])
    return report_summary


def run_report(args, config: dict, output_paths: Dict[str, Path]) -> dict:
    """对已有解算文件生成图表，不调用 RTKLIB。"""
    check_files([args.input])
    figure_path = _resolve_output_path(output_paths["figures"], args.figure_name)
    return generate_report(args.input, str(figure_path), show=config["plot"]["show"])


def run_compare(args, config: dict, output_paths: Dict[str, Path]) -> dict:
    """按共同时间戳比较当前与参考解算并生成误差图。"""
    check_files([args.result, args.ref])
    figure_path = _resolve_output_path(output_paths["figures"], args.figure_name)
    return run_validation(args.result, args.ref, str(figure_path), show=config["plot"]["show"])


def run_make_track(args) -> dict:
    """根据输入格式生成沿线前车/后车轨迹并返回摘要。"""
    check_files([args.input])
    closed_loop = None
    if args.loop_mode == "closed":
        closed_loop = True
    elif args.loop_mode == "open":
        closed_loop = False

    if is_ecef_track_file(args.input):
        header, rows = load_ecef_track(args.input)
        generated_rows = generate_following_ecef_track(
            rows,
            baseline_m=args.baseline,
            relation=args.relation,
            closed_loop=closed_loop,
        )
        detected_closed_loop = (
            is_closed_loop_xyz([(row.x, row.y, row.z) for row in rows])
            if closed_loop is None
            else closed_loop
        )
        output_path = save_ecef_track(args.output, header, generated_rows)
        point_count = len(generated_rows)
    else:
        points = load_track(args.input)
        generated_points = generate_following_track(
            points,
            baseline_m=args.baseline,
            relation=args.relation,
            closed_loop=closed_loop,
        )
        detected_closed_loop = is_closed_loop(points) if closed_loop is None else closed_loop
        output_path = save_track(args.output, generated_points)
        point_count = len(generated_points)

    return build_track_summary(
        args.input,
        str(output_path),
        args.baseline,
        args.relation,
        point_count,
        detected_closed_loop,
    )


def _resolve_output_paths(config: dict) -> Dict[str, Path]:
    """展开配置中的四类输出目录并全部创建。"""
    root = Path(config["outputs"]["root"])
    results = root / config["outputs"]["results_dir"]
    reports = root / config["outputs"]["reports_dir"]
    figures = root / config["outputs"]["figures_dir"]
    logs = root / config["outputs"]["logs_dir"]
    for path in [results, reports, figures, logs]:
        path.mkdir(parents=True, exist_ok=True)
    return {
        "root": root,
        "results": results,
        "reports": reports,
        "figures": figures,
        "logs": logs,
    }


def _write_summary(path: Path, summary: dict) -> None:
    """以 UTF-8 缩进 JSON 覆盖写入摘要文件。"""
    path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _resolve_output_path(default_dir: Path, value: str) -> Path:
    """带目录或绝对路径原样使用，纯文件名放进默认目录。"""
    target = Path(value)
    if target.is_absolute() or target.parent != Path("."):
        return target
    return default_dir / target


def _build_nav_candidates(nav_path: str, rover_obs: str, base_obs: str) -> List[str]:
    """从显式导航文件、观测同名 P 文件和 rover/base 换名生成去重候选。"""
    candidates = [Path(nav_path)]

    for obs in [rover_obs, base_obs]:
        guessed = _guess_nav_from_obs(Path(obs))
        if guessed is not None:
            candidates.append(guessed)

    swapped = _swap_rover_base_name(Path(nav_path))
    if swapped is not None:
        candidates.append(swapped)

    deduped: List[str] = []
    seen = set()
    for candidate in candidates:
        if not candidate.exists():
            continue
        resolved = str(candidate.resolve())
        if resolved in seen:
            continue
        seen.add(resolved)
        deduped.append(resolved)

    if not deduped:
        raise FileNotFoundError(f"no valid navigation file found from seed: {nav_path}")
    return deduped


def _guess_nav_from_obs(obs_path: Path) -> Optional[Path]:
    """把 RINEX 观测文件末尾 O/o 替换为 P，存在时返回导航候选。"""
    name = obs_path.name
    if not name:
        return None
    if name[-1] in {"O", "o"}:
        guessed = obs_path.with_name(f"{name[:-1]}P")
        if guessed.exists():
            return guessed
    return None


def _swap_rover_base_name(nav_path: Path) -> Optional[Path]:
    """交换文件名中的 rover/base，存在时返回备用导航文件。"""
    name = nav_path.name
    if not name:
        return None

    lower = name.lower()
    if "base" in lower:
        swapped_name = re.sub("base", "rover", name, count=1, flags=re.IGNORECASE)
    elif "rover" in lower:
        swapped_name = re.sub("rover", "base", name, count=1, flags=re.IGNORECASE)
    else:
        return None

    swapped = nav_path.with_name(swapped_name)
    if swapped.exists():
        return swapped
    return None


def _build_solver_variants(base_solver_cfg: dict) -> List[dict]:
    """生成原配置及可选 10° 高度角宽松配置，并按完整字典去重。"""
    base_variant = dict(base_solver_cfg)
    variants = [base_variant]

    try:
        elevation_mask = float(str(base_variant.get("elevation_mask", "15")))
    except ValueError:
        elevation_mask = 15.0

    if elevation_mask > 10.0:
        relaxed = dict(base_variant)
        relaxed["elevation_mask"] = "10"
        variants.append(relaxed)

    deduped: List[dict] = []
    seen = set()
    for variant in variants:
        key = json.dumps(variant, sort_keys=True, ensure_ascii=False)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(variant)
    return deduped


def _metrics_score(metrics: dict):
    """返回可直接按元组比较的候选质量优先级。"""
    return (
        metrics["epochs"],
        metrics["completeness"],
        metrics["q12_epochs"],
        -metrics["q5_epochs"],
    )


def _try_satellite_pruning(best_attempt: dict, run_attempt_fn):
    """低完整率时贪心试排 C01–C05，每轮至少增加 20 历元才接受。

    这是 BDS moving-base 场景的经验回退，不应作为通用卫星质量结论。
    """
    base_variant = dict(best_attempt["variant"])
    if base_variant.get("excluded_sats"):
        return None

    current_best = best_attempt
    selected = set()
    # Empirical high-impact candidate pool for BDS-only moving-base scenes.
    pool = ["C01", "C02", "C03", "C04", "C05"]
    for _ in pool:
        round_best = None
        round_sat = None
        for sat in pool:
            if sat in selected:
                continue
            variant = dict(base_variant)
            trial_set = selected | {sat}
            variant["excluded_sats"] = " ".join(sorted(trial_set))
            attempt = run_attempt_fn(current_best["nav"], variant)
            if attempt is None:
                continue
            if round_best is None or attempt["score"] > round_best["score"]:
                round_best = attempt
                round_sat = sat

        if round_best is None or round_sat is None:
            break

        improved_epochs = round_best["metrics"]["epochs"] - current_best["metrics"]["epochs"]
        if improved_epochs < 20:
            break

        selected.add(round_sat)
        current_best = round_best
        logging.info(
            "sat-prune accepted | sat=%s excluded=%s epochs=%s completeness=%.3f",
            round_sat,
            current_best["variant"].get("excluded_sats", ""),
            current_best["metrics"]["epochs"],
            current_best["metrics"]["completeness"],
        )

    return current_best if current_best is not best_attempt else None


def _solution_metrics(solution_path: Path) -> dict:
    """扫描 RTKLIB 结果，统计历元、Q 状态和首尾跨度完整率。"""
    epochs = 0
    q1 = 0
    q2 = 0
    q5 = 0
    start_dt = None
    end_dt = None

    for raw_line in solution_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("%"):
            continue
        parts = line.split()
        if len(parts) < 6:
            continue
        if "/" not in parts[0] or ":" not in parts[1]:
            continue
        try:
            dt = datetime.strptime(f"{parts[0]} {parts[1]}", "%Y/%m/%d %H:%M:%S.%f")
            q = int(float(parts[5]))
        except ValueError:
            continue

        epochs += 1
        if start_dt is None:
            start_dt = dt
        end_dt = dt
        if q == 1:
            q1 += 1
        elif q == 2:
            q2 += 1
        elif q == 5:
            q5 += 1

    if epochs == 0:
        return {"epochs": 0, "completeness": 0.0, "q12_epochs": 0, "q5_epochs": 0}

    if start_dt is None or end_dt is None:
        completeness = 0.0
    else:
        span = max((end_dt - start_dt).total_seconds(), 0.0)
        expected = max(int(round(span)) + 1, 1)
        completeness = min(float(epochs) / float(expected), 1.0)

    return {
        "epochs": epochs,
        "completeness": completeness,
        "q12_epochs": q1 + q2,
        "q5_epochs": q5,
    }


def _variant_name(variant: dict) -> str:
    """把关键配置压缩成适合日志显示的单行名称。"""
    excluded = variant.get("excluded_sats", "")
    return (
        f"elmask={variant.get('elevation_mask')}|"
        f"armode={variant.get('ambiguity_resolution')}|"
        f"freq={variant.get('frequency')}|"
        f"navsys={variant.get('navsys')}|"
        f"excluded={excluded}"
    )
