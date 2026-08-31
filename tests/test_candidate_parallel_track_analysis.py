from __future__ import annotations

import numpy as np
import pandas as pd

from rtk_project.candidate_parallel_track_analysis import (
    REGIONS,
    add_heading_rates,
    classify_second_track_evidence,
    search_independent_map_lines,
    summarize_region_metrics,
    interpolate_track_heading,
)


def test_regions_include_candidates_and_explicit_controls():
    assert REGIONS["C05"] == (4550.0, 5400.0)
    assert REGIONS["C06"] == (5850.0, 5950.0)
    assert REGIONS["control_c05"] == (7000.0, 7850.0)
    assert REGIONS["control_c06"] == (7000.0, 7100.0)


def test_stable_parallel_metrics_without_direct_line_are_moderate():
    result = classify_second_track_evidence(
        stable_bias=True,
        parallel_score=0.90,
        independent_line=False,
        distance_reduction=False,
        is_control=False,
    )
    assert result == "moderate"


def test_line_search_rejects_single_endpoint_near_formal_line():
    formal = np.array([[0.0, 0.0], [100.0, 0.0]])
    candidate = np.array([[0.0, 3.0], [5.0, 3.0], [100.0, 30.0]])
    result = search_independent_map_lines(
        formal,
        {"candidate.txt": candidate},
        max_distance_m=10.0,
    )
    row = result.loc[result["source_file"] == "candidate.txt"].iloc[0]
    assert not bool(row["continuous_candidate"])


def test_summary_uses_finite_epochs_and_heading_score():
    frame = pd.DataFrame(
        {
            "official_station_m": [4550.0, 4560.0, 4570.0, 4580.0],
            "signed_cross_track_m": [2.0, 3.0, 4.0, np.nan],
            "abs_delta_heading_deg": [1.0, 9.0, 11.0, np.nan],
        }
    )
    result = summarize_region_metrics(frame, "C05", 4550.0, 4600.0)
    assert result["N"] == 3
    assert result["heading_diff_valid_N"] == 3
    assert result["signed_d_median"] == 3.0
    assert result["heading_diff_median"] == 9.0
    assert result["trajectory_track_parallel_score"] == 2 / 3


def test_heading_rates_use_time_gaps_without_crossing_large_breaks():
    frame = pd.DataFrame(
        {
            "time": pd.to_datetime([
                "2026-01-01 00:00:00",
                "2026-01-01 00:00:01",
                "2026-01-01 00:00:10",
                "2026-01-01 00:00:11",
            ]),
            "trajectory_heading_deg": [0.0, 10.0, 20.0, 30.0],
            "track_heading_deg": [0.0, 5.0, 10.0, 15.0],
        }
    )
    result = add_heading_rates(frame)
    assert result.loc[1, "trajectory_heading_rate_deg_s"] == 10.0
    assert pd.isna(result.loc[2, "trajectory_heading_rate_deg_s"])
    assert result.loc[3, "track_heading_rate_deg_s"] == 5.0


def test_interpolate_track_heading_varies_between_formal_vertices():
    station = np.array([0.0, 50.0, 100.0])
    east = np.array([0.0, 50.0, 50.0])
    north = np.array([0.0, 0.0, 50.0])
    query = np.array([25.0, 75.0])
    heading = interpolate_track_heading(query, station, east, north)
    assert heading.shape == (2,)
    assert heading[0] != heading[1]
