"""生成环形道三车的 RTKLIB LLH 绝对轨迹候选。

============================== 常用调整区 ==============================
数据迁移时修改求解器、数据/输出目录和 ``STATIONS``。每项依次为输出标签、
本车观测、可选基站观测、导航文件和定位模式。主站使用 single；两个从站以
主站观测为基准使用 kinematic。运行会覆盖 .pos、日志、配置和汇总 JSON。
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

import pandas as pd


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import load_llh_solution  # noqa: E402


ENGINE_BIN = ROOT / "rnx2rtkp"
DATA_DIR = ROOT / "data" / "环形道"
RESULT_DIR = ROOT / "outputs" / "环形道" / "results" / "rtk_absolute"
LOG_DIR = ROOT / "outputs" / "环形道" / "logs" / "rtk_absolute"

MAIN_OBS = DATA_DIR / "环形道主站原始数据NMNE17310001U_2026-04-16_07-48-56.26O"
MAIN_NAV = DATA_DIR / "环形道主站原始数据NMNE17310001U_2026-04-16_07-48-56.26N"
ROVER1_OBS = DATA_DIR / "环形道从站1原始数据NMPM17510019U_2026-04-16_07-46-12.26O"
ROVER2_OBS = DATA_DIR / "环形道从站2原始数据NMPM17490017E_2026-04-16_07-45-50.26O"

STATIONS = [
    ("主站_RTK绝对轨迹", MAIN_OBS, None, MAIN_NAV, "single"),
    ("从站1_RTK绝对轨迹", ROVER1_OBS, MAIN_OBS, MAIN_NAV, "kinematic"),
    ("从站2_RTK绝对轨迹", ROVER2_OBS, MAIN_OBS, MAIN_NAV, "kinematic"),
]


def build_rtk_llh_config(path: Path, pos_mode: str) -> Path:
    """写出多系统双频 LLH 配置；高程为 WGS84 椭球高。"""
    lines = [
        f"pos1-posmode={pos_mode}",
        "pos1-frequency=l1+l2",
        "pos1-soltype=forward",
        "pos1-elmask=15",
        "pos1-dynamics=off",
        "pos1-ionoopt=brdc",
        "pos1-tropopt=saas",
        "pos1-sateph=brdc",
        "pos1-navsys=63",
        "pos2-armode=fix-and-hold",
        "pos2-arthres=3.0",
        "pos2-gloarmode=on",
        "pos2-bdsarmode=on",
        "ant2-postype=single",
        "out-solformat=llh",
        "out-outhead=on",
        "out-outopt=on",
        "out-timesys=gpst",
        "out-timeform=hms",
        "out-timendec=3",
        "out-height=ellipsoidal",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def solve_station(label: str, obs: Path, base_obs: Optional[Path], nav: Path, pos_mode: str) -> dict:
    """运行一辆车的 absolute LLH 解算并汇总 Q 状态比例。

    ``base_obs=None`` 时命令只有 obs+nav；否则为 rover obs+base obs+nav。
    """
    output = RESULT_DIR / f"{label}.pos"
    log = LOG_DIR / f"{label}.log"
    config = LOG_DIR / f"{label}.conf"
    build_rtk_llh_config(config, pos_mode)

    inputs = [obs]
    if base_obs is not None:
        inputs.append(base_obs)
    inputs.append(nav)

    command = [str(ENGINE_BIN), "-k", str(config), "-o", str(output), *[str(path) for path in inputs]]
    with log.open("w", encoding="utf-8") as handle:
        process = subprocess.run(command, stdout=handle, stderr=handle, check=False)

    if process.returncode != 0:
        raise RuntimeError(f"{label} RTK solve failed with exit code {process.returncode}; see {log}")
    if not output.exists() or output.stat().st_size == 0:
        raise RuntimeError(f"{label} RTK solve did not produce output: {output}")

    df = load_llh_solution(output, status_filter="all")
    q = pd.to_numeric(df.get("Q"), errors="coerce")
    return {
        "label": label,
        "output": str(output.resolve()),
        "log": str(log.resolve()),
        "epochs": int(len(df)),
        "start": str(df.index.min()),
        "end": str(df.index.max()),
        "fix_rate_percent": float((q == 1).sum() / q.notna().sum() * 100.0) if q.notna().any() else None,
        "float_rate_percent": float((q == 2).sum() / q.notna().sum() * 100.0) if q.notna().any() else None,
        "single_rate_percent": float((q == 5).sum() / q.notna().sum() * 100.0) if q.notna().any() else None,
        "base_obs": str(base_obs.resolve()) if base_obs is not None else None,
        "pos_mode": pos_mode,
    }


def main() -> int:
    """检查三车输入、执行 ``STATIONS`` 全部任务并写出汇总。"""
    if not ENGINE_BIN.exists():
        raise FileNotFoundError(f"missing solver binary: {ENGINE_BIN}")
    os.chmod(ENGINE_BIN, 0o755)
    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    missing = []
    for _, obs, base_obs, nav, _ in STATIONS:
        for path in [obs, nav, base_obs]:
            if path is not None and not path.exists():
                missing.append(str(path))
    if missing:
        raise FileNotFoundError("missing input files: " + ", ".join(missing))

    summaries = [solve_station(label, obs, base_obs, nav, pos_mode) for label, obs, base_obs, nav, pos_mode in STATIONS]
    summary_path = RESULT_DIR / "环形道_RTK绝对轨迹解算汇总.json"
    summary_path.write_text(json.dumps({"summaries": summaries}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"summary": str(summary_path), "summaries": summaries}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
