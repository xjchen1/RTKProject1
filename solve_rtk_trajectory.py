"""融合 moving-base ENU baseline 与 base LLH，生成 rover 绝对轨迹。

流程：多导航/严格与宽松配置选择最佳 baseline → 选择最佳 base LLH → 按同一
时间戳合并 → ENU 经 ECEF 旋转叠加为 rover LLH → 可选用 rover 单点解补齐
RTK 缺失历元。常用调整通过命令行或 ``rtk_config.json`` 完成。
"""

import argparse
import importlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from file_picker import pick_existing_file, pick_save_file


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"

# WGS84 坐标转换常量；所有直角坐标、高程和 baseline 单位均为米。
WGS84_A = 6378137.0
WGS84_F = 1.0 / 298.257223563
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)


def load_helpers():
    """延迟加载配置与 RINEX 工具。"""
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    config_module = importlib.import_module("rtk_project.config")
    io_module = importlib.import_module("rtk_project.io_utils")
    return config_module, io_module


def build_parser() -> argparse.ArgumentParser:
    """构造观测/导航候选、输出、状态过滤和 SPP 回填参数。"""
    parser = argparse.ArgumentParser(
        description="Robust RTK trajectory solver (RTKPOST-like LLH output, high-epoch strategy)"
    )
    parser.add_argument("--config", default=str(ROOT / "rtk_config.json"), help="Path to config JSON")
    parser.add_argument("--engine-bin", help="Path to rnx2rtkp binary, overrides config")

    parser.add_argument("--rover-obs", help="Rover observation file")
    parser.add_argument("--base-obs", help="Base observation file")
    parser.add_argument("--nav", help="Common navigation file for rover/base")
    parser.add_argument("--rover-nav", help="Rover navigation file candidate")
    parser.add_argument("--base-nav", help="Base navigation file candidate")

    parser.add_argument("--output", help="Output RTK trajectory .pos path")
    parser.add_argument(
        "--base-pos-mode",
        choices=["single", "kinematic", "static"],
        default="kinematic",
        help="Primary base trajectory mode",
    )
    parser.add_argument(
        "--status-filter",
        choices=["all", "fix", "float", "single"],
        default="all",
        help="Filter final output by Q status",
    )
    parser.add_argument(
        "--disable-spp-fallback",
        action="store_true",
        help="Disable rover single-point fallback for missing epochs",
    )
    return parser


def resolve_input(label: str, cli_value: Optional[str], *candidates: str) -> str:
    """返回显式路径或交互选择输入。"""
    if cli_value:
        return cli_value
    return pick_existing_file(f"请选择{label}文件", candidates)


def resolve_output(cli_value: Optional[str]) -> str:
    """返回显式输出或选择默认 ``outputs/results/rtk_trajectory.pos``。"""
    if cli_value:
        return cli_value
    default_output = str(ROOT / "outputs" / "results" / "rtk_trajectory.pos")
    return pick_save_file("请选择 RTK 轨迹输出文件", default_output)


def resolve_inputs(args) -> Tuple[str, str, List[str]]:
    """解析 rover/base 观测，并把公共/专用导航文件组成有序去重候选。"""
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

    rover_nav = args.rover_nav or args.nav
    base_nav = args.base_nav or args.nav

    if not rover_nav:
        rover_nav = resolve_input(
            "rover导航",
            None,
            "data/rinex/rover.17P",
            "data/rinex/base.17P",
            "data/rinex/base2550.25P",
        )
    if not base_nav:
        base_nav = resolve_input(
            "base导航",
            None,
            "data/rinex/base.17P",
            "data/rinex/base2550.25P",
            "data/rinex/rover.17P",
        )

    nav_candidates = unique_non_empty([args.nav, rover_nav, base_nav])
    return rover_obs, base_obs, nav_candidates


def unique_non_empty(values: Sequence[Optional[str]]) -> List[str]:
    """保留输入顺序，移除空值和重复字符串。"""
    result: List[str] = []
    for value in values:
        if not value:
            continue
        if value not in result:
            result.append(value)
    return result


