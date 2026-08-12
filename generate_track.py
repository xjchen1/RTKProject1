"""交互式生成同一路径上的前车或后车轨迹。

推荐自动化命令：``rtk-project make-track``。这里额外提供文件选择和终端问答；
``baseline`` 单位为米，表示沿轨迹累计里程的间隔，不是直线距离。
"""

import argparse
import importlib
import sys
from pathlib import Path
from typing import Optional

from file_picker import first_existing_path, pick_existing_file, pick_save_file


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"


def load_main():
    """加载统一 CLI 主函数。"""
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    module = importlib.import_module("rtk_project.cli")
    return module.main


def build_parser() -> argparse.ArgumentParser:
    """构造轨迹输入、输出、沿线间距、方向和闭环模式参数。"""
    parser = argparse.ArgumentParser(description="Generate a front/rear vehicle track on the same path")
    parser.add_argument("--input", help="Source track file path")
    parser.add_argument("--output", help="Generated track file path")
    parser.add_argument("--baseline", type=float, help="Fixed baseline length in meters")
    parser.add_argument(
        "--relation",
        choices=["behind", "ahead"],
        help="Generate the rear vehicle or the front vehicle track",
    )
    parser.add_argument(
        "--loop-mode",
        choices=["auto", "closed", "open"],
        default="auto",
        help="How to treat the input track shape",
    )
    return parser


def resolve_input(cli_value: Optional[str]) -> str:
    """返回命令行输入或通过文件选择器获取轨迹文件。"""
    if cli_value:
        return cli_value

    return pick_existing_file(
        "请选择原始轨迹文件",
        ("data/tracks/mapdata_track2.txt", "mapdata_track2.txt"),
    )


def resolve_baseline(cli_value: Optional[float]) -> float:
    """读取正数米制间距；交互模式直接回车使用 200 米。"""
    if cli_value is not None:
        return cli_value

    while True:
        raw = input("请输入基线长度（单位 m，直接回车默认 200）: ").strip()
        if not raw:
            return 200.0
        try:
            baseline = float(raw)
        except ValueError:
            print("输入无效，请输入数字。")
            continue
        if baseline <= 0:
            print("基线长度必须大于 0。")
            continue
        return baseline


def resolve_output(input_path: str, cli_value: Optional[str], baseline: float, relation: str) -> str:
    """返回显式输出路径，或根据输入名、方向和间距生成默认路径。"""
    if cli_value:
        return cli_value

    default_name = build_default_output_name(input_path, baseline, relation)
    return pick_save_file("选择输出轨迹文件", default_name)


def resolve_relation(cli_value: Optional[str]) -> str:
    """解析 ahead/behind；交互默认生成后车轨迹。"""
    if cli_value:
        return cli_value

    raw = input("请选择生成轨迹类型（1=后车，2=前车，直接回车默认后车）: ").strip()
    if raw == "2":
        return "ahead"
    return "behind"


def build_default_output_name(input_path: str, baseline: float, relation: str) -> str:
    """在 ``data/tracks/generated`` 下生成含方向和米数的文件名。"""
    input_file = Path(input_path)
    output_dir = ROOT / "data" / "tracks" / "generated"
    output_dir.mkdir(parents=True, exist_ok=True)
    suffix = input_file.suffix or ".txt"
    baseline_text = format_baseline_for_name(baseline)
    relation_text = "behind" if relation == "behind" else "ahead"
    return str(output_dir / f"{input_file.stem}_{relation_text}_{baseline_text}m{suffix}")


def format_baseline_for_name(baseline: float) -> str:
    """把间距格式化为文件名片段，小数点改为下划线。"""
    if float(baseline).is_integer():
        return str(int(baseline))
    return str(baseline).replace(".", "_")


if __name__ == "__main__":
    args = build_parser().parse_args()
    input_path = resolve_input(args.input)
    baseline = resolve_baseline(args.baseline)
    relation = resolve_relation(args.relation)
    output = resolve_output(input_path, args.output, baseline, relation)
    main = load_main()
    raise SystemExit(
        main(
            [
                "--config",
                str(ROOT / "rtk_config.json"),
                "make-track",
                "--input",
                input_path,
                "--output",
                output,
                "--baseline",
                str(baseline),
                "--relation",
                relation,
                "--loop-mode",
                args.loop_mode,
            ]
        )
    )
