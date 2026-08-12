"""带文件选择器的结果对比兼容入口。

等价的非交互命令为 ``rtk-project validate --result ... --ref ...``。
本脚本只收集路径并转交核心 CLI，不包含另一套误差算法。
"""

import argparse
import importlib
import sys
from pathlib import Path

from file_picker import pick_existing_file, pick_save_file


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"


def load_main():
    """把本地 ``src`` 加入导入路径并返回统一 CLI 主函数。"""
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    module = importlib.import_module("rtk_project.cli")
    return module.main


def build_parser() -> argparse.ArgumentParser:
    """构造结果、参考文件和输出图片参数。"""
    parser = argparse.ArgumentParser(description="Compare solution with reference")
    parser.add_argument("--result", help="Solution file path")
    parser.add_argument("--ref", help="Reference file path")
    parser.add_argument("--figure-name", help="Output figure name")
    return parser


def resolve_input(label: str, cli_value: str, *candidates: str) -> str:
    """优先使用命令行值，否则打开文件选择器。"""
    if cli_value:
        return cli_value

    return pick_existing_file(f"请选择{label}文件", candidates)


def resolve_figure_name(cli_value: str) -> str:
    """返回显式图片路径，或交互选择默认误差图路径。"""
    if cli_value:
        return cli_value
    default_figure = str(ROOT / "outputs" / "figures" / "advanced_precision_analytics.png")
    return pick_save_file("请选择对比图表输出文件", default_figure)


if __name__ == "__main__":
    args = build_parser().parse_args()
    result = resolve_input("结果", args.result, "outputs/results/nav_analysis_report.dat")
    ref = resolve_input("参考", args.ref, "data/rinex/SEPT2550.pos", "SEPT2550.pos")
    figure_name = resolve_figure_name(args.figure_name)
    main = load_main()
    raise SystemExit(
        main(
            [
                "--config",
                str(ROOT / "rtk_config.json"),
                "validate",
                "--result",
                result,
                "--ref",
                ref,
                "--figure-name",
                figure_name,
            ]
        )
    )
