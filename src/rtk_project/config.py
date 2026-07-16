import json
from pathlib import Path
from typing import Optional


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
    config = json.loads(json.dumps(DEFAULT_CONFIG))
    if not config_path:
        return config

    path = Path(config_path)
    with path.open("r", encoding="utf-8") as handle:
        user_config = json.load(handle)

    _deep_merge(config, user_config)
    return config


def write_default_config(destination: str) -> Path:
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(DEFAULT_CONFIG, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    return path


def _deep_merge(base: dict, update: dict) -> None:
    for key, value in update.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value
