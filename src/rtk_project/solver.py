"""封装 RTKLIB ``rnx2rtkp`` 配置生成和子进程执行。

本模块只负责把项目配置翻译成 RTKLIB 指令、启动外部程序并检查输出。
RINEX 文件选择、结果评分和报告生成由上层 CLI 负责。
"""

import logging
import os
import subprocess
import time
from pathlib import Path


class NavigationSolver:
    """一个绑定 RTKLIB 可执行文件和解算配置的运行器。

    ``engine_bin`` 在构造时解析为绝对路径；``solver_config`` 对应项目配置
    中的 ``solver`` 字典。实例本身不创建目录，调用方应先准备输出和日志目录。
    """

    def __init__(self, engine_bin: str, solver_config: dict):
        """保存求解器路径和配置，暂不启动外部程序。"""
        self.engine_bin = Path(engine_bin).resolve()
        self.solver_config = solver_config

    def compile_instruction_set(self, destination: Path) -> Path:
        """把项目解算选项写成 RTKLIB 配置文件。

        输出固定采用 ENU 基线格式、GPST 时间和椭球高。若配置包含
        ``excluded_sats``，还会追加排除卫星列表。``destination`` 的父目录
        必须存在，同名文件会被覆盖；返回值就是写入后的路径。
        """
        cfg = self.solver_config
        instructions = [
            f"pos1-posmode={cfg['pos_mode']}",
            f"pos1-frequency={cfg['frequency']}",
            f"pos1-soltype={cfg['solution_type']}",
            f"pos1-elmask={cfg['elevation_mask']}",
            f"pos1-dynamics={cfg['dynamics']}",
            "pos1-ionoopt=brdc",
            "pos1-tropopt=saas",
            "pos1-sateph=brdc",
            f"pos1-navsys={cfg['navsys']}",
            f"pos2-armode={cfg['ambiguity_resolution']}",
            f"pos2-arthres={cfg['ratio_threshold']}",
            f"pos2-gloarmode={cfg['glonass_ar']}",
            f"pos2-bdsarmode={cfg['bds_ar']}",
            "ant2-postype=single",
            "out-solformat=enu",
            "out-outhead=on",
            "out-outopt=on",
            "out-timesys=gpst",
            "out-timeform=hms",
            "out-timendec=3",
            "out-height=ellipsoidal",
        ]
        excluded_sats = cfg.get("excluded_sats")
        if excluded_sats:
            instructions.append(f"pos1-exclsats={excluded_sats}")
        destination.write_text("\n".join(instructions), encoding="utf-8")
        return destination

    def run(self, rover: Path, base: Path, nav: Path, output_path: Path, log_path: Path) -> None:
        """运行一次 rover-base-nav 解算并校验输出文件。

        参数依次为流动站观测、基站观测、导航文件、解算结果路径和进程日志
        路径。配置文件固定读取 ``log_path.parent / 'solver.conf'``，因此调用
        前必须先执行 :meth:`compile_instruction_set` 写到同一目录。

        函数会尝试补充求解器可执行权限，每秒从日志读取一次进度。外部程序
        返回非零状态，或没有生成非空结果文件时抛出 ``RuntimeError``。
        """
        if not self.engine_bin.exists():
            raise FileNotFoundError(f"solver binary not found: {self.engine_bin}")

        try:
            os.chmod(self.engine_bin, 0o755)
        except OSError:
            logging.debug("chmod skipped for %s", self.engine_bin)

        start = time.time()
        command = [
            str(self.engine_bin),
            "-k",
            str(log_path.parent / "solver.conf"),
            "-o",
            str(output_path),
            str(rover),
            str(base),
            str(nav),
        ]

        logging.info("starting solver")
        with log_path.open("w", encoding="utf-8") as handle:
            process = subprocess.Popen(command, stdout=handle, stderr=handle)
            while process.poll() is None:
                elapsed = int(time.time() - start)
                status = _read_status(log_path)
                logging.info("solver running | elapsed=%ss | status=%s", elapsed, status)
                time.sleep(1)

        if process.returncode != 0:
            raise RuntimeError(
                f"solver failed with exit code {process.returncode}; see {log_path}"
            )

        if not output_path.exists() or output_path.stat().st_size == 0:
            raise RuntimeError(f"solver did not produce a valid output file: {output_path}")


def _read_status(log_path: Path) -> str:
    """从求解器日志末尾提取最近一条 processing 状态用于进度显示。"""
    try:
        lines = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return "initializing"

    for line in reversed(lines):
        if "processing" in line.lower():
            return line.strip()[-40:]
    return "processing"
