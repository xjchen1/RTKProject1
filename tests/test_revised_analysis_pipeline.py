from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.revised_analysis import create_output_layout  # noqa: E402


def test_pipeline_layout_contains_all_review_topics(tmp_path: Path):
    output = create_output_layout(tmp_path / "revised_analysis")
    expected = {
        "signed_cross_track",
        "threshold_sensitivity",
        "abnormal_vs_normal",
        "fix_float_split",
        "baseline_heading",
        "doppler_stage_review",
        "figures",
    }
    assert expected <= {path.name for path in output.iterdir()}
    assert not list(output.rglob("*.docx"))
