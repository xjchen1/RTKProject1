from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


def load_solution(file_path: str) -> pd.DataFrame:
    df = pd.read_csv(file_path, comment="%", sep=r"\s+", header=None, engine="python")
    df["dt"] = pd.to_datetime(df[0] + " " + df[1])
    df = df.set_index("dt")
    result = df[[2, 3, 4, 5]].rename(columns={2: "E", 3: "N", 4: "U", 5: "Q"})
    result["Len"] = np.sqrt(result.E**2 + result.N**2 + result.U**2)
    return result


def run_validation(result_path: str, reference_path: str, figure_path: str, show: bool = False) -> dict:
    current = load_solution(result_path)
    reference = load_solution(reference_path)
    merged = current.join(reference, lsuffix="_m", rsuffix="_r", how="inner")

    if merged.empty:
        raise ValueError("no aligned epochs between result and reference")

    merged["de"] = (merged.E_m - merged.E_r) * 1000
    merged["dn"] = (merged.N_m - merged.N_r) * 1000
    merged["du"] = (merged.U_m - merged.U_r) * 1000
    merged["v_diff"] = np.sqrt(merged.de**2 + merged.dn**2 + merged.du**2)

    fig = plt.figure(figsize=(14, 12))
    gs = fig.add_gridspec(3, 2)

    ax1 = fig.add_subplot(gs[0, :])
    ax1.plot(merged.index, merged.Len_m, color="#1f77b4", lw=1.5, label="Current")
    ax1.plot(merged.index, merged.Len_r, color="#d62728", lw=1, ls="--", alpha=0.7, label="Reference")
    ax1.set_title("Baseline Length Comparison")
    ax1.set_ylabel("Length (m)")
    ax1.legend(loc="upper right")
    ax1.grid(True, alpha=0.3)

    ax2 = fig.add_subplot(gs[1, :])
    ax2.plot(merged.index, merged.de, label="dEast", alpha=0.8)
    ax2.plot(merged.index, merged.dn, label="dNorth", alpha=0.8)
    ax2.plot(merged.index, merged.du, label="dUp", alpha=0.8)
    ax2.axhline(0, color="black", lw=1)
    ax2.set_title("ENU Component Errors")
    ax2.set_ylabel("Error (mm)")
    ax2.set_ylim(-10, 10)
    ax2.legend(loc="upper right", ncol=3)
    ax2.grid(True, alpha=0.3)

    ax3 = fig.add_subplot(gs[2, 0])
    ax3.hist(merged.v_diff, bins=50, color="#2ca02c", alpha=0.7, edgecolor="white")
    ax3.set_title("3D Error Distribution")
    ax3.set_xlabel("Error (mm)")
    ax3.set_ylabel("Count")
    ax3.grid(axis="y", alpha=0.3)

    ax4 = fig.add_subplot(gs[2, 1])
    ax4.plot(merged.index, merged.v_diff, color="#7f7f7f", lw=0.8)
    ax4.axhline(merged.v_diff.mean(), color="red", ls="--", label="Mean")
    ax4.set_title("3D Vector Error")
    ax4.set_xlabel("Time")
    ax4.set_ylabel("Error (mm)")
    ax4.legend()
    ax4.grid(True, alpha=0.3)

    plt.tight_layout()
    plt.savefig(figure_path, dpi=150)
    if show:
        plt.show()
    plt.close(fig)

    return {
        "epochs": int(len(merged)),
        "mean_3d_error_mm": float(merged.v_diff.mean()),
        "std_3d_error_mm": float(merged.v_diff.std()),
        "max_3d_error_mm": float(merged.v_diff.max()),
        "fix_rate": float((merged.Q_m == 1).sum() / len(merged) * 100),
        "figure_file": str(Path(figure_path).resolve()),
    }
