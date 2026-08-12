"""分别解算 rover 和 base 的 WGS84 LLH 绝对轨迹。

适合需要两站独立轨迹而非相对 baseline 的场景。常用调整通过命令行完成：
观测/导航文件、``pos-mode``、频点、高度角（度）、导航系统位掩码和输出目录。
脚本会生成两份 .pos、两份运行日志和两份 RTKLIB 配置。
"""

import argparse
import importlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, Optional, Tuple

from file_picker import pick_existing_file, pick_save_file


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"


def load_helpers():
    """延迟加载配置和 RINEX 预处理模块。"""
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    config_module = importlib.import_module("rtk_project.config")
    io_module = importlib.import_module("rtk_project.io_utils")
    return config_module, io_module


def build_parser() -> argparse.ArgumentParser:
    """构造双站输入、输出和单站定位选项。"""
    parser = argparse.ArgumentParser(
        description="Solve rover/base trajectories separately from raw RINEX files"
    )
    parser.add_argument("--config", default=str(ROOT / "rtk_config.json"), help="Path to config JSON")
    parser.add_argument("--engine-bin", help="Path to rnx2rtkp binary, overrides config")

    parser.add_argument("--rover-obs", help="Rover observation file")
    parser.add_argument("--rover-nav", help="Rover navigation file")
    parser.add_argument("--base-obs", help="Base observation file")
    parser.add_argument("--base-nav", help="Base navigation file")
    parser.add_argument("--nav", help="Common navigation file used by both stations")

    parser.add_argument("--result-dir", default="outputs/results", help="Output directory for .pos files")
    parser.add_argument("--log-dir", default="outputs/logs", help="Output directory for runtime logs")
    parser.add_argument("--rover-output", help="Rover output file path or file name")
    parser.add_argument("--base-output", help="Base output file path or file name")

    parser.add_argument(
        "--pos-mode",
        choices=["single", "kinematic", "static"],
        default="kinematic",
        help="Positioning mode for each station",
    )
    parser.add_argument("--frequency", help="Frequency mode, e.g. l1+l2")
    parser.add_argument("--solution-type", help="Solution type, e.g. forward")
    parser.add_argument("--elevation-mask", help="Elevation mask in degree")
    parser.add_argument("--dynamics", choices=["on", "off"], help="Dynamics model")
    parser.add_argument("--navsys", help="Navigation system bitmask, e.g. 63")
    return parser


def resolve_input(label: str, cli_value: Optional[str], *candidates: str) -> str:
    """优先用命令行路径，否则交互选择。"""
    if cli_value:
        return cli_value

    return pick_existing_file(f"请选择{label}文件", candidates)


def resolve_output_path(
    label: str,
    cli_value: Optional[str],
    default_dir: Path,
    default_name: str,
) -> Path:
    """解析输出路径；纯文件名放入默认目录，未指定时打开保存选择器。"""
    if cli_value:
        target = Path(cli_value)
        if target.is_absolute() or target.parent != Path("."):
            return target
        return default_dir / target

    default_path = str((default_dir / default_name).resolve())
    selected = pick_save_file(f"请选择{label}输出文件", default_path)
    return Path(selected)


def build_single_config(destination: Path, options: Dict[str, str]) -> Path:
    """写出单站 LLH RTKLIB 配置；模糊度固定关闭，高程为椭球高。"""
    instructions = [
        f"pos1-posmode={options['pos_mode']}",
        f"pos1-frequency={options['frequency']}",
        f"pos1-soltype={options['solution_type']}",
        f"pos1-elmask={options['elevation_mask']}",
        f"pos1-dynamics={options['dynamics']}",
        "pos1-ionoopt=brdc",
        "pos1-tropopt=saas",
        "pos1-sateph=brdc",
        f"pos1-navsys={options['navsys']}",
        "pos2-armode=off",
        "out-solformat=llh",
        "out-outhead=on",
        "out-outopt=on",
        "out-timesys=gpst",
        "out-timeform=hms",
        "out-timendec=3",
        "out-height=ellipsoidal",
    ]
    destination.write_text("\n".join(instructions), encoding="utf-8")
    return destination


def run_single_solution(
    engine_bin: Path,
    config_path: Path,
    obs_path: Path,
    nav_path: Path,
    output_path: Path,
    log_path: Path,
) -> None:
    """运行一次 ``rnx2rtkp obs nav``，日志和同名结果会被覆盖。"""
    if not engine_bin.exists():
        raise FileNotFoundError(f"solver binary not found: {engine_bin}")

    try:
        os.chmod(engine_bin, 0o755)
    except OSError:
        pass

    command = [
        str(engine_bin),
        "-k",
        str(config_path),
        "-o",
        str(output_path),
        str(obs_path),
        str(nav_path),
    ]
    with log_path.open("w", encoding="utf-8") as handle:
        process = subprocess.run(command, stdout=handle, stderr=handle, check=False)

    if process.returncode != 0:
        raise RuntimeError(f"solver failed with exit code {process.returncode}; see {log_path}")
    if not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError(f"solver did not produce a valid output file: {output_path}")


