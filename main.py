"""带图形文件选择的兼容解算入口。

维护提示：自动化调用优先使用 ``rtk-project solve`` 或
``solve_rtk_trajectory.py``。本文件默认 ``legacy`` 输出 ENU baseline DAT；
``robust`` 模式转交给绝对 LLH 轨迹融合脚本。未给路径时会弹出选择窗口。
"""

import argparse
import importlib
import sys
from pathlib import Path

from file_picker import pick_existing_file, pick_save_file


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"


def load_legacy_main():
    """延迟导入统一 CLI，避免未选择模式前加载全部依赖。"""
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    module = importlib.import_module("rtk_project.cli")
    return module.main


def load_robust_main():
    """延迟导入稳健 LLH 轨迹入口。"""
    module = importlib.import_module("solve_rtk_trajectory")
    return module.main


def build_parser() -> argparse.ArgumentParser:
    """构造兼容入口参数；常用调整应优先通过命令行完成。"""
    parser = argparse.ArgumentParser(
        description="Main entry. Default uses legacy moving-baseline output (DAT baseline)."
    )
    parser.add_argument("--mode", choices=["robust", "legacy"], default="legacy")

    parser.add_argument("--rover", help="Rover observation file")
    parser.add_argument("--base", help="Base observation file")
    parser.add_argument("--nav", help="Navigation file")
    parser.add_argument("--rover-nav", help="Rover navigation candidate (robust mode)")
    parser.add_argument("--base-nav", help="Base navigation candidate (robust mode)")

    parser.add_argument("--output-name", help="Output file path/name")
    parser.add_argument("--figure-name", help="Output figure file path/name (legacy mode only)")

    parser.add_argument("--status-filter", choices=["all", "fix", "float", "single"], default="all")
    parser.add_argument("--base-pos-mode", choices=["single", "kinematic", "static"], default="kinematic")
    parser.add_argument("--disable-spp-fallback", action="store_true")
    return parser


def resolve_input(label: str, cli_value: str, *candidates: str) -> str:
    """优先采用命令行路径，否则从候选文件附近打开选择器。"""
    if cli_value:
        return cli_value
    return pick_existing_file(f"请选择{label}文件", candidates)


def resolve_output(cli_value: str, mode: str) -> str:
    """选择结果路径；robust 默认 .pos，legacy 默认 .dat。"""
    if cli_value:
        return cli_value
    if mode == "robust":
        default_output = str(ROOT / "outputs" / "results" / "rtk_trajectory.pos")
        return pick_save_file("请选择轨迹输出文件（LLH）", default_output)
    default_output = str(ROOT / "outputs" / "results" / "nav_analysis_report.dat")
    return pick_save_file("请选择解算结果 DAT 输出文件", default_output)


def resolve_figure_name(cli_value: str) -> str:
    """选择 legacy 稳定性图路径；robust 模式不使用此图。"""
    if cli_value:
        return cli_value
    default_figure = str(ROOT / "outputs" / "figures" / "dynamic_analytics_report.png")
    return pick_save_file("请选择解算图表输出文件", default_figure)


if __name__ == "__main__":
    args = build_parser().parse_args()

    rover = resolve_input(
        "rover观测",
        args.rover,
        "data/rinex/rover.17O",
        "data/rinex/SEPT2550.25O",
        "rover.17O",
        "SEPT2550.25O",
    )
    base = resolve_input(
        "base观测",
        args.base,
        "data/rinex/base.17O",
        "data/rinex/base2550.25O",
        "base.17O",
        "base2550.25O",
    )
    nav = resolve_input(
        "导航",
        args.nav,
        "data/rinex/rover.17P",
        "data/rinex/base.17P",
        "data/rinex/base2550.25P",
        "data/rinex/SEPT2550.25P",
    )
    output_name = resolve_output(args.output_name, args.mode)

    print("本次解算参数：")
    print(f"  mode : {args.mode}")
    print(f"  rover: {rover}")
    print(f"  base : {base}")
    print(f"  nav  : {nav}")
    if args.rover_nav:
        print(f"  rover-nav: {args.rover_nav}")
    if args.base_nav:
        print(f"  base-nav : {args.base_nav}")
    print(f"  output: {output_name}")

    if args.mode == "robust":
        robust_main = load_robust_main()
        robust_argv = [
            "--config",
            str(ROOT / "rtk_config.json"),
            "--rover-obs",
            rover,
            "--base-obs",
            base,
            "--nav",
            nav,
            "--output",
            output_name,
            "--status-filter",
            args.status_filter,
            "--base-pos-mode",
            args.base_pos_mode,
        ]
        if args.rover_nav:
            robust_argv.extend(["--rover-nav", args.rover_nav])
        if args.base_nav:
            robust_argv.extend(["--base-nav", args.base_nav])
        if args.disable_spp_fallback:
            robust_argv.append("--disable-spp-fallback")
        raise SystemExit(robust_main(robust_argv))

    figure_name = resolve_figure_name(args.figure_name)
    print(f"  figure: {figure_name}")
    legacy_main = load_legacy_main()
    raise SystemExit(
        legacy_main(
            [
                "--config",
                str(ROOT / "rtk_config.json"),
                "solve",
                "--rover",
                rover,
                "--base",
                base,
                "--nav",
                nav,
                "--output-name",
                output_name,
                "--figure-name",
                figure_name,
            ]
        )
    )
