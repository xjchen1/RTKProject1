"""输入文件检查和 RINEX 兼容性预处理。

这里不修改原始观测文件。需要兼容旧版 RTKLIB 时，``sanitize_rinex``
会在工作目录生成临时副本，再由求解器读取该副本。
"""

import shutil
from pathlib import Path
from typing import List


def check_files(file_list: List[str]) -> None:
    """一次检查所有输入路径，缺失时集中抛出 ``FileNotFoundError``。

    参数可以同时包含观测文件、导航文件和其他必需输入；函数只检查路径
    是否存在，不判断格式或内容是否有效。
    """
    missing = [path for path in file_list if not Path(path).exists()]
    if missing:
        raise FileNotFoundError(f"missing input files: {', '.join(missing)}")


def sanitize_rinex(src: str, tag: str, work_dir: Path) -> Path:
    """生成供 RTKLIB 使用的 RINEX 临时副本。

    当前兼容处理仅把首行的 RINEX 3.04 版本标记改为 3.03，其余内容按
    Latin-1 原样复制。``tag`` 用于区分 rover/base/nav 等临时文件；
    ``work_dir`` 必须已经存在。同名临时文件会被覆盖，原文件不会改变。
    """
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
