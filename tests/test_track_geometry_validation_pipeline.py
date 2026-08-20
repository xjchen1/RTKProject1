from pathlib import Path

import pandas as pd
from PIL import Image

from generate_track_geometry_hypothesis_validation import main


def test_track_geometry_validation_pipeline_generates_required_outputs(tmp_path: Path) -> None:
    artifacts = main(Path("."))
    expected = {
        "map_segment_direction_audit",
        "signed_cross_track_recompute_audit",
        "signed_direction_audit_summary",
        "direction_flip_figure",
        "heading_epochwise",
        "heading_bins",
        "candidate_heading_summary",
        "heading_region_summary",
        "heading_figure",
        "joint_figure",
        "direction_notes",
        "heading_notes",
    }
    assert set(artifacts) == expected
    for path in artifacts.values():
        assert path.exists()

    audit = pd.read_csv(artifacts["map_segment_direction_audit"])
    assert len(audit) == 162
    assert set(audit["direction_status"]) == {"forward"}

    summary = pd.read_csv(artifacts["signed_direction_audit_summary"])
    assert summary["flipped_sign_count"].sum() == 0
    assert (summary["same_sign_ratio"] == 1.0).all()

    headings = pd.read_csv(artifacts["heading_epochwise"])
    assert set(headings["vehicle"]) == {"主站", "从站1", "从站2"}
    assert headings["heading_valid"].any()
    assert (headings.loc[headings.heading_valid, "effective_speed_mps"] >= 3.0).all()

    bins = pd.read_csv(artifacts["heading_bins"])
    assert len(bins) == 3 * 168
    assert {"count_cross_track", "count_heading", "candidate_interval_id", "upper_half_flag"}.issubset(bins.columns)

    for name in ("direction_flip_figure", "heading_figure", "joint_figure"):
        with Image.open(artifacts[name]) as image:
            assert image.size[0] > 1500
            assert image.size[1] > 1500

    notes = artifacts["heading_notes"].read_text(encoding="utf-8")
    assert "不能证明存在第二条轨道" in notes
    assert "三条轨迹并非三个完全独立的绝对位置解" in notes
    assert "无效 Doppler 速度回退历元数" in notes
    assert "3750–4350 m" in notes
