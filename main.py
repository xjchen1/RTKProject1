from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.cli import main


if __name__ == "__main__":
    raise SystemExit(
        main(
            [
                "--config",
                str(ROOT / "rtk_config.json"),
                "solve",
                "--rover",
                "SEPT2550.25O",
                "--base",
                "base2550.25O",
                "--nav",
                "base2550.25P",
            ]
        )
    )
