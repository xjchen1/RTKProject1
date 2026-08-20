from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from rtk_project.track_geometry_validation import (
    audit_map_segment_directions,
    build_cross_track_heading_bins,
    compute_heading_epochwise,
    recompute_signed_cross_track,
    signed_from_cross,
    summarize_heading_regions,
    wrap_loop_delta,
)


def test_wrap_loop_delta_treats_zero_length_boundary_as_adjacent() -> None:
    assert wrap_loop_delta(2.0 - 8350.0, 8354.0) == pytest.approx(6.0)


def test_signed_from_cross_preserves_distance_and_zero() -> None:
    assert signed_from_cross(3.0, 5.0) == pytest.approx(5.0)
    assert signed_from_cross(-3.0, 5.0) == pytest.approx(-5.0)
    assert signed_from_cross(1e-13, 5.0) == pytest.approx(0.0)


def test_direction_audit_marks_reverse_segment_and_swap() -> None:
    segments = pd.DataFrame(
        {
            "segment_index": [0, 1],
            "source_file": ["a.txt", "b.txt"],
            "A_e": [0.0, 1.0],
            "A_n": [0.0, 0.0],
            "B_e": [1.0, 0.0],
            "B_n": [0.0, 0.0],
            "S_A": [0.0, 20.0],
            "S_B": [20.0, 10.0],
        }
    )

    result = audit_map_segment_directions(segments, 100.0)

    assert result.loc[0, "direction_status"] == "forward"
    assert result.loc[1, "direction_status"] == "reverse"
    assert bool(result.loc[1, "requires_swap"])


def test_recompute_signed_cross_track_uses_audited_direction() -> None:
    frame = pd.DataFrame(
        {
            "official_station_m": [10.0, 30.0],
            "distance_m": [2.0, 3.0],
            "signed_cross_track_m": [2.0, -3.0],
            "utm_e_m": [0.0, 0.0],
            "utm_n_m": [2.0, -3.0],
            "proj_utm_e_m": [0.0, 0.0],
            "proj_utm_n_m": [0.0, 0.0],
            "map_segment_index": [0, 1],
        }
    )
    directions = pd.DataFrame(
        {
            "segment_index": [0, 1],
            "direction_status": ["forward", "reverse"],
            "requires_swap": [False, True],
            "A_e": [0.0, 0.0],
            "A_n": [0.0, 0.0],
            "B_e": [1.0, -1.0],
            "B_n": [0.0, 0.0],
        }
    )

    result = recompute_signed_cross_track(frame, directions)

    assert result["recomputed_signed_m"].tolist() == pytest.approx([2.0, -3.0])
    assert not result["sign_changed"].any()
    assert np.allclose(result["recomputed_signed_m"].abs(), frame["distance_m"])


def test_heading_uses_speed_filter_and_does_not_cross_time_gap() -> None:
    frame = pd.DataFrame(
        {
            "time": pd.to_datetime(
                [
                    "2026-01-01 00:00:00",
                    "2026-01-01 00:00:01",
                    "2026-01-01 00:00:05",
                    "2026-01-01 00:00:06",
                ]
            ),
            "official_station_m": [0.0, 10.0, 20.0, 30.0],
            "utm_e_m": [0.0, 10.0, 20.0, 30.0],
            "utm_n_m": [0.0, 0.0, 0.0, 0.0],
            "distance_m": [1.0, 1.0, 1.0, 1.0],
            "signed_cross_track_m": [1.0, 1.0, 1.0, 1.0],
            "map_segment_index": [0, 0, 0, 0],
        }
    )
    doppler = pd.DataFrame(
        {
            "time": frame["time"],
            "doppler_speed_mps": [4.0, 2.0, 4.0, 4.0],
        }
    )
    directions = pd.DataFrame(
        {
            "segment_index": [0],
            "requires_swap": [False],
            "A_e": [0.0],
            "A_n": [0.0],
            "B_e": [1.0],
            "B_n": [0.0],
        }
    )

    result = compute_heading_epochwise(frame, doppler, directions, 100.0)

    assert pd.isna(result.loc[1, "abs_delta_heading_deg"])
    assert result.loc[1, "heading_invalid_reason"] == "speed_below_3_mps"
    assert result.loc[2, "heading_invalid_reason"] == "time_gap"
    assert result.loc[0, "abs_delta_heading_deg"] == pytest.approx(0.0)


def test_heading_bins_keep_empty_bins_and_region_summary_uses_valid_heading() -> None:
    epochwise = pd.DataFrame(
        {
            "vehicle": ["主站", "主站"],
            "official_station_m": [10.0, 90.0],
            "signed_cross_track_m": [2.0, -2.0],
            "abs_delta_heading_deg": [4.0, 12.0],
            "heading_valid": [True, True],
        }
    )
    bins = build_cross_track_heading_bins(
        {"主站": epochwise},
        100.0,
        pd.DataFrame(columns=["interval_id", "start_mileage", "end_mileage"]),
        (200.0, 800.0),
    )

    assert len(bins) == 2
    assert int(bins.loc[bins.mileage_bin_start == 0, "count_cross_track"].iloc[0]) == 1
    assert int(bins.loc[bins.mileage_bin_start == 50, "count_cross_track"].iloc[0]) == 1
    assert bins["upper_half_flag"].tolist() == [False, False]

    summary = summarize_heading_regions({"主站": epochwise}, (200.0, 800.0), 100.0)
    assert summary.loc[summary.region == "上半环", "N"].iloc[0] == 0
    assert summary.loc[summary.region == "其余环段", "N"].iloc[0] == 2
