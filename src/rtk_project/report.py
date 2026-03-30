import logging
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


def configure_matplotlib(style: str) -> None:
    plt.rcParams["font.sans-serif"] = ["Arial Unicode MS", "SimHei"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.style.use(style)


def generate_report(data_path: str, figure_path: str, show: bool = False) -> dict:
    df = pd.read_csv(data_path, comment="%", sep=r"\s+", header=None, engine="python")
    baseline_len = np.sqrt(df[2] ** 2 + df[3] ** 2 + df[4] ** 2)
    q_status = df[5]
    fix_mask = q_status == 1

    total = len(df)
    if total == 0:
        raise ValueError("empty solution file")

    fix_rate = fix_mask.sum() / total * 100
    fixed_mean = float(baseline_len[fix_mask].mean()) if fix_mask.any() else None
    fixed_std_mm = float(baseline_len[fix_mask].std() * 1000) if fix_mask.any() else None

    fig = plt.figure(figsize=(12, 6))
    plt.plot(df.index, baseline_len, color="#95a5a6", lw=1, label="Raw Sequence", alpha=0.5)
    if fix_mask.any():
        plt.scatter(
            df.index[fix_mask],
            baseline_len[fix_mask],
            color="#2c3e50",
            s=4,
            label="Fixed Solution",
            zorder=3,
        )

    plt.title("GNSS Dynamic Baseline Stability")
    plt.ylabel("Baseline (m)")
    plt.xlabel("Epoch")
    plt.legend()
    plt.grid(True, linestyle=":", alpha=0.5)
    plt.tight_layout()
    plt.savefig(figure_path, dpi=150)
    if show:
        plt.show()
    plt.close(fig)

    summary = {
        "epochs": total,
        "fix_rate": fix_rate,
        "fixed_baseline_mean_m": fixed_mean,
        "fixed_baseline_std_mm": fixed_std_mm,
        "solution_file": str(Path(data_path).resolve()),
        "figure_file": str(Path(figure_path).resolve()),
    }
    logging.info("report generated: %s", summary["figure_file"])
    return summary
