"""为命令行流程配置统一的控制台日志和文件日志。"""

import logging
from pathlib import Path


def setup_logging(log_dir: Path, verbose: bool = False) -> Path:
    """重置根日志器并返回本次使用的日志文件路径。

    ``verbose=False`` 时控制台显示 INFO 及以上级别，设为 True 后显示
    DEBUG；文件始终记录 DEBUG 及以上内容。函数会清除根日志器已有的
    handler，避免同一进程重复调用后每条消息打印多次。父目录会自动创建，
    ``rtk_tool.log`` 默认以写入模式打开并覆盖上次日志。
    """
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "rtk_tool.log"

    logger = logging.getLogger()
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.handlers.clear()

    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    console = logging.StreamHandler()
    console.setLevel(logging.DEBUG if verbose else logging.INFO)
    console.setFormatter(formatter)
    logger.addHandler(console)

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    return log_path
