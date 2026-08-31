"""Create a detail-zoom version of the signed-mileage figures.

The formal epoch data and all CSV statistics remain unchanged.  The zoomed
figures use a symmetric ±12 m display range; triangles and panel annotations
identify epochs outside the visible range.  Full-range copies are retained
alongside the zoomed figures for auditability.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import sys

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.signed_mileage_analysis import (  # noqa: E402
    load_analysis_inputs,
    plot_signed_error_mileage,
)


OUTPUT_ROOT = ROOT / "outputs/环形道/revised_analysis/signed_cross_track"
ZOOM_LIMIT_M = 12.0


def main() -> None:
    inputs = load_analysis_inputs(ROOT)
    binned = pd.read_csv(
        OUTPUT_ROOT / "signed_vertical_track_error_binned_50m.csv",
        encoding="utf-8-sig",
    )
    intervals = pd.read_csv(
        OUTPUT_ROOT / "spatial_bias_candidate_intervals.csv",
        encoding="utf-8-sig",
    )

    pairs = [
        (
            OUTPUT_ROOT / "signed_vertical_track_error_vs_official_mileage.png",
            OUTPUT_ROOT / "signed_vertical_track_error_vs_official_mileage_full_range.png",
            False,
        ),
        (
            OUTPUT_ROOT
            / "signed_vertical_track_error_vs_official_mileage_diagnostic.png",
            OUTPUT_ROOT
            / "signed_vertical_track_error_vs_official_mileage_diagnostic_full_range.png",
            True,
        ),
    ]
    for current, full_range, show_candidates in pairs:
        if not full_range.exists():
            shutil.copy2(current, full_range)
        plot_signed_error_mileage(
            inputs.frames,
            binned,
            intervals,
            inputs.loop_length_m,
            (2280.0, 6380.0),
            current,
            show_candidates=show_candidates,
            y_limit_m=ZOOM_LIMIT_M,
        )
        print(current)
        print(f"  full-range backup: {full_range}")


if __name__ == "__main__":
    main()
