import argparse
import json
import logging
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from .config import load_config, write_default_config
from .io_utils import check_files, sanitize_rinex
from .logging_utils import setup_logging
from .report import configure_matplotlib, generate_report
from .solver import NavigationSolver
from .validation import run_validation


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rtk-project", description="RTK processing toolkit")
    parser.add_argument("--config", help="Path to JSON config file")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose logging")

    subparsers = parser.add_subparsers(dest="command", required=True)

    solve = subparsers.add_parser("solve", help="Run moving-baseline solution")
    solve.add_argument("--rover", required=True)
    solve.add_argument("--base", required=True)
    solve.add_argument("--nav", required=True)
    solve.add_argument("--output-name", default="nav_analysis_report.dat")

    report = subparsers.add_parser("report", help="Generate report figure from a solution file")
    report.add_argument("--input", required=True)
    report.add_argument("--figure-name", default="dynamic_analytics_report.png")

    validate = subparsers.add_parser("validate", help="Compare solution against a reference")
    validate.add_argument("--result", required=True)
    validate.add_argument("--ref", required=True)
    validate.add_argument("--figure-name", default="advanced_precision_analytics.png")

    init_cfg = subparsers.add_parser("init-config", help="Write default JSON config")
    init_cfg.add_argument("--output", default="rtk_config.json")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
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
    else:
        summary = run_compare(args, config, output_paths)
        _write_summary(output_paths["reports"] / "validation_summary.json", summary)

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


def run_solve(args, config: dict, output_paths: Dict[str, Path]) -> dict:
    check_files([args.rover, args.base, args.nav])
    solver = NavigationSolver(config["engine_bin"], config["solver"])

    result_path = output_paths["results"] / args.output_name
    solver_log = output_paths["logs"] / "solver_runtime.log"

    with tempfile.TemporaryDirectory(prefix="rtk_work_") as temp_dir:
        work_dir = Path(temp_dir)
        rover = sanitize_rinex(args.rover, "rover", work_dir)
        base = sanitize_rinex(args.base, "base", work_dir)
        nav = sanitize_rinex(args.nav, "nav", work_dir)
        solver.compile_instruction_set(output_paths["logs"] / "solver.conf")
        solver.run(rover, base, nav, result_path, solver_log)

    report_path = output_paths["figures"] / "dynamic_analytics_report.png"
    report_summary = generate_report(
        str(result_path),
        str(report_path),
        show=config["plot"]["show"],
    )
    report_summary["solver_log"] = str(solver_log.resolve())
    return report_summary


def run_report(args, config: dict, output_paths: Dict[str, Path]) -> dict:
    check_files([args.input])
    figure_path = output_paths["figures"] / args.figure_name
    return generate_report(args.input, str(figure_path), show=config["plot"]["show"])


def run_compare(args, config: dict, output_paths: Dict[str, Path]) -> dict:
    check_files([args.result, args.ref])
    figure_path = output_paths["figures"] / args.figure_name
    return run_validation(args.result, args.ref, str(figure_path), show=config["plot"]["show"])


def _resolve_output_paths(config: dict) -> Dict[str, Path]:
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
    path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
