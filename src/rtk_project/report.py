"""统计 RTKLIB ENU 基线结果并生成稳定性图。

输入采用 RTKLIB 带日期、时间、E/N/U、Q 状态列的空白分隔格式。输出为
一张 PNG（或调用方指定格式）和包含历元数、FIX 率、固定解均值/标准差的
摘要字典；本模块不重新运行 GNSS 解算。
"""

import logging
from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


# RTKLIB Q 状态码。正式 FIX 率只把 Q=1 计为固定解。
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
    """设置中文字体候选、负号显示和 Matplotlib 全局样式。"""
    plt.rcParams["font.sans-serif"] = ["Arial Unicode MS", "SimHei"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.style.use(style)


def generate_report(data_path: str, figure_path: str, show: bool = False) -> dict:
    """从 ENU 解算文件生成基线稳定性图和摘要指标。

    第 2–4 列按米解释为 E/N/U，第 5 列为 RTKLIB Q 状态。三维基线长度为
    ``sqrt(E² + N² + U²)``；固定解标准差在返回前由米换算为毫米。若所有
    时间戳都能解析，横轴使用 GPST 时间，否则退回历元序号。

    ``figure_path`` 会被覆盖；``show=True`` 还会显示交互窗口。没有任何有效
    E/N/U/Q 行时抛出 ``ValueError``。返回字典可直接序列化为 JSON。
    """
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
    # E/N/U 单位都是米，因此三维欧氏模长也以米为单位。
    baseline_len = np.sqrt(e**2 + n**2 + u**2)
    fix_mask = q_status == 1

    total = len(baseline_len)
    if total == 0:
        raise ValueError("empty solution file")

    fix_rate = fix_mask.sum() / total * 100
    fixed_mean = float(baseline_len[fix_mask].mean()) if fix_mask.any() else None
    # Pandas std() 默认使用样本标准差；乘 1000 后用毫米表达固定解离散度。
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