def resolve_solver_options(config: dict, base_pos_mode: str) -> Dict[str, str]:
    """从 JSON 提取两类解算共享选项，并加入 base 定位模式。"""
    solver = config.get("solver", {})
    return {
        "frequency": solver.get("frequency", "l1+l2"),
        "solution_type": solver.get("solution_type", "forward"),
        "elevation_mask": solver.get("elevation_mask", "15"),
        "dynamics": solver.get("dynamics", "off"),
        "navsys": solver.get("navsys", "63"),
        "ambiguity_resolution": solver.get("ambiguity_resolution", "fix-and-hold"),
        "ratio_threshold": solver.get("ratio_threshold", "3.0"),
        "glonass_ar": solver.get("glonass_ar", "on"),
        "bds_ar": solver.get("bds_ar", "on"),
        "base_pos_mode": base_pos_mode,
    }


def _relaxed_elmask(elmask_text: str) -> str:
    """生成宽松高度角：原值减 7°，但不低于 5°。"""
    try:
        value = float(elmask_text)
    except ValueError:
        value = 15.0
    return str(max(5.0, value - 7.0))


def build_movingbase_config(destination: Path, options: Dict[str, str], relaxed: bool) -> Path:
    """写 moving-base ENU 配置；宽松模式同时降低高度角并关闭 AR。"""
    armode = "off" if relaxed else options["ambiguity_resolution"]
    ratio = "1.0" if relaxed else options["ratio_threshold"]
    elmask = _relaxed_elmask(options["elevation_mask"]) if relaxed else options["elevation_mask"]

    lines = [
        "pos1-posmode=movingbase",
        f"pos1-frequency={options['frequency']}",
        f"pos1-soltype={options['solution_type']}",
        f"pos1-elmask={elmask}",
        f"pos1-dynamics={options['dynamics']}",
        "pos1-ionoopt=brdc",
        "pos1-tropopt=saas",
        "pos1-sateph=brdc",
        f"pos1-navsys={options['navsys']}",
        f"pos2-armode={armode}",
        f"pos2-arthres={ratio}",
        f"pos2-gloarmode={options['glonass_ar']}",
        f"pos2-bdsarmode={options['bds_ar']}",
        "ant2-postype=single",
        "out-solformat=enu",
        "out-outhead=on",
        "out-outopt=on",
        "out-timesys=gpst",
        "out-timeform=hms",
        "out-timendec=3",
        "out-height=ellipsoidal",
    ]
    destination.write_text("\n".join(lines), encoding="utf-8")
    return destination


