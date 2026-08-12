"""重算环形道主站到两个从站的全程 moving-base ENU baseline。

============================== 常用调整区 ==============================
换数据时修改 ``ENGINE_BIN``、``DATA_DIR``、四个 RINEX 路径、起止时间和
``BASELINES`` 车辆组合。日期格式为 YYYY/MM/DD，时间为 HH:MM:SS。
运行会覆盖对应 .dat、.log、.conf 和汇总 JSON；baseline 方向为 base→rover。
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import load_baseline_solution  # noqa: E402


ENGINE_BIN = ROOT / "rnx2rtkp"
DATA_DIR = ROOT / "data" / "环形道"
RESULT_DIR = ROOT / "outputs" / "环形道" / "results"
LOG_DIR = ROOT / "outputs" / "环形道" / "logs"

BASE_OBS = DATA_DIR / "环形道主站原始数据NMNE17310001U_2026-04-16_07-48-56.26O"
BASE_NAV = DATA_DIR / "环形道主站原始数据NMNE17310001U_2026-04-16_07-48-56.26N"
ROVER1_OBS = DATA_DIR / "环形道从站1原始数据NMPM17510019U_2026-04-16_07-46-12.26O"
ROVER2_OBS = DATA_DIR / "环形道从站2原始数据NMPM17490017E_2026-04-16_07-45-50.26O"

START_DATE = "2026/04/16"
START_TIME = "07:00:00"
END_DATE = "2026/04/16"
END_TIME = "07:45:00"

BASELINES = [
    ("主站_从站1_全程_0700_0745_ON", ROVER1_OBS),
    ("主站_从站2_全程_0700_0745_ON", ROVER2_OBS),
]


def build_config(path: Path) -> Path:
    """写出本实验锁定的 GPS 双频 moving-base ENU 配置。

    当前 ``navsys=1`` 只启用 GPS，模糊度采用 fix-and-hold；这些值会影响
    正式解算结果，不应仅为了让结果“更好看”而随意修改。
    """
    lines = [
        "pos1-posmode=movingbase",
        "pos1-frequency=l1+l2",
        "pos1-soltype=forward",
        "pos1-elmask=15",
        "pos1-dynamics=off",
        "pos1-ionoopt=brdc",
        "pos1-tropopt=saas",
        "pos1-sateph=brdc",
        "pos1-navsys=1",
        "pos2-armode=fix-and-hold",
        "pos2-arthres=3.0",
        "pos2-gloarmode=off",
        "pos2-bdsarmode=off",
        "ant2-postype=single",
        "out-solformat=enu",
        "out-outhead=on",
        "out-outopt=on",
        "out-timesys=gpst",
        "out-timeform=hms",
        "out-timendec=3",
        "out-height=ellipsoidal",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def solve_baseline(label: str, rover_obs: Path) -> dict:
    """解算一组主从站并返回历元、Q 比例和三维 baseline 长度摘要。"""
    output = RESULT_DIR / f"{label}.dat"
    log = LOG_DIR / f"{label}.log"
    config = LOG_DIR / f"{label}.conf"
    build_config(config)

    command = [
        str(ENGINE_BIN),
        "-k",
        str(config),
        "-ts",
        START_DATE,
        START_TIME,
        "-te",
        END_DATE,
        END_TIME,
        "-o",
        str(output),
        str(rover_obs),
        str(BASE_OBS),
        str(BASE_NAV),
    ]
    with log.open("w", encoding="utf-8") as handle:
        process = subprocess.run(command, stdout=handle, stderr=handle, check=False)

    if process.returncode != 0:
        raise RuntimeError(f"{label} moving-base solve failed with exit code {process.returncode}; see {log}")
    if not output.exists() or output.stat().st_size == 0:
        raise RuntimeError(f"{label} moving-base solve did not produce output: {output}")

    df = load_baseline_solution(output, status_filter="all")
    q = pd.to_numeric(df["Q"], errors="coerce")
    length = np.sqrt(df["e"] ** 2 + df["n"] ** 2 + df["u"] ** 2)
    return {
        "label": label,
        "output": str(output.resolve()),
        "log": str(log.resolve()),
        "config": str(config.resolve()),
        "epochs": int(len(df)),
        "start": str(df.index.min()),
        "end": str(df.index.max()),
        "q_fix": int((q == 1).sum()),
        "q_float": int((q == 2).sum()),
        "q_single": int((q == 5).sum()),
        "fix_rate_percent": float((q == 1).sum() / q.notna().sum() * 100.0),
        "float_rate_percent": float((q == 2).sum() / q.notna().sum() * 100.0),
        "single_rate_percent": float((q == 5).sum() / q.notna().sum() * 100.0),
        "baseline_length_mean_m": float(length.mean()),
        "baseline_length_min_m": float(length.min()),
        "baseline_length_max_m": float(length.max()),
    }


def main() -> int:
    """校验全部输入，依次重算两个从站并覆盖写出汇总 JSON。"""
    if not ENGINE_BIN.exists():
        raise FileNotFoundError(f"missing solver binary: {ENGINE_BIN}")
    os.chmod(ENGINE_BIN, 0o755)
    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    inputs = [BASE_OBS, BASE_NAV, *(rover for _, rover in BASELINES)]
    missing = [str(path) for path in inputs if not path.exists()]
    if missing:
        raise FileNotFoundError("missing input files: " + ", ".join(missing))

    summaries = [solve_baseline(label, rover_obs) for label, rover_obs in BASELINES]
    summary_path = RESULT_DIR / "环形道_movingbase_全程_0700_0745_ON_重算汇总.json"
    summary_path.write_text(json.dumps({"summaries": summaries}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"summary": str(summary_path), "summaries": summaries}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
