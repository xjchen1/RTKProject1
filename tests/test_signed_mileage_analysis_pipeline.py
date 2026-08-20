from pathlib import Path

from PIL import Image
import pandas as pd
import pytest

from generate_signed_vertical_track_error_vs_official_mileage import main


def _interval_mask(
    candidate: pd.DataFrame,
    start: float,
    end: float,
    crosses_loop_origin: bool,
) -> pd.Series:
    if crosses_loop_origin:
        return candidate["candidate_bin"] & (
            candidate["mileage_bin_start"].ge(start)
            | candidate["mileage_bin_end"].le(end)
        )
    return (
        candidate["candidate_bin"]
        & candidate["mileage_bin_start"].ge(start)
        & candidate["mileage_bin_end"].le(end)
    )


def test_formal_signed_mileage_pipeline_generates_required_artifacts() -> None:
    root = Path(__file__).resolve().parents[1]

    artifacts = main(root)

    assert set(artifacts) == {
        "base_figure",
        "diagnostic_figure",
        "binned",
        "candidate_bins",
        "candidate_intervals",
        "region_summary",
        "notes",
    }
    assert all(
        path.exists() and path.stat().st_size > 0 for path in artifacts.values()
    )

    binned = pd.read_csv(artifacts["binned"], encoding="utf-8-sig")
    assert binned.groupby("vehicle")["count"].sum().to_dict() == {
        "主站": 1932,
        "从站1": 1832,
        "从站2": 1797,
    }
    assert len(binned) == 3 * 168
    assert (
        binned.groupby("mileage_bin_start")["vehicle"].nunique() == 3
    ).all()

    candidate = pd.read_csv(
        artifacts["candidate_bins"], encoding="utf-8-sig"
    )
    valid = candidate[
        ["base_count", "rover1_count", "rover2_count"]
    ].ge(5).all(axis=1)
    expected_q75 = candidate.loc[
        valid, "cross_vehicle_typical_bias"
    ].quantile(0.75)
    assert candidate["Q75_bias"].dropna().nunique() == 1
    assert candidate["Q75_bias"].dropna().iloc[0] == pytest.approx(
        expected_q75
    )

    intervals = pd.read_csv(
        artifacts["candidate_intervals"], encoding="utf-8-sig"
    )
    assert not intervals.empty
    assert intervals["number_of_bins"].ge(2).all()
    for interval in intervals.itertuples(index=False):
        selected = candidate.loc[
            _interval_mask(
                candidate,
                interval.start_mileage,
                interval.end_mileage,
                bool(interval.crosses_loop_origin),
            )
        ]
        assert len(selected) == interval.number_of_bins
        assert selected["candidate_bin"].all()
        assert selected["common_sign"].nunique() == 1
        assert selected["common_sign"].iloc[0] == interval.common_sign
        assert bool(interval.crosses_loop_origin) == (
            interval.start_mileage > interval.end_mileage
        )

    region = pd.read_csv(
        artifacts["region_summary"], encoding="utf-8-sig"
    )
    assert region.groupby("vehicle")["N"].sum().to_dict() == {
        "主站": 1932,
        "从站1": 1832,
        "从站2": 1797,
    }
    assert set(region["region"]) == {"上半环", "其余环段"}

    with Image.open(artifacts["base_figure"]) as base, Image.open(
        artifacts["diagnostic_figure"]
    ) as diagnostic:
        assert base.size == diagnostic.size
        assert base.width > 2500

    notes = artifacts["notes"].read_text(encoding="utf-8")
    assert "2280–6380 m" in notes
    assert "Top 25%" in notes
    assert "不是统计显著性检验" in notes
    assert "不能证明" in notes
    assert "3750–4350 m、4550–5400 m" in notes
    assert "证明存在第二条轨道" not in notes
