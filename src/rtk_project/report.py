import logging
from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


STATUS_LABELS = {
    1: "Fix (Q=1)",
    2: "Float (Q=2)",
    3: "SBAS (Q=3)",
    4: "DGPS (Q=4)",
    5: "Single (Q=5)",
    6: "PPP (Q=6)",
}

STATUS_COLORS = {
    1: "#2ecc71",
    2: "#f1c40f",
    3: "#3498db",
    4: "#9b59b6",
    5: "#e74c3c",
    6: "#1abc9c",
    "other": "#7f8c8d",
}


def configure_matplotlib(style: str) -> None:
    plt.rcParams["font.sans-serif"] = ["Arial Unicode MS", "SimHei"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.style.use(style)


def generate_report(data_path: str, figure_path: str, show: bool = False) -> dict:
    df = pd.read_csv(data_path, comment="%", sep=r"\s+", header=None, engine="python")
    e = pd.to_numeric(df[2], errors="coerce")
    n = pd.to_numeric(df[3], errors="coerce")
    u = pd.to_numeric(df[4], errors="coerce")
    q_status = pd.to_numeric(df[5], errors="coerce")
    timestamps = pd.to_datetime(
        df[0].astype(str) + " " + df[1].astype(str),
        format="%Y/%m/%d %H:%M:%S.%f",
        errors="coerce",
    )

    valid_mask = e.notna() & n.notna() & u.notna() & q_status.notna()
    if not valid_mask.any():
        raise ValueError("no valid solution rows found")

    e = e[valid_mask]
    n = n[valid_mask]
    u = u[valid_mask]
    q_status = q_status[valid_mask].astype(int)
    timestamps = timestamps[valid_mask]
    baseline_len = np.sqrt(e**2 + n**2 + u**2)
    fix_mask = q_status == 1

    total = len(baseline_len)
    if total == 0:
        raise ValueError("empty solution file")

    fix_rate = fix_mask.sum() / total * 100
    fixed_mean = float(baseline_len[fix_mask].mean()) if fix_mask.any() else None
    fixed_std_mm = float(baseline_len[fix_mask].std() * 1000) if fix_mask.any() else None

    fig = plt.figure(figsize=(12, 6))
    use_time_axis = timestamps.notna().all()
    if use_time_axis:
        x_axis = timestamps
        x_label = "Time (GPST)"
    else:
        x_axis = np.arange(total)
        x_label = "Epoch"

    plt.plot(x_axis, baseline_len, color="#bdc3c7", lw=0.8, label="Baseline", alpha=0.6)

    for status in sorted(q_status.unique()):
        status_mask = q_status == status
        if not status_mask.any():
            continue
        color = STATUS_COLORS.get(status, STATUS_COLORS["other"])
        label = STATUS_LABELS.get(status, f"Other (Q={status})")
        plt.scatter(
            x_axis[status_mask],
            baseline_len[status_mask],
            color=color,
            s=7,
            label=label,
            alpha=0.85,
            zorder=3,
        )

    plt.title("GNSS Dynamic Baseline Stability")
    plt.ylabel("Baseline (m)")
    plt.xlabel(x_label)
    if use_time_axis:
        ax = plt.gca()
        ax.xaxis.set_major_locator(mdates.AutoDateLocator())
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M:%S"))
        fig.autofmt_xdate()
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
        "x_axis": "time" if use_time_axis else "epoch",
        "solution_file": str(Path(data_path).resolve()),
        "figure_file": str(Path(figure_path).resolve()),
    }
    logging.info("report generated: %s", summary["figure_file"])
    return summary
