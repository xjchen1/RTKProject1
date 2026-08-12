"""支持通过 ``python -m rtk_project`` 启动统一命令行工具。

实际参数解析和命令分发位于 :mod:`rtk_project.cli`。这里仅把 CLI 的
返回码交给操作系统，不包含独立的解算逻辑。
"""

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())
