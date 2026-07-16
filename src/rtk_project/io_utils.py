import shutil
from pathlib import Path
from typing import List


def check_files(file_list: List[str]) -> None:
    missing = [path for path in file_list if not Path(path).exists()]
    if missing:
        raise FileNotFoundError(f"missing input files: {', '.join(missing)}")


def sanitize_rinex(src: str, tag: str, work_dir: Path) -> Path:
    source = Path(src)
    destination = work_dir / f"rinex_{tag}.tmp"

    with source.open("r", encoding="latin-1") as f_in, destination.open(
        "w", encoding="latin-1"
    ) as f_out:
        header = f_in.readline()
        if "3.04" in header:
            header = header.replace("3.04", "3.03")
        f_out.write(header)
        shutil.copyfileobj(f_in, f_out)

    return destination