def resolve_solver_options(args, config: dict) -> Dict[str, str]:
    """命令行选项优先，未给值时从 JSON solver 配置补齐。"""
    solver = config.get("solver", {})
    return {
        "pos_mode": args.pos_mode,
        "frequency": args.frequency or solver.get("frequency", "l1+l2"),
        "solution_type": args.solution_type or solver.get("solution_type", "forward"),
        "elevation_mask": args.elevation_mask or solver.get("elevation_mask", "15"),
        "dynamics": args.dynamics or solver.get("dynamics", "off"),
        "navsys": args.navsys or solver.get("navsys", "63"),
    }


def sanitize_cached(cache: Dict[str, Path], src: str, tag: str, work_dir: Path, io_module) -> Path:
    """按原路径缓存 RINEX 临时副本，避免共用导航文件重复复制。"""
    if src in cache:
        return cache[src]
    path = io_module.sanitize_rinex(src, tag, work_dir)
    cache[src] = path
    return path


def resolve_rover_base_inputs(args) -> Tuple[str, str, str, str]:
    """解析两站观测/导航文件；``--nav`` 可作为两站共同导航文件。"""
    rover_obs = resolve_input(
        "rover观测",
        args.rover_obs,
        "data/rinex/rover.17O",
        "data/rinex/SEPT2550.25O",
    )
    base_obs = resolve_input(
        "base观测",
        args.base_obs,
        "data/rinex/base.17O",
        "data/rinex/base2550.25O",
    )
    common_nav = args.nav
    rover_nav = args.rover_nav or common_nav
    base_nav = args.base_nav or common_nav

    rover_nav = resolve_input(
        "rover导航",
        rover_nav,
        "data/rinex/rover.17P",
        "data/rinex/SEPT2550.25P",
        "data/rinex/base2550.25P",
    )
    base_nav = resolve_input(
        "base导航",
        base_nav,
        "data/rinex/base.17P",
        "data/rinex/base2550.25P",
        "data/rinex/SEPT2550.25P",
    )
    return rover_obs, rover_nav, base_obs, base_nav


def main(argv=None) -> int:
    """执行双站独立解算，打印包含输出、日志和最终选项的 JSON。"""
    config_module, io_module = load_helpers()
    args = build_parser().parse_args(argv)
    config = config_module.load_config(args.config)

    rover_obs, rover_nav, base_obs, base_nav = resolve_rover_base_inputs(args)
    io_module.check_files([rover_obs, rover_nav, base_obs, base_nav])

    options = resolve_solver_options(args, config)
    engine_bin = Path(args.engine_bin or config["engine_bin"]).resolve()
    result_dir = Path(args.result_dir)
    log_dir = Path(args.log_dir)
    result_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)

    rover_output = resolve_output_path("rover轨迹", args.rover_output, result_dir, "rover_trajectory.pos")
    base_output = resolve_output_path("base轨迹", args.base_output, result_dir, "base_trajectory.pos")
    rover_output.parent.mkdir(parents=True, exist_ok=True)
    base_output.parent.mkdir(parents=True, exist_ok=True)
    rover_log = log_dir / "rover_trajectory_solver.log"
    base_log = log_dir / "base_trajectory_solver.log"

    with tempfile.TemporaryDirectory(prefix="rtk_station_work_") as temp_dir:
        work_dir = Path(temp_dir)
        sanitize_cache: Dict[str, Path] = {}
        rover_obs_tmp = sanitize_cached(sanitize_cache, rover_obs, "rover_obs", work_dir, io_module)
        rover_nav_tmp = sanitize_cached(sanitize_cache, rover_nav, "rover_nav", work_dir, io_module)
        base_obs_tmp = sanitize_cached(sanitize_cache, base_obs, "base_obs", work_dir, io_module)
        base_nav_tmp = sanitize_cached(sanitize_cache, base_nav, "base_nav", work_dir, io_module)

        rover_cfg = build_single_config(log_dir / "solver_rover.conf", options)
        base_cfg = build_single_config(log_dir / "solver_base.conf", options)
        run_single_solution(engine_bin, rover_cfg, rover_obs_tmp, rover_nav_tmp, rover_output, rover_log)
        run_single_solution(engine_bin, base_cfg, base_obs_tmp, base_nav_tmp, base_output, base_log)

    summary = {
        "rover_output": str(rover_output.resolve()),
        "base_output": str(base_output.resolve()),
        "rover_log": str(rover_log.resolve()),
        "base_log": str(base_log.resolve()),
        "solver_options": options,
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