def build_llh_config(destination: Path, options: Dict[str, str], pos_mode: str) -> Path:
    """写单站 LLH 配置，供 base 轨迹和 rover SPP 候选使用。"""
    lines = [
        f"pos1-posmode={pos_mode}",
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
    destination.write_text("\n".join(lines), encoding="utf-8")
    return destination


def run_solver(engine_bin: Path, conf_path: Path, inputs: Tuple[Path, ...], output_path: Path, log_path: Path) -> None:
    """运行 RTKLIB 并校验返回码及非空输出；父目录会自动创建。"""
    if not engine_bin.exists():
        raise FileNotFoundError(f"solver binary not found: {engine_bin}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        os.chmod(engine_bin, 0o755)
    except OSError:
        pass

    command = [str(engine_bin), "-k", str(conf_path), "-o", str(output_path), *[str(x) for x in inputs]]
    with log_path.open("w", encoding="utf-8") as handle:
        process = subprocess.run(command, stdout=handle, stderr=handle, check=False)

    if process.returncode != 0:
        raise RuntimeError(f"solver failed with exit code {process.returncode}; see {log_path}")
    if not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError(f"solver did not produce a valid output file: {output_path}")


def load_baseline(path: Path, status_filter: str) -> pd.DataFrame:
    """读取 ENU baseline，并可按 Q=1/2/5 筛选。"""
    df = pd.read_csv(path, comment="%", sep=r"\s+", header=None, engine="python")
    if df.empty:
        raise ValueError(f"empty baseline file: {path}")

    df["dt"] = pd.to_datetime(df[0] + " " + df[1])
    for col in [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if status_filter != "all":
        q_value = {"fix": 1, "float": 2, "single": 5}[status_filter]
        df = df[df[5] == q_value]
    if df.empty:
        raise ValueError(f"no baseline epochs after status filter: {status_filter}")
    return df.set_index("dt")


def load_llh_solution(path: Path, status_filter: str = "all") -> pd.DataFrame:
    """读取 LLH 结果，并可按 RTKLIB Q 状态筛选。"""
    df = pd.read_csv(path, comment="%", sep=r"\s+", header=None, engine="python")
    if df.empty:
        raise ValueError(f"empty llh solution: {path}")

    df["dt"] = pd.to_datetime(df[0] + " " + df[1])
    for col in [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if status_filter != "all":
        q_value = {"fix": 1, "float": 2, "single": 5}[status_filter]
        df = df[df[5] == q_value]
    if df.empty:
        raise ValueError(f"no llh epochs after status filter: {status_filter}")
    return df.set_index("dt")


def select_best_movingbase(
    engine_bin: Path,
    options: Dict[str, str],
    rover_obs: Path,
    base_obs: Path,
    nav_map: Dict[str, Path],
    status_filter: str,
    work_dir: Path,
    log_dir: Path,
) -> Tuple[pd.DataFrame, dict]:
    """遍历导航和严格/宽松 moving-base 配置，选择质量最高结果。

    评分依次比较过滤后历元数、FIX 数、FLOAT 数和平均 ratio。
    """
    best_df: Optional[pd.DataFrame] = None
    best_meta: Optional[dict] = None
    best_score = (-1, -1, -1, -1.0)

    for idx, (nav_src, nav_tmp) in enumerate(nav_map.items(), start=1):
        for relaxed in (False, True):
            tag = f"nav{idx}_{'relaxed' if relaxed else 'strict'}"
            conf = build_movingbase_config(work_dir / f"mb_{tag}.conf", options, relaxed=relaxed)
            out = work_dir / f"mb_{tag}.dat"
            log = log_dir / f"rtk_traj_movingbase_{tag}.log"
            try:
                run_solver(engine_bin, conf, (rover_obs, base_obs, nav_tmp), out, log)
                df = load_baseline(out, status_filter=status_filter)
            except Exception:
                continue

            q = pd.to_numeric(df[5], errors="coerce")
            fix_count = int((q == 1).sum())
            float_count = int((q == 2).sum())
            ratio_mean = float(pd.to_numeric(df[14], errors="coerce").replace(999.9, np.nan).mean())
            if np.isnan(ratio_mean):
                ratio_mean = 0.0
            score = (len(df), fix_count, float_count, ratio_mean)
            if score > best_score:
                best_score = score
                best_df = df
                best_meta = {
                    "nav_source": nav_src,
                    "relaxed_pass": relaxed,
                    "log": str(log.resolve()),
                    "epochs": len(df),
                    "fix": fix_count,
                }

    if best_df is None or best_meta is None:
        raise RuntimeError("all moving-base candidate solutions failed")
    return best_df, best_meta


def select_best_llh(
    stage_name: str,
    engine_bin: Path,
    options: Dict[str, str],
    obs_tmp: Path,
    nav_map: Dict[str, Path],
    pos_modes: Sequence[str],
    status_filter: str,
    work_dir: Path,
    log_dir: Path,
) -> Tuple[pd.DataFrame, dict]:
    """遍历导航和定位模式，按历元数及有效 Q 数选择最佳 LLH。"""
    best_df: Optional[pd.DataFrame] = None
    best_meta: Optional[dict] = None
    best_score = (-1, -1)

    for idx, (nav_src, nav_tmp) in enumerate(nav_map.items(), start=1):
        for pos_mode in pos_modes:
            tag = f"{stage_name}_nav{idx}_{pos_mode}"
            conf = build_llh_config(work_dir / f"{tag}.conf", options, pos_mode=pos_mode)
            out = work_dir / f"{tag}.pos"
            log = log_dir / f"rtk_traj_{tag}.log"
            try:
                run_solver(engine_bin, conf, (obs_tmp, nav_tmp), out, log)
                df = load_llh_solution(out, status_filter=status_filter)
            except Exception:
                continue

            q = pd.to_numeric(df[5], errors="coerce")
            valid_count = int((q >= 1).sum())
            score = (len(df), valid_count)
            if score > best_score:
                best_score = score
                best_df = df
                best_meta = {
                    "nav_source": nav_src,
                    "pos_mode": pos_mode,
                    "log": str(log.resolve()),
                    "epochs": len(df),
                }

    if best_df is None or best_meta is None:
        raise RuntimeError(f"all {stage_name} candidate solutions failed")
    return best_df, best_meta


def build_merged(baseline_df: pd.DataFrame, base_df: pd.DataFrame) -> pd.DataFrame:
    """重命名列并按完全相同时间戳内连接 baseline 与 base LLH。"""
    left = baseline_df.rename(
        columns={
            2: "e",
            3: "n",
            4: "u",
            5: "Q",
            6: "ns",
            7: "sde",
            8: "sdn",
            9: "sdu",
            10: "sden",
            11: "sdnu",
            12: "sdue",
            13: "age",
            14: "ratio",
        }
    )
    right = base_df.rename(columns={2: "lat_base", 3: "lon_base", 4: "h_base"})
    merged = left.join(right[["lat_base", "lon_base", "h_base"]], how="inner")
    if merged.empty:
        raise ValueError("no aligned epochs between moving-baseline and base trajectory")
    return merged


def enu_to_rover_llh(merged: pd.DataFrame) -> pd.DataFrame:
    """把 rover 相对 base 的 ENU 向量转换并叠加为 WGS84 LLH。

    先把 base LLH 转 ECEF，再旋转 ENU 增量，最后迭代反算经纬高。
    """
    base_lat = np.deg2rad(merged["lat_base"].to_numpy())
    base_lon = np.deg2rad(merged["lon_base"].to_numpy())
    base_h = merged["h_base"].to_numpy()

    sin_lat = np.sin(base_lat)
    cos_lat = np.cos(base_lat)
    sin_lon = np.sin(base_lon)
    cos_lon = np.cos(base_lon)

    n = WGS84_A / np.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    x0 = (n + base_h) * cos_lat * cos_lon
    y0 = (n + base_h) * cos_lat * sin_lon
    z0 = (n * (1.0 - WGS84_E2) + base_h) * sin_lat

    e = merged["e"].to_numpy()
    north = merged["n"].to_numpy()
    u = merged["u"].to_numpy()

    x = x0 + (-sin_lon * e) + (-sin_lat * cos_lon * north) + (cos_lat * cos_lon * u)
    y = y0 + (cos_lon * e) + (-sin_lat * sin_lon * north) + (cos_lat * sin_lon * u)
    z = z0 + (cos_lat * north) + (sin_lat * u)

    lon = np.arctan2(y, x)
    p = np.sqrt(x * x + y * y)
    lat = np.arctan2(z, p * (1.0 - WGS84_E2))
    for _ in range(8):
        sin_lat2 = np.sin(lat)
        n2 = WGS84_A / np.sqrt(1.0 - WGS84_E2 * sin_lat2 * sin_lat2)
        alt = p / np.maximum(np.cos(lat), 1e-12) - n2
        lat = np.arctan2(z, p * (1.0 - WGS84_E2 * n2 / (n2 + alt)))
    sin_lat2 = np.sin(lat)
    n2 = WGS84_A / np.sqrt(1.0 - WGS84_E2 * sin_lat2 * sin_lat2)
    alt = p / np.maximum(np.cos(lat), 1e-12) - n2

    merged = merged.copy()
    merged["lat"] = np.rad2deg(lat)
    merged["lon"] = np.rad2deg(lon)
    merged["h"] = alt
    return merged


def normalize_llh_output(df: pd.DataFrame) -> pd.DataFrame:
    """把 RTKLIB 数字列统一为命名的 LLH/Q/精度字段。"""
    out = pd.DataFrame(index=df.index)
    out["lat"] = pd.to_numeric(df[2], errors="coerce")
    out["lon"] = pd.to_numeric(df[3], errors="coerce")
    out["h"] = pd.to_numeric(df[4], errors="coerce")
    out["Q"] = pd.to_numeric(df[5], errors="coerce")
    out["ns"] = pd.to_numeric(df[6], errors="coerce")
    out["sdn"] = pd.to_numeric(df[7], errors="coerce")
    out["sde"] = pd.to_numeric(df[8], errors="coerce")
    out["sdu"] = pd.to_numeric(df[9], errors="coerce")
    out["sden"] = pd.to_numeric(df[10], errors="coerce")
    out["sdue"] = pd.to_numeric(df[11], errors="coerce")
    out["sdnu"] = pd.to_numeric(df[12], errors="coerce")
    out["age"] = pd.to_numeric(df[13], errors="coerce")
    out["ratio"] = pd.to_numeric(df[14], errors="coerce")
    return out


def fill_with_spp(
    rtk_llh_df: pd.DataFrame,
    rover_spp_df: pd.DataFrame,
    status_filter: str,
) -> Tuple[pd.DataFrame, int]:
    """仅在缺失时间戳处追加 rover 单点解，并返回新增历元数。

    已有 RTK 历元永远优先，不会被 SPP 覆盖；状态过滤同样应用于回填候选。
    """
    spp = rover_spp_df.copy()
    if status_filter != "all":
        q_value = {"fix": 1, "float": 2, "single": 5}[status_filter]
        spp = spp[pd.to_numeric(spp[5], errors="coerce") == q_value]
    if spp.empty:
        return normalize_llh_output(rtk_llh_df), 0

    rtk_norm = pd.DataFrame(index=rtk_llh_df.index)
    rtk_norm["lat"] = rtk_llh_df["lat"]
    rtk_norm["lon"] = rtk_llh_df["lon"]
    rtk_norm["h"] = rtk_llh_df["h"]
    for key in ["Q", "ns", "sdn", "sde", "sdu", "sden", "sdue", "sdnu", "age", "ratio"]:
        rtk_norm[key] = pd.to_numeric(rtk_llh_df[key], errors="coerce")

    spp_norm = normalize_llh_output(spp)
    missing_idx = spp_norm.index.difference(rtk_norm.index)
    if len(missing_idx) == 0:
        return rtk_norm.sort_index(), 0

    combined = pd.concat([rtk_norm, spp_norm.loc[missing_idx]], axis=0).sort_index()
    return combined, int(len(missing_idx))


def save_rtk_trajectory(path: Path, merged: pd.DataFrame) -> Path:
    """以 RTKLIB 风格 LLH 表头和固定精度覆盖写出融合轨迹。"""
    lines = [
        "% program   : Robust RTK trajectory fusion",
        "% coordinate: lat/lon/height=WGS84/ellipsoidal",
        "% (Q=1:fix,2:float,3:sbas,4:dgps,5:single,6:ppp,ns=# of satellites)",
        "%  GPST                  latitude(deg) longitude(deg)  height(m)   Q  ns   sdn(m)   sde(m)   sdu(m)  sdne(m)  sdeu(m)  sdun(m) age(s)  ratio",
    ]

    for dt, row in merged.iterrows():
        lines.append(
            f"{dt.strftime('%Y/%m/%d %H:%M:%S')}.000 "
            f"{row['lat']:13.9f} {row['lon']:13.9f} {row['h']:10.4f} "
            f"{int(row['Q']) if not np.isnan(row['Q']) else 0:3d} "
            f"{int(row['ns']) if not np.isnan(row['ns']) else 0:3d} "
            f"{row['sdn']:8.4f} {row['sde']:8.4f} {row['sdu']:8.4f} "
            f"{row['sden']:8.4f} {row['sdue']:8.4f} {row['sdnu']:8.4f} "
            f"{row['age']:6.2f} {row['ratio']:6.1f}"
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def main(argv=None) -> int:
    """运行完整候选解算、融合和可选 SPP 回填，打印选择摘要。"""
    config_module, io_module = load_helpers()
    args = build_parser().parse_args(argv)
    config = config_module.load_config(args.config)

    rover_obs, base_obs, nav_candidates = resolve_inputs(args)
    output = resolve_output(args.output)
    io_module.check_files([rover_obs, base_obs, *nav_candidates])

    output_path = Path(output)
    log_dir = ROOT / "outputs" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    options = resolve_solver_options(config, args.base_pos_mode)
    engine_bin = Path(args.engine_bin or config["engine_bin"]).resolve()

    with tempfile.TemporaryDirectory(prefix="rtk_traj_work_") as temp_dir:
        work_dir = Path(temp_dir)
        rover_obs_tmp = io_module.sanitize_rinex(rover_obs, "rover_obs", work_dir)
        base_obs_tmp = io_module.sanitize_rinex(base_obs, "base_obs", work_dir)

        nav_map: Dict[str, Path] = {}
        for idx, nav_src in enumerate(nav_candidates, start=1):
            nav_map[nav_src] = io_module.sanitize_rinex(nav_src, f"nav_{idx}", work_dir)

        baseline_df, baseline_meta = select_best_movingbase(
            engine_bin=engine_bin,
            options=options,
            rover_obs=rover_obs_tmp,
            base_obs=base_obs_tmp,
            nav_map=nav_map,
            status_filter=args.status_filter,
            work_dir=work_dir,
            log_dir=log_dir,
        )

        base_df, base_meta = select_best_llh(
            stage_name="base",
            engine_bin=engine_bin,
            options=options,
            obs_tmp=base_obs_tmp,
            nav_map=nav_map,
            pos_modes=unique_non_empty([args.base_pos_mode, "single"]),
            status_filter="all",
            work_dir=work_dir,
            log_dir=log_dir,
        )

        merged = build_merged(baseline_df, base_df)
        rover_rtk = enu_to_rover_llh(merged)

        spp_added_epochs = 0
        if args.disable_spp_fallback:
            output_df = normalize_llh_output(rover_rtk)
            rover_meta = None
        else:
            rover_spp_df, rover_meta = select_best_llh(
                stage_name="rover",
                engine_bin=engine_bin,
                options=options,
                obs_tmp=rover_obs_tmp,
                nav_map=nav_map,
                pos_modes=["kinematic", "single"],
                status_filter="all",
                work_dir=work_dir,
                log_dir=log_dir,
            )
            output_df, spp_added_epochs = fill_with_spp(rover_rtk, rover_spp_df, args.status_filter)

        save_rtk_trajectory(output_path, output_df)

    summary = {
        "output": str(output_path.resolve()),
        "epochs": int(len(output_df)),
        "epochs_from_rtk": int(len(rover_rtk)),
        "epochs_added_by_spp_fallback": int(spp_added_epochs),
        "status_filter": args.status_filter,
        "base_pos_mode": args.base_pos_mode,
        "movingbase_choice": baseline_meta,
        "base_choice": base_meta,
        "spp_fallback_enabled": not args.disable_spp_fallback,
    }
    if not args.disable_spp_fallback and rover_meta is not None:
        summary["rover_fallback_choice"] = rover_meta

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
