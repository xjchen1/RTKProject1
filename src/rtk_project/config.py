"""加载和生成 RTKProject1 的 JSON 配置。

配置分为 RTKLIB 解算参数、输出目录和绘图设置三部分。用户 JSON 可以
只填写想覆盖的键，其余键继续采用 :data:`DEFAULT_CONFIG`。
"""

import json
from pathlib import Path
from typing import Optional


# ============================== 常用调整区 ==============================
# engine_bin：rnx2rtkp 可执行文件路径；换电脑或平台时通常需要修改。
# solver：传给 RTKLIB 的解算选项。elevation_mask 和 ratio_threshold 虽以
# 字符串保存，含义分别是度和模糊度固定比值阈值；修改会直接影响解算质量。
# outputs：所有相对目录均以运行命令时的当前目录为基准。
# plot.show：False 只保存图片；True 还会弹出绘图窗口，批处理时建议保持 False。
DEFAULT_CONFIG = {
    "engine_bin": "./rnx2rtkp",
    "solver": {
        "pos_mode": "movingbase",
        "frequency": "l1+l2",
        "solution_type": "forward",
        "elevation_mask": "15",
        "dynamics": "off",
        "navsys": "63",
        "ambiguity_resolution": "fix-and-hold",
        "ratio_threshold": "3.0",
        "glonass_ar": "on",
        "bds_ar": "on",
    },
    "outputs": {
        "root": "outputs",
        "results_dir": "results",
        "reports_dir": "reports",
        "figures_dir": "figures",
        "logs_dir": "logs",
    },
    "plot": {
        "show": False,
        "style": "ggplot",
    },
}


def load_config(config_path: Optional[str]) -> dict:
    """加载配置，并用用户 JSON 递归覆盖默认值。

    ``config_path`` 为空时返回默认配置的独立深拷贝；调用方修改返回值
    不会污染模块级默认值。文件不存在或 JSON 格式错误时，底层异常会直接
    传给调用方，便于定位配置问题。
    """
    config = json.loads(json.dumps(DEFAULT_CONFIG))
    if not config_path:
        return config

    path = Path(config_path)
    with path.open("r", encoding="utf-8") as handle:
        user_config = json.load(handle)

    _deep_merge(config, user_config)
    return config


def write_default_config(destination: str) -> Path:
    """把完整默认配置写到 ``destination``，并返回输出路径。

    父目录不存在时会自动创建；同名文件会被覆盖。输出使用 UTF-8 和缩进，
    因而可以直接复制后手工修改。
    """
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(DEFAULT_CONFIG, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    return path


def _deep_merge(base: dict, update: dict) -> None:
    """把 ``update`` 原地递归合并到 ``base``。

    两侧同名值均为字典时继续向下合并；其他类型直接以用户值替换。
    函数没有返回值，副作用就是修改传入的 ``base``。
    """
    for key, value in update.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value
