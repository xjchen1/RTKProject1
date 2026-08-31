from __future__ import annotations

from pathlib import Path

import pandas as pd

from generate_candidate_parallel_track_validation import main


PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_ROOT = PROJECT_ROOT / "outputs/环形道/revised_analysis/candidate_parallel_track_validation"


def test_candidate_parallel_track_pipeline_writes_required_outputs():
    outputs = main(PROJECT_ROOT)
    required = {
        "candidate_parallel_track_analysis.csv",
        "candidate_region_geometry_overview.png",
        "candidate_region_cross_track_profile.png",
        "candidate_region_heading_profile.png",
        "candidate_parallel_track_validation_notes.md",
        "candidate_centerline_search.csv",
    }
    assert required.issubset({path.name for path in outputs.values()})
    analysis = pd.read_csv(OUTPUT_ROOT / "candidate_parallel_track_analysis.csv", encoding="utf-8-sig")
    assert {"region", "vehicle", "N", "signed_d_median", "heading_diff_median", "trajectory_track_parallel_score", "second_track_evidence"}.issubset(analysis.columns)
    assert set(analysis["region"]) >= {"C05", "C06", "control_c05", "control_c06"}
    notes = (OUTPUT_ROOT / "candidate_parallel_track_validation_notes.md").read_text(encoding="utf-8")
    assert "不能证明存在第二条轨道" in notes
