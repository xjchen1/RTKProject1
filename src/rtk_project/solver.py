import logging
import os
import subprocess
import time
from pathlib import Path


class NavigationSolver:
    def __init__(self, engine_bin: str, solver_config: dict):
        self.engine_bin = Path(engine_bin).resolve()
        self.solver_config = solver_config

    def compile_instruction_set(self, destination: Path) -> Path:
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
    try:
        lines = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return "initializing"

    for line in reversed(lines):
        if "processing" in line.lower():
            return line.strip()[-40:]
    return "processing"
