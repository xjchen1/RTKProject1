"""生成三车 signed d⊥—正式累计里程基础图与空间诊断产物。"""

from __future__ import annotations

from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import load_electronic_map  # noqa: E402
from rtk_project.signed_mileage_analysis import (  # noqa: E402
    build_analysis_notes,
    build_bin_edges,
    build_candidate_bins,
    derive_upper_half_station_range,
    load_analysis_inputs,
    merge_candidate_intervals,
    plot_signed_error_mileage,
    summarize_regions,
    summarize_vehicle_bins,
    symmetric_y_limit,
)
from rtk_project.utm_map_matching import build_fixed_utm_track  # noqa: E402


MAP_NAMES = (
    "1zT3合并总(无属性版)_pos_Pieces.txt",
    "new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt",
)
FIXED_UPPER_HALF = (2280.0, 6380.0)
CSV_ENCODING = "utf-8-sig"


def main(project_root: Path = ROOT) -> dict[str, Path]:
    """执行正式数据核对、统计、绘图和说明文件生成。"""
    project_root = Path(project_root).resolve()
    inputs = load_analysis_inputs(project_root)
    output_root = (
        project_root
        / "outputs/环形道/revised_analysis/signed_cross_track"
    )

    map_dir = project_root / "data/环形道/环形道电子地图"
    pieces = load_electronic_map(map_dir)
    track = build_fixed_utm_track(pieces, MAP_NAMES, epsg=32650)
    if abs(track.loop_length_m - inputs.loop_length_m) > 1e-6:
        raise ValueError(
            "manifest and electronic-map loop lengths differ: "
            f"{inputs.loop_length_m} vs {track.loop_length_m}"
        )
    derived_upper_half = derive_upper_half_station_range(
        track, expected_rounded=None
    )
    fixed_upper_half = derive_upper_half_station_range(
        track, expected_rounded=FIXED_UPPER_HALF
    )

    edges = build_bin_edges(inputs.loop_length_m, 50.0)
    binned = summarize_vehicle_bins(inputs.frames, edges)
    candidate_bins = build_candidate_bins(binned)
    intervals = merge_candidate_intervals(
        candidate_bins, inputs.loop_length_m, fixed_upper_half
    )
    region_summary = summarize_regions(
        inputs.frames, inputs.loop_length_m, fixed_upper_half
    )
    y_limit_m = symmetric_y_limit(inputs.frames)

    artifacts = {
        "base_figure": output_root
        / "signed_vertical_track_error_vs_official_mileage.png",
        "diagnostic_figure": output_root
        / "signed_vertical_track_error_vs_official_mileage_diagnostic.png",
        "binned": output_root
        / "signed_vertical_track_error_binned_50m.csv",
        "candidate_bins": output_root
        / "cross_vehicle_candidate_bins_50m.csv",
        "candidate_intervals": output_root
        / "spatial_bias_candidate_intervals.csv",
        "region_summary": output_root / "upper_half_vs_other_summary.csv",
        "notes": output_root
        / "signed_vertical_track_error_vs_official_mileage_notes.md",
    }

    binned.to_csv(artifacts["binned"], index=False, encoding=CSV_ENCODING)
    candidate_bins.to_csv(
        artifacts["candidate_bins"], index=False, encoding=CSV_ENCODING
    )
    intervals.to_csv(
        artifacts["candidate_intervals"], index=False, encoding=CSV_ENCODING
    )
    region_summary.to_csv(
        artifacts["region_summary"], index=False, encoding=CSV_ENCODING
    )

    plot_signed_error_mileage(
        inputs.frames,
        binned,
        intervals,
        inputs.loop_length_m,
        fixed_upper_half,
        artifacts["base_figure"],
        show_candidates=False,
        y_limit_m=y_limit_m,
    )
    plot_signed_error_mileage(
        inputs.frames,
        binned,
        intervals,
        inputs.loop_length_m,
        fixed_upper_half,
        artifacts["diagnostic_figure"],
        show_candidates=True,
        y_limit_m=y_limit_m,
    )

    notes = build_analysis_notes(
        inputs,
        binned,
        candidate_bins,
        intervals,
        region_summary,
        derived_upper_half,
        fixed_upper_half,
        y_limit_m,
    )
    artifacts["notes"].write_text(notes, encoding="utf-8")
    return artifacts


if __name__ == "__main__":
    generated = main()
    print("正式 signed d⊥—里程分析已生成：")
    for name, path in generated.items():
        print(f"- {name}: {path}")
